"""Headless browser walkthrough of every AranyaSetu module against an isolated SYNTHETIC database.

    python -m scripts.validate_modules                      # full run, including real imagery
    python -m scripts.validate_modules --skip-imagery       # no network: skip the real worker step

What it does
- Creates a throwaway SQLite database, migrates it, loads the labelled synthetic
  Tamil Nadu demo data, community-portal fixtures and synthetic sensors, and starts
  the real FastAPI app on a free local port.
- Adds one walkthrough-only SYNTHETIC forest reference so the advisory
  potential-area layer has an input (it exists only in the throwaway database).
- Drives Chromium through every staff workspace, both portals, a district-scoped
  reviewer and a mobile viewport, saving a screenshot per screen.
- Unless --skip-imagery: queues two Sentinel-2 land-cover analyses for one CFR
  case (two dry-season windows a year apart) and runs the real worker with the
  local Dynamic World weights, then reads the change-monitoring result. This needs
  internet access to Earth Search (AWS) and models/dynamic_world.pt.

Results go to tmp/module-walkthrough/ (walkthrough.json plus PNGs). Nothing here is a
model benchmark or real FRA data.
"""
import argparse
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
STAFF, ADMIN, SCOPED, CITIZEN = "synthetic-portal-reviewer", "walk-admin", "walk-thanjavur-reviewer", "synthetic-portal-alice"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-directory", type=Path, default=ROOT / "tmp/module-walkthrough")
    parser.add_argument("--skip-imagery", action="store_true")
    args = parser.parse_args()
    out = args.output_directory.resolve(); out.mkdir(parents=True, exist_ok=True)
    results, js_errors, ui_errors = [], [], []

    def check(name, fn):
        try:
            detail = fn()
            results.append({"module": name, "ok": True, "detail": detail})
            print("PASS", name, "-", detail, flush=True)
        except Exception as exc:  # keep walking the other modules
            results.append({"module": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}"[:800]})
            print("FAIL", name, "-", str(exc)[:800], flush=True)

    with tempfile.TemporaryDirectory(prefix="walk-", dir=out) as tmp:
        tmp = Path(tmp); password = secrets.token_urlsafe(20)
        env = {**os.environ, "ENVIRONMENT": "development", "AUTH_SECRET": secrets.token_hex(32),
               "DATABASE_URL": "sqlite+pysqlite:///" + (tmp / "walk.db").as_posix(),
               "SECURE_UPLOAD_DIR": str(tmp / "uploads"), "UPLOAD_STORAGE_BACKEND": "local",
               "MALWARE_SCAN_REQUIRED": "false", "CLAMAV_HOST": "", "OIDC_ENABLED": "false",
               "LOCAL_AUTH_ENABLED": "true", "DEMO_AUTH_ENABLED": "false", "REDIS_URL": "",
               "OTP_EMAIL_BACKEND": "terminal", "OTP_SMS_BACKEND": "terminal", "RATE_LIMIT_REQUESTS": "10000",
               "PORTAL_SEED_PASSWORD": password}
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
        base = f"http://127.0.0.1:{port}"

        def run(*parts, timeout=900):
            r = subprocess.run([sys.executable, *parts], cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout)
            if r.returncode: raise RuntimeError(r.stderr[-3000:] or r.stdout[-3000:])
            return r.stdout

        run("-m", "scripts.migrate"); run("-m", "scripts.seed_tamil_nadu_fra_demo")
        os.environ.update(env)
        logging.basicConfig(stream=(out / "server.log").open("w", encoding="utf-8"), level=logging.INFO, force=True)
        import uvicorn
        server = uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=port, log_config=None))
        thread = threading.Thread(target=server.run, daemon=True); thread.start()
        try:
            for _ in range(80):
                try:
                    with urlopen(base + "/health/ready", timeout=1) as r:
                        if r.status == 200: break
                except Exception: time.sleep(.25)
            else: raise RuntimeError("server not ready")
            run("-m", "scripts.seed_community_portal", "--confirm-synthetic", "--base-url", base)
            run("-m", "scripts.seed_synthetic_sensors", "--actor", STAFF, "--confirm-synthetic", "--villages", "2")
            run("-m", "scripts.create_user", ADMIN, "--role", "admin", "--display-name", "Walkthrough admin")
            run("-m", "scripts.create_user", SCOPED, "--role", "reviewer", "--display-name", "Thanjavur reviewer")
            run("-m", "scripts.assign_jurisdiction", "--admin", ADMIN, "--user", SCOPED, "--area", "Thanjavur",
                "--department", "forest")
            _prepare_database(password)

            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)

                def new_page(width=1440, height=1000):
                    ctx = browser.new_context(viewport={"width": width, "height": height})
                    ctx.route("https://fonts.googleapis.com/**", lambda r: r.abort())
                    ctx.route("https://fonts.gstatic.com/**", lambda r: r.abort())
                    page = ctx.new_page()
                    page.on("pageerror", lambda e: js_errors.append(f"{page.url}: {e}"))
                    page.on("dialog", lambda d: d.accept())
                    return page

                def login(page, username, landing):
                    page.goto(base + "/login", wait_until="domcontentloaded")
                    page.locator("#username").fill(username); page.locator("#password").fill(password)
                    page.locator("#loginButton").click(); page.wait_for_url("**/" + landing)

                def visible_errors(page):
                    loc = page.locator('[data-error="true"]:visible')
                    texts = [t for t in (loc.nth(i).inner_text().strip() for i in range(loc.count())) if t]
                    if texts: ui_errors.append({"url": page.url, "errors": texts})
                    return texts

                def section(page, name, shot=None):
                    page.goto(base + "/fra#" + name, wait_until="domcontentloaded")
                    page.locator(f"#{name}Panel").wait_for(state="visible")
                    page.wait_for_load_state("networkidle"); page.wait_for_timeout(600)
                    page.screenshot(path=out / f"{shot or 'fra-' + name}.png")
                    errs = visible_errors(page)
                    if errs: raise AssertionError(f"visible errors: {errs}")

                staff = new_page(); login(staff, STAFF, "fra")

                def dashboard():
                    section(staff, "dashboard"); staff.locator("#staffActionQueue").wait_for()
                    return staff.locator("#staffScope").inner_text()
                check("FRA dashboard", dashboard)

                def archive():
                    section(staff, "archive")
                    return f"{len(staff.request.get(base + '/api/fra/archive/records').json()['items'])} archive records"
                check("Archive review", archive)

                def cases():
                    section(staff, "cases")
                    rows = staff.locator("#caseListView button, #caseListView tr, #caseListView li")
                    rows.first.wait_for(timeout=10000); count = rows.count(); rows.first.click(); staff.wait_for_timeout(800)
                    staff.screenshot(path=out / "fra-cases-detail.png")
                    if visible_errors(staff): raise AssertionError("visible errors")
                    return f"{count} case rows; opened first case"
                check("Case management", cases)

                def atlas():
                    section(staff, "atlas")
                    if not staff.locator('input[value="potential_fra_area"]').is_checked(): raise AssertionError("potential layer off")
                    staff.locator("#atlasSummary").get_by_text("Potential CFR area (advisory)").wait_for(timeout=15000)
                    map_height = staff.locator("#atlasPanel .map-sheet").bounding_box()["height"]
                    if map_height > 1000: raise AssertionError(f"map stretched to {map_height}px")
                    data = staff.request.get(base + "/api/fra/atlas/features?layers=potential_fra_area").json()
                    potential = [f for f in data["features"] if f["properties"].get("kind") == "potential"]
                    return f"{len(potential)} advisory potential area(s); map height {map_height:.0f}px"
                check("Atlas + potential FRA areas", atlas)

                if not args.skip_imagery:
                    check("Real Sentinel-2 worker run + CFR change monitoring", lambda: _real_imagery(staff, base, run))

                def assets():
                    section(staff, "assets")
                    staff.locator("#sensorList li").first.wait_for(timeout=15000)
                    if "synthetic demo" not in staff.locator("#sensorList").inner_text(): raise AssertionError("label missing")
                    flags = staff.locator("#sensorList .monitoring-alert").count()
                    staff.locator("#cfrMonitoringList li").first.wait_for(timeout=15000)
                    monitoring = staff.locator("#monitoringStatus").inner_text()
                    box = staff.locator("#assetsPanel .map-sheet").bounding_box()
                    if box["height"] > 1000: raise AssertionError(f"map stretched to {box['height']}px")
                    staff.locator("#assetBatchLandCover").click()
                    staff.locator("#monitoringStatus").filter(has_text="analyses queued").wait_for(timeout=20000)
                    batch = staff.locator("#monitoringStatus").inner_text()
                    staff.locator(".sensor-register summary").click()
                    staff.wait_for_function("document.querySelector('#sensorVillage').options.length > 1")
                    form = staff.locator("#sensorRegisterForm")
                    form.locator('input[name="device_code"]').fill("WALK-WQ-01")
                    form.locator('input[name="display_name"]').fill("Walkthrough test sensor")
                    form.locator("#sensorVillage").select_option(index=1)
                    form.locator("button").click()
                    staff.locator("#sensorToken").wait_for(state="visible", timeout=10000)
                    staff.locator("#sensorList").get_by_text("Walkthrough test sensor").wait_for(timeout=10000)
                    staff.screenshot(path=out / "fra-assets.png")
                    return (f"{flags} sensor flag(s); map {box['height']:.0f}px; monitoring: {monitoring[:90]}; "
                            f"batch: {batch[:70]}; sensor registered via dropdown")
                check("Asset intelligence (land cover, batch, monitoring, IoT)", assets)

                def iot_ingest():
                    from datetime import datetime, timezone
                    token = staff.locator("#sensorToken").inner_text().rsplit(": ", 1)[1].strip()
                    reading = {"metric": "fluoride_mg_l", "value": 1.9, "measured_at": datetime.now(timezone.utc).isoformat(), "idempotency_key": "walk-1"}
                    r = staff.request.post(base + "/api/iot/readings", headers={"X-Device-Token": token},
                                           data={"device_code": "WALK-WQ-01", "readings": [reading]})
                    if r.status != 200 or r.json().get("flagged") != 1: raise AssertionError(f"{r.status} {r.text()}")
                    bad = staff.request.post(base + "/api/iot/readings", headers={"X-Device-Token": "nope"},
                                             data={"device_code": "WALK-WQ-01", "readings": [reading]})
                    return f"device upload stored and flagged; wrong token -> HTTP {bad.status}"
                check("IoT device ingestion", iot_ingest)

                def planner():
                    section(staff, "planner")
                    staff.locator("#recommendationList > li").first.wait_for(timeout=15000)
                    shown = staff.locator("#recommendationList > li:not(.list-pager)").count()
                    pager = staff.locator("#recommendationList .list-pager button")
                    label = pager.inner_text() if pager.count() else "no pager"
                    if pager.count(): pager.click()
                    after = staff.locator("#recommendationList > li:not(.list-pager)").count()
                    staff.locator("#insightList > li").first.wait_for(timeout=15000)
                    insights = staff.locator("#insightList > li:not(.list-pager)").count()
                    height = staff.evaluate("document.documentElement.scrollHeight")
                    staff.screenshot(path=out / "fra-planner.png")
                    if shown > 20: raise AssertionError(f"{shown} cards rendered at once")
                    return (f"{shown} cards then {after} after '{label}'; {insights} prioritised cases shown; "
                            f"page {height}px; details collapsed: {staff.locator('.recommendation-details[open]').count() == 0}")
                check("DSS planner + AI-assisted prioritisation", planner)

                def reports():
                    section(staff, "reports")
                    with staff.expect_popup(timeout=10000) as pop:
                        staff.locator("#reportVillage").select_option(index=1); staff.locator("#openVillageReport").click()
                    report = pop.value; report.wait_for_load_state(); report.screenshot(path=out / "fra-village-report.png")
                    return f"opened: {report.title()}"
                check("Reports", reports)

                def staff_services():
                    staff.goto(base + "/staff-services", wait_until="domcontentloaded"); staff.wait_for_load_state("networkidle")
                    staff.screenshot(path=out / "staff-services.png")
                    if visible_errors(staff): raise AssertionError("visible errors")
                    return f"{staff.locator('#reviewList button').count()} submissions"
                check("Staff services portal", staff_services)

                scoped = new_page(); login(scoped, SCOPED, "fra")

                def jurisdiction():
                    scoped.wait_for_function("document.querySelector('#staffScope').textContent.includes('Scope')")
                    label = scoped.locator("#staffScope").inner_text()
                    options = [o for o in scoped.locator("#contextDistrict option").all_inner_texts() if o.strip()]
                    for name in ("dashboard", "cases", "atlas", "assets", "planner"):
                        section(scoped, name, shot=f"scoped-{name}")
                    numbers = scoped.request.get(base + "/api/fra/cases").json()["items"]
                    districts = {(item.get("location") or {}).get("district") for item in numbers}
                    total = len(staff.request.get(base + "/api/fra/cases").json()["items"])
                    outside = scoped.request.get(base + "/api/fra/dashboard/verifier?district=Salem").status
                    if not numbers or districts - {"Thanjavur"} or outside != 403: raise AssertionError(f"{districts} / {outside}")
                    return (f"{label}; district choices {options}; {len(numbers)} of {total} cases, all in {districts}; "
                            f"other district -> HTTP {outside}")
                check("District-scoped reviewer", jurisdiction)

                citizen = new_page(); login(citizen, CITIZEN, "my-plots")

                def citizen_portal():
                    for name in ["dashboard", "saved", "map", "atlas", "profile", "schemes", "tickets", "documents"]:
                        citizen.goto(base + "/my-plots#" + name, wait_until="domcontentloaded")
                        citizen.wait_for_load_state("networkidle"); citizen.wait_for_timeout(300)
                        if visible_errors(citizen): raise AssertionError(name)
                    citizen.screenshot(path=out / "citizen-portal.png")
                    codes = {p: citizen.request.get(base + p).status for p in ["/api/iot/devices", "/api/fra/land-cover/monitoring", "/api/admin/jurisdictions"]}
                    if any(c != 403 for c in codes.values()): raise AssertionError(codes)
                    return f"8 sections rendered; staff/admin APIs refused {codes}"
                check("Citizen portal and access boundaries", citizen_portal)

                mobile = new_page(390, 844); login(mobile, STAFF, "fra")

                def mobile_layout():
                    widths = {}
                    for name in ("assets", "planner", "atlas"):
                        mobile.goto(base + "/fra#" + name, wait_until="domcontentloaded"); mobile.wait_for_load_state("networkidle")
                        widths[name] = mobile.evaluate("document.documentElement.scrollWidth")
                    mobile.screenshot(path=out / "mobile-atlas.png")
                    if max(widths.values()) > 400: raise AssertionError(widths)
                    return f"no horizontal overflow {widths}"
                check("Mobile layout", mobile_layout)
                browser.close()
        finally:
            server.should_exit = True; thread.join(timeout=20)
            from app.db.session import get_engine
            get_engine().dispose()

    report = {"synthetic": True, "scope": "isolated browser execution, not a model benchmark", "results": results,
              "javascript_errors": js_errors, "visible_ui_errors": ui_errors}
    (out / "walkthrough.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    summary = {"passed": sum(r["ok"] for r in results), "failed": sum(not r["ok"] for r in results),
               "javascript_errors": js_errors, "visible_ui_errors": ui_errors}
    print(json.dumps(summary, indent=2))
    return 0 if not summary["failed"] and not js_errors else 1


def _prepare_database(password):
    """Passwords for the walkthrough accounts and one SYNTHETIC forest reference."""
    from sqlalchemy import select
    from app.db.fra_operational_models import SpatialImportBatch, SpatialReferenceFeature
    from app.db.models import User
    from app.db.session import get_session_factory
    from app.db.user_plot_models import AccountCredential
    from app.services.account_passwords import hash_password
    with get_session_factory()() as db:
        for name in (ADMIN, SCOPED):
            user = db.scalar(select(User).where(User.external_id == name))
            db.merge(AccountCredential(user_id=user.id, password_hash=hash_password(password)))
        reviewer = db.scalar(select(User).where(User.external_id == STAFF))
        batch = SpatialImportBatch(dataset_kind="forest_area", source_authority="SYNTHETIC walkthrough",
                                   source_version="walk-v1", state="published", record_count=1, valid_count=1,
                                   synthetic=True, provenance_json={"synthetic": True}, created_by=reviewer.id,
                                   idempotency_key="walk-forest")
        db.add(batch); db.flush()
        db.add(SpatialReferenceFeature(
            import_batch_id=batch.id, dataset_kind="forest_area", source_authority="SYNTHETIC walkthrough",
            source_version="walk-v1", source_record_id="F1",
            geometry={"type": "MultiPolygon", "coordinates": [[[[79.100, 10.700], [79.112, 10.700], [79.112, 10.712], [79.100, 10.712], [79.100, 10.700]]]]},
            properties_json={"name": "SYNTHETIC forest block"}, provenance_json={"synthetic": True}, published=True, synthetic=True))
        db.commit()


def _real_imagery(page, base, run):
    """Two real Dynamic World analyses a year apart for one mapped CFR case, then change monitoring."""
    cases = page.request.get(base + "/api/fra/cases?right_type=CFR").json()["items"]
    target = None
    for case in cases:
        changes = page.request.get(base + f"/api/fra/claims/{case['id']}/land-cover/changes").json()
        if changes.get("status") != "no_boundary":
            target = case; break
    if target is None: raise AssertionError("no mapped CFR case")
    for start, end in (("2025-01-01", "2025-03-31"), ("2026-01-01", "2026-03-31")):
        r = page.request.post(base + f"/api/fra/claims/{target['id']}/land-cover", data={"start_date": start, "end_date": end})
        if r.status not in (200, 202): raise AssertionError(f"queue {r.status} {r.text()}")
    states = []
    for _ in range(12):  # older queued jobs (if any) run first, oldest first
        worker = json.loads(run("-m", "scripts.run_fra_jobs", "--once", timeout=1500))
        states += [f"{job['task_type']}:{job['state']}{':' + job['error_code'] if job.get('error_code') else ''}" for job in worker["jobs"]]
        analyses = page.request.get(base + f"/api/fra/claims/{target['id']}/land-cover").json()["items"]
        if not worker["jobs"] or all(a.get("state") not in {"queued", "running"} for a in analyses):
            break
    analyses = page.request.get(base + f"/api/fra/claims/{target['id']}/land-cover").json()["items"]
    changes = page.request.get(base + f"/api/fra/claims/{target['id']}/land-cover/changes").json()
    summary = [(a.get("state"), (a.get("provenance") or {}).get("scene_id") or (a.get("provenance") or {}).get("acquired_at")) for a in analyses]
    if not any(a.get("state") == "completed" for a in analyses):
        raise AssertionError(f"worker job states {states}; analyses {summary}; errors {[a.get('error') for a in analyses]}")
    return (f"case {target['claim_number']}: worker jobs {states}; analyses {summary}; monitoring status "
            f"{changes.get('status')} alerts {[a.get('message') for a in changes.get('alerts', [])]}")


if __name__ == "__main__":
    raise SystemExit(main())

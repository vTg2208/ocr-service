# Manual testing and project showcase

Use this guide on branch `feature/open-source-model-integrations`. The project
is a working research prototype: user mapping, independent staff review, OCR
evidence, real satellite inference and advisory planning are implemented.
Production configuration and measured research accuracy are separate acceptance
gates, listed in [PROJECT_READINESS.md](PROJECT_READINESS.md).

## 1. Start without losing existing work

Run commands from `C:\Mohan\ocr-service`. Keep your existing `.env`, database
and private uploads. Never reset volumes to prepare a demonstration. If the
application is already running on port 8000, use it rather than starting a
second server on that port. Back up important data before migrations.

### Local Windows installation

Use Python 3.11 for a fresh installation. Activate your existing environment
(`.\.venv\Scripts\Activate.ps1` in this workspace), or create one if needed:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip install -r requirements-ml.txt --index-url https://download.pytorch.org/whl/cpu
```

For a NEW local-only demonstration, create `.env` using these settings. Do not
replace an existing configured environment without reviewing it. Generate your
own `AUTH_SECRET` with `python -c "import secrets; print(secrets.token_hex(32))"`.

```dotenv
ENVIRONMENT=development
DATABASE_URL=sqlite+pysqlite:///./aranyasetu.db
AUTH_SECRET=PUT_YOUR_GENERATED_SECRET_HERE
LOCAL_AUTH_ENABLED=true
DEMO_AUTH_ENABLED=true
DEMO_ACCESS_CODE=1234
OIDC_ENABLED=false
REDIS_URL=
SECURE_UPLOAD_DIR=private_uploads
UPLOAD_STORAGE_BACKEND=local
MALWARE_SCAN_REQUIRED=false
CLAMAV_HOST=
OTP_EMAIL_BACKEND=terminal
OTP_SMS_BACKEND=terminal
LAND_COVER_WEIGHTS_PATH=models/dynamic_world.pt
```

Disabling scanning and using terminal codes is for this local demonstration
only. SQLite does not provide production PostGIS concurrency guarantees.

```powershell
python -m scripts.migrate
python -m alembic current
python -m scripts.install_land_cover_model
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Expected schema head: `20261114_0019`. Leave the server running. In a second
PowerShell terminal, activate the same environment, enter the same directory
and start the worker:

```powershell
python -m scripts.run_fra_jobs --forever
```

The API and worker must use the same database, private storage and environment.
The first OCR request downloads models; satellite processing also requires
internet access and can take minutes. Keep both terminals visible for diagnosis.

### Docker alternative

Docker is an alternative to the local installation, not an additional server.
On a Docker host, review `.env.example`, copy it to `.env` only if `.env` does
not already exist, generate a secret, then run:

```powershell
docker compose build api worker
docker compose run --rm --no-deps worker python -m scripts.install_land_cover_model
docker compose up -d
docker compose ps
docker compose exec api python -m scripts.migrate
docker compose exec api alembic current
```

ClamAV may take time to initialize. Use `docker compose logs --tail 100 api worker
clamav` to inspect startup. Prefix the Python seed/account commands below with
`docker compose exec api` when using Compose. This machine's earlier validation
used native Python/PostGIS; a Docker release build still needs verification.

## 2. Prepare labelled demonstration records and accounts

Only seed a development/demo database. All bundled examples are synthetic.
With the API running:

```powershell
python -m scripts.seed_tamil_nadu_fra_demo
python -m scripts.seed_community_portal --confirm-synthetic
```

The community command prompts for a password of 10–128 characters. Retain that
password for the fixture accounts. Rerunning it requires the original password;
it deliberately refuses to overwrite mismatching existing credentials.

| Browser session | Account | Purpose |
| --- | --- | --- |
| Normal browser | `synthetic-portal-alice` | Owner dashboard, plots, assistance |
| Incognito or another browser profile | `synthetic-portal-reviewer` | Staff review and FRA workspace |

Use account login at <http://localhost:8000/login>. Two normal windows share
cookies, so they do not represent independent users. You may instead register
a fresh user and create individual staff credentials:

```powershell
python -m scripts.create_user showcase-reviewer --display-name "Showcase Reviewer" --role reviewer
python -m scripts.set_account_password showcase-reviewer
```

Public registration cannot grant staff permissions. The FRA seed's
`tn-demo-admin` identity is not a password login until explicitly configured.

Check <http://localhost:8000/health> and
<http://localhost:8000/health/ready> before demonstrating. Open `/docs` to inspect
API contracts when diagnosing a failed action.

## 3. Manual acceptance checklist

Record pass/fail, account, record name/ID, screenshot and any error for each row.
Use names beginning `DEMO` for records you create.

| Check | Actions | Expected result |
| --- | --- | --- |
| Sign-in and roles | Log in as owner and staff in independent sessions; try `/staff-services` as owner | Owner uses `/my-plots`; protected staff data/actions are denied to owners |
| Draw and save | Owner: Map a new plot, click at least three corners, close the polygon, enter name/locality, check overlaps, save | Saved plot persists after refresh; invalid geometry is rejected |
| Submit and approve | Submit for staff review. Staff: `/staff-services`, Plot reviews, select boundary, inspect, approve with note | Owner sees review outcome/note; shared Community Atlas shows the approved snapshot |
| Revision privacy | Edit the approved plot without approving its replacement | Shared Atlas retains the previous approved snapshot; private draft is identified separately |
| Changes requested | Submit another revision; staff requests changes, then owner corrects/resubmits | Outcome and note persist; new review is required before publication |
| Document-assisted mapping | Owner uploads a PDF/image through Upload plot document. Staff opens Help requests, downloads evidence, uses Map this user's plot, then reviews separately | Private request and document persist; resulting plot belongs to requester; mapping alone does not approve it |
| Correspondence | Owner creates ticket; staff replies and changes status; owner replies | Both see the same conversation and status; unrelated owners cannot download its attachments |
| Publications/resources | Staff publishes a clearly labelled demo announcement or scheme (HTTPS source), records a labelled resource observation | Published content reaches dashboards; draft content stays hidden; resource provenance remains visible |
| Profile/contact | Save profile and sharing preference; request contact verification | Profile survives refresh; terminal-delivered local codes are labelled development verification, not real delivery |
| Archive OCR | Staff: `/fra`, Archive, upload a readable DEMO PDF/image, wait for worker, open extracted record | Job completes or exposes a useful error; OCR text, warnings and extracted values are reviewable |
| Source evidence | On a newly OCR-processed record, open source image/field evidence, switch page/field, zoom, download original | Overlay aligns with saved processed pixels; source remains staff-protected; old runs may explicitly lack saved images |
| Human correction | Correct a misread field and save/approve through archive review | Reviewed value and provenance remain available; extraction is not silently treated as final truth |
| FRA casework | Open seeded IFR/CR/CFR examples; inspect evidence, geometry versions, decisions and title linkage | Records are linked and persistent; a Patta is supporting evidence, not automatically an FRA title |
| Atlas and assets | Open `/fra#atlas` and `/fra#assets`; change filters, select features | Map/list/filter states agree; source and review status are visible |
| Advisory planner | Open `/fra#planner`, select seeded case/village, inspect recommendations and missing facts | Explainable reasons, provenance and missing inputs appear; no automatic benefit sanction |
| Reports | Open `/fra#reports`, apply available filters and print/export | Output matches selected scope and retains demonstration/privacy labels |
| Persistence/mobile | Refresh, log out/in, and inspect at phone width | Saved records remain; navigation and essential actions are usable |

Some seeded legacy jobs replay explicitly synthetic manifests. To demonstrate
actual OCR, upload a NEW image/PDF and inspect that new job. CSV/XLSX register
imports preserve row evidence but do not create an OCR page image.

## 4. Demonstrate real open-source satellite inference

1. Install the weights and keep the worker running (section 1).
2. Open an approved personal plot's **Satellite land cover**, or a mapped FRA
   case's analysis dialog. A private unapproved draft is not a public snapshot.
3. Approval already queued the previous 90-day interval automatically. Check
   that queued result first. To request another interval, select a past range of at most 93 days. For repeatability, the earlier
   live execution used 1 January–31 March 2026 around the public validation site.
   That does not guarantee a clear acquisition for every plot/location.
4. For a different interval, use Request analysis. Watch queued/running status and the worker log; refresh or
   reopen the dialog. Do not present an empty queue as completed inference.
5. Inspect preview, class areas, valid/cloud-masked coverage, scene/date,
   model version, boundary version and warnings. Download retained artifacts
   and the printable report.
6. Staff reviews the analysis with a note before publication into resource or
   FRA asset evidence. Verify the reviewed result in the appropriate workspace.
7. Change the boundary and confirm older analysis is identified as historical;
   it must not become current evidence for a different geometry.

Use a clearly labelled demonstration study area large enough for multiple
10 m pixels, such as a roughly 400 m-wide polygon. Do not enlarge or misstate
an actual claimant's boundary to force a successful model result. Fewer than
nine usable pixel centres returns `insufficient_resolution`; cloud/no matched
quality mask can return insufficient imagery. These are expected safeguards.

For a separate real execution check without creating application records:

```powershell
python -m scripts.validate_land_cover --public-validation-window --start 2026-01-01 --end 2026-03-31 --output-directory tmp/showcase-land-cover
```

Use a new/empty output directory. This checks acquisition and inference, not
local accuracy or the complete application review workflow.

Explain the model accurately: the pinned Apache-2.0 Dynamic World PyTorch
baseline takes nine Sentinel-2 bands and predicts nine land-cover classes.
It is different from the presentation's three-band, four-class U-Net research.
Trees do not prove legal forest rights; built-area pixels do not identify
individual houses. No local accuracy score has been established.

## 5. A 15-minute presentation sequence

Prepare a completed real satellite result in advance; use a new request to
show queuing without waiting for a download during the presentation.

| Time | Show | Explain |
| --- | --- | --- |
| 0–2 min | Login, owner dashboard, explicit demo labels | Problem, user/staff roles, synthetic versus real evidence |
| 2–5 min | Draw/save/submit; switch to staff and approve | Independent review and immutable published snapshots |
| 5–7 min | Upload assistance request and staff conversation | Document-based users can participate without drawing their own coordinates |
| 7–9 min | Prepared newly processed OCR record, correction and image overlay | OCR suggestions have visible source evidence and human review |
| 9–12 min | Real satellite preview, provenance, artifact download and staff review | Open-source model runs on actual imagery; resolution/cloud limitations remain explicit |
| 12–14 min | FRA Atlas, assets, advisory planner, printable report | Reviewed evidence supports explainable planning, not automatic legal decisions |
| 14–15 min | Test report and remaining gates | Distinguish working software from production deployment and research validation |

Capture screenshots of the two sessions, approved plot, OCR overlay, real model
preview/provenance, planner reasoning and report. Avoid exposing private
documents, contact details, passwords or tokens in presentation captures.

## 6. Repeatable software checks

```powershell
python -m pytest tests -q
node --test tests/*.test.js
python -m playwright install chromium
python -m scripts.validate_browser
```

If Node is not on PATH in this workspace, the previously installed executable
is `tmp/tools/node.exe`. Browser validation creates its own temporary database
and sessions; it does not populate or erase your demonstration database.
Inspect `tmp/browser-validation/validation.json` and screenshots. Its twenty
checks cover new signup, duplicate feedback, empty accounts, cached-layout compatibility,
profile saving, private correspondence, staff-assisted document mapping, login, drawing/submission, independent approval, satellite-dialog
availability, automatic queueing, dashboard progress, a labelled synthetic overlay toggle,
staff action queues, four staff workspaces and mobile rendering. It does not execute
a full satellite job or certify real provider delivery. PostGIS validation is
documented separately in [PROJECT_READINESS.md](PROJECT_READINESS.md).

## 7. Diagnose failures and declare readiness honestly

| Symptom | Check |
| --- | --- |
| Startup rejects configuration | `.env.example` is development; production requires the full OIDC/Redis/PostGIS/scanning configuration in `.env.production.example` |
| Cannot log in to fixture account | Account login mode, seed password and same API/database; two browser profiles for two identities |
| Plot absent from shared Atlas | Submission approved, correct revision, active filters; a saved draft is private |
| Queued OCR/satellite never progresses | Worker running with same environment/database/storage; inspect its error log and job status |
| Satellite weights unavailable | Run explicit installer in the worker's environment/volume; verify configured weights path |
| No clear scene/small boundary | Resolution/cloud/date warnings; use honest study-area fixtures and another valid past interval |
| OCR overlay unavailable | New OCR run with saved processed PNG required; old runs/register rows do not have fabricated image frames |
| OTP not received | Terminal backend writes development code to application logs; real SMTP/Twilio require valid configured provider accounts |
| Request returns 429 or 503 | Wait for request quota reset; if Redis configured check connectivity; shared limiter fails closed |
| Stale UI | Hard refresh Ctrl+F5; inspect browser Network response and server log without sharing secrets |

For local project acceptance, complete the checklist and retain evidence of the
actual results. For production acceptance, also validate real OIDC login,
SMTP/Twilio delivery, scanning, HTTPS, backups/restores and the deployed Docker
stack. Authoritative cadastral use and research accuracy require real approved
datasets. Mock evaluation samples are intentionally excluded from benchmarks.

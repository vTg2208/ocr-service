"""Batch land-cover analysis for FRA cases and change monitoring for CFR forests.

* ``queue_fra_land_cover`` queues the Dynamic World analysis for every mapped
  FRA case (for example "all FRA villages" asset maps). It reuses existing
  analyses for identical inputs and can skip cases analysed recently, so it is
  safe to run on a schedule.
* ``land_cover_changes`` compares the completed analyses of one case boundary
  over time and raises advisory alerts, such as tree-cover decline inside a CFR
  area. Alerts prompt review; they are not enforcement findings.

Both reuse the existing durable job queue, model and storage. Nothing here
fabricates imagery: a case without usable imagery keeps its
``insufficient_imagery`` state.
"""

from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.db.fra_models import FRAClaim
from app.db.land_cover_models import LandCoverAnalysis
from app.services.fra_locations import claim_location, location_matches
from app.services.land_cover import LandCoverError, request_analysis, target_snapshot

METHOD_VERSION = "fra-land-cover-monitoring-v1"
WINDOW_DAYS = 90
INACTIVE_CLAIM_STATUSES = frozenset({"withdrawn", "rejected", "superseded"})
MIN_CLEAR_FRACTION = 0.5
# Percentage-point changes in the share of clear pixels that raise an alert.
ALERT_RULES = (
    ("trees", -0.10, "tree_cover_decline", "Tree cover share fell"),
    ("built_area", 0.05, "built_up_expansion", "Built-up share rose"),
    ("crops", 0.10, "cultivation_expansion", "Cultivated share rose"),
    ("bare_ground", 0.10, "bare_ground_expansion", "Bare-ground share rose"),
)
DISCLAIMER = (
    "Change alerts compare 10 m land-cover estimates from different dates. "
    "They prompt field verification and are not evidence of any violation."
)


def queue_fra_land_cover(
    db, *, actor_id, as_of: date, right_types=None, district=None, block=None, village=None,
    min_interval_days: int = 0, trigger: str = "batch",
) -> dict:
    """Queue one analysis per mapped, live FRA case. Returns a count report."""
    start, end = as_of - timedelta(days=WINDOW_DAYS), as_of - timedelta(days=1)
    wanted = {item.upper() for item in right_types} if right_types else None
    report = {"queued": 0, "reused": 0, "skipped_recent": 0, "skipped_no_boundary": 0,
              "skipped_inactive": 0, "window": [start.isoformat(), end.isoformat()], "trigger": trigger}
    for claim in db.scalars(select(FRAClaim).order_by(FRAClaim.claim_number)):
        if wanted and claim.right_type not in wanted:
            continue
        if not location_matches(claim_location(claim), district=district, block=block, village=village):
            continue
        if claim.status in INACTIVE_CLAIM_STATUSES:
            report["skipped_inactive"] += 1
            continue
        try:
            _geometry, version = target_snapshot(claim)
        except LandCoverError:
            report["skipped_no_boundary"] += 1
            continue
        if min_interval_days and _recently_requested(db, claim, version, as_of, min_interval_days):
            report["skipped_recent"] += 1
            continue
        before = db.scalar(select(LandCoverAnalysis.id).where(
            LandCoverAnalysis.target_type == "fra_claim", LandCoverAnalysis.target_id == claim.id,
            LandCoverAnalysis.boundary_version == version,
            LandCoverAnalysis.parameters_json["start_date"].as_string() == start.isoformat(),
        ).limit(1))
        analysis = request_analysis(db, target_type="fra_claim", target=claim, actor_id=actor_id,
                                    start_date=start, end_date=end)
        if before is not None and analysis.id == before:
            report["reused"] += 1
        else:
            analysis.parameters_json = {**analysis.parameters_json, "trigger": trigger}
            report["queued"] += 1
    db.flush()
    return report


def _recently_requested(db, claim, version, as_of, days) -> bool:
    cutoff = datetime.combine(as_of - timedelta(days=days), datetime.min.time())
    for analysis in db.scalars(select(LandCoverAnalysis).where(
        LandCoverAnalysis.target_type == "fra_claim", LandCoverAnalysis.target_id == claim.id,
        LandCoverAnalysis.boundary_version == version,
    )):
        created = analysis.created_at.replace(tzinfo=None) if analysis.created_at else None
        if created and created >= cutoff:
            return True
    return False


def _fractions(analysis) -> dict:
    return {row["class_name"]: float(row["fraction"]) for row in (analysis.summary_json or {}).get("classes", [])}


def land_cover_changes(db, claim) -> dict:
    """Compare completed analyses of the claim's current boundary, oldest to newest acquisition."""
    try:
        _geometry, version = target_snapshot(claim)
    except LandCoverError:
        return {"claim_id": str(claim.id), "claim_number": claim.claim_number, "right_type": claim.right_type,
                "observations": [], "comparison": None, "alerts": [],
                "status": "no_boundary", "method_version": METHOD_VERSION, "disclaimer": DISCLAIMER}
    rows = [
        row for row in db.scalars(select(LandCoverAnalysis).where(
            LandCoverAnalysis.target_type == "fra_claim", LandCoverAnalysis.target_id == claim.id,
            LandCoverAnalysis.boundary_version == version, LandCoverAnalysis.state == "completed",
        ))
        if row.review_state != "rejected" and (row.provenance_json or {}).get("acquired_at")
    ]
    by_date = {}
    for row in sorted(rows, key=lambda item: (item.provenance_json["acquired_at"], item.created_at)):
        by_date[row.provenance_json["acquired_at"][:10]] = row  # one observation per acquisition day
    observations = [{
        "analysis_id": str(row.id), "acquired_at": day, "review_state": row.review_state,
        "clear_fraction": round(float((row.summary_json or {}).get("valid_fraction") or 0), 4),
        "class_fractions": {name: round(value, 4) for name, value in _fractions(row).items()},
    } for day, row in by_date.items()]
    result = {"claim_id": str(claim.id), "claim_number": claim.claim_number, "right_type": claim.right_type,
              "boundary_version": version, "observations": observations, "comparison": None, "alerts": [],
              "status": "insufficient_observations", "method_version": METHOD_VERSION, "disclaimer": DISCLAIMER}
    if len(observations) < 2:
        return result
    earlier, later = observations[0], observations[-1]
    if min(earlier["clear_fraction"], later["clear_fraction"]) < MIN_CLEAR_FRACTION:
        result["status"] = "low_clear_coverage"
        return result
    names = sorted(set(earlier["class_fractions"]) | set(later["class_fractions"]))
    deltas = {name: round(later["class_fractions"].get(name, 0) - earlier["class_fractions"].get(name, 0), 4)
              for name in names}
    result["comparison"] = {"from": earlier["acquired_at"], "to": later["acquired_at"], "share_change": deltas}
    for class_name, threshold, code, label in ALERT_RULES:
        change = deltas.get(class_name, 0.0)
        if (threshold < 0 and change <= threshold) or (threshold > 0 and change >= threshold):
            result["alerts"].append({
                "code": code, "class_name": class_name,
                "message": f"{label} by {abs(change) * 100:.1f} percentage points between "
                           f"{earlier['acquired_at']} and {later['acquired_at']}.",
                "change": change, "threshold": threshold,
                "severity": "high" if abs(change) >= 2 * abs(threshold) else "medium",
                "verified_observations": all(item["review_state"] == "verified" for item in (earlier, later)),
            })
    result["status"] = "alert" if result["alerts"] else "stable"
    return result


def monitoring_overview(db, claims) -> dict:
    items = [land_cover_changes(db, claim) for claim in claims]
    return {
        "items": items,
        "summary": {status: sum(item["status"] == status for item in items) for status in
                    ("alert", "stable", "insufficient_observations", "low_clear_coverage", "no_boundary")},
        "method_version": METHOD_VERSION,
        "disclaimer": DISCLAIMER,
    }

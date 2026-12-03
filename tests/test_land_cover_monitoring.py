"""Batch FRA land-cover queueing and CFR change monitoring."""

import unittest
from datetime import datetime, timedelta, timezone

from shapely.geometry import box, mapping, MultiPolygon
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.fra_models import FRAClaim, FRAGeometryVersion, RightsHolder
from app.db.land_cover_models import LandCoverAnalysis
from app.db.models import User
from app.services.land_cover import request_analysis
from app.services.land_cover_monitoring import land_cover_changes, queue_fra_land_cover

BOUNDARY = mapping(MultiPolygon([box(78.14, 11.66, 78.141, 11.661)]))


def summary(trees, crops, clear=0.9):
    other = round(1 - trees - crops, 4)
    return {"valid_fraction": clear, "target_pixels": 100, "classes": [
        {"class_name": "trees", "fraction": trees, "pixels": int(trees * 100)},
        {"class_name": "crops", "fraction": crops, "pixels": int(crops * 100)},
        {"class_name": "grass", "fraction": other, "pixels": int(other * 100)},
    ]}


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.reviewer = User(external_id="monitor-reviewer", role="reviewer")
        self.db.add(self.reviewer); self.db.flush()
        self.today = datetime.now(timezone.utc).date()

    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def claim(self, number, right_type="CFR", status="submitted", mapped=True):
        holder = RightsHolder(display_name=number, holder_type="community")
        claim = FRAClaim(claim_number=number, right_type=right_type, status=status,
                         rights_holder=holder, submitted_by=self.reviewer.id)
        self.db.add(claim); self.db.flush()
        if mapped:
            self.db.add(FRAGeometryVersion(claim=claim, version=1, geometry=BOUNDARY, source="survey",
                                           boundary_quality="surveyed", created_by=self.reviewer.id))
            self.db.flush()
        return claim

    def completed(self, claim, *, days_ago, acquired, values, review="unverified"):
        end = self.today - timedelta(days=days_ago)
        analysis = request_analysis(self.db, target_type="fra_claim", target=claim, actor_id=self.reviewer.id,
                                    start_date=end - timedelta(days=30), end_date=end)
        analysis.state, analysis.review_state = "completed", review
        analysis.summary_json = values
        analysis.provenance_json = {"acquired_at": acquired, "scene_id": f"S2-{acquired}"}
        self.db.flush()
        return analysis

    def test_batch_queues_each_mapped_live_case_once_and_respects_the_interval(self):
        self.claim("CFR-1"); self.claim("IFR-1", right_type="IFR")
        self.claim("CFR-UNMAPPED", mapped=False); self.claim("CFR-REJECTED", status="rejected")

        first = queue_fra_land_cover(self.db, actor_id=self.reviewer.id, as_of=self.today, right_types=["CFR", "IFR"])
        self.assertEqual((first["queued"], first["skipped_no_boundary"], first["skipped_inactive"]), (2, 1, 1))
        again = queue_fra_land_cover(self.db, actor_id=self.reviewer.id, as_of=self.today, right_types=["CFR", "IFR"])
        self.assertEqual((again["queued"], again["reused"]), (0, 2))
        recent = queue_fra_land_cover(self.db, actor_id=self.reviewer.id, as_of=self.today + timedelta(days=5),
                                      right_types=["CFR"], min_interval_days=30)
        self.assertEqual((recent["queued"], recent["skipped_recent"]), (0, 1))
        only_cfr = self.db.scalars(select(LandCoverAnalysis)).all()
        self.assertEqual(len(only_cfr), 2)
        self.assertTrue(all(row.parameters_json["trigger"] == "batch" for row in only_cfr))

    def test_tree_cover_decline_raises_an_advisory_alert(self):
        claim = self.claim("CFR-WATCH")
        self.completed(claim, days_ago=200, acquired="2026-03-01T05:00:00+00:00", values=summary(0.70, 0.10), review="verified")
        self.completed(claim, days_ago=10, acquired="2026-10-01T05:00:00+00:00", values=summary(0.45, 0.25))

        changes = land_cover_changes(self.db, claim)

        self.assertEqual(changes["status"], "alert")
        self.assertEqual(changes["comparison"]["share_change"]["trees"], -0.25)
        codes = {alert["code"]: alert for alert in changes["alerts"]}
        self.assertEqual(set(codes), {"tree_cover_decline", "cultivation_expansion"})
        self.assertEqual(codes["tree_cover_decline"]["severity"], "high")
        self.assertFalse(codes["tree_cover_decline"]["verified_observations"])
        self.assertIn("not evidence of any violation", changes["disclaimer"])

    def test_stable_cloudy_single_and_unmapped_cases_do_not_alert(self):
        stable = self.claim("CFR-STABLE")
        self.completed(stable, days_ago=200, acquired="2026-03-01", values=summary(0.70, 0.10))
        self.completed(stable, days_ago=10, acquired="2026-10-01", values=summary(0.68, 0.12))
        self.assertEqual(land_cover_changes(self.db, stable)["status"], "stable")

        cloudy = self.claim("CFR-CLOUDY")
        self.completed(cloudy, days_ago=200, acquired="2026-03-01", values=summary(0.70, 0.10))
        self.completed(cloudy, days_ago=10, acquired="2026-10-01", values=summary(0.20, 0.10, clear=0.3))
        self.assertEqual(land_cover_changes(self.db, cloudy)["status"], "low_clear_coverage")

        single = self.claim("CFR-SINGLE")
        self.completed(single, days_ago=10, acquired="2026-10-01", values=summary(0.70, 0.10))
        self.assertEqual(land_cover_changes(self.db, single)["status"], "insufficient_observations")
        self.assertEqual(land_cover_changes(self.db, self.claim("CFR-NONE", mapped=False))["status"], "no_boundary")

    def test_rejected_analyses_and_older_boundaries_are_ignored(self):
        claim = self.claim("CFR-REVIEW")
        self.completed(claim, days_ago=200, acquired="2026-03-01", values=summary(0.70, 0.10))
        self.completed(claim, days_ago=10, acquired="2026-10-01", values=summary(0.10, 0.10), review="rejected")
        self.assertEqual(land_cover_changes(self.db, claim)["status"], "insufficient_observations")
        self.db.add(FRAGeometryVersion(claim=claim, version=2, geometry=BOUNDARY, source="resurvey",
                                       boundary_quality="surveyed", created_by=self.reviewer.id))
        self.db.flush(); self.db.expire(claim, ["geometry_versions"])
        self.assertEqual(land_cover_changes(self.db, claim)["observations"], [])


if __name__ == "__main__":
    unittest.main()

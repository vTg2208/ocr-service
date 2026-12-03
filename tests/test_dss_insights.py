"""AI-assisted DSS insights: explainable need index and similar-case suggestions."""

import unittest
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.fra_completion_models import FRAVillageProfile
from app.db.fra_models import DSSRecommendation, FRAClaim, RightsHolder, SchemeRuleSet
from app.db.fra_operational_models import DSSFactSnapshot
from app.db.models import User
from app.services.dss_facts import CURRENT_FACT_VERSION, DSS_FACT_CONTRACT
from app.services.dss_insights import dss_insights, feature_vector, need_index, similarity
from tests.test_fra_reports import BOUNDARY

DEFAULTS = {
    "claim_right_type": "IFR", "claim_status": "granted", "has_active_title": True,
    "village_socioeconomic": {}, "water_source_present": True, "homestead_observation": True,
    "agricultural_observation": True, "agricultural_land_fraction": 0.4,
    "forest_cover_present": False, "groundwater_status": "low", "water_stress_status": "low",
    "road_access": True, "infrastructure_services": ["school"], "mapped_asset_coverage_percent": 60,
    "assets_intersecting_fra_land_count": 2, "assets_near_fra_land_count": 1,
    "asset_deficiency_indicators": [], "source_quality_flags": {},
}
NEEDY = {"water_source_present": False, "groundwater_status": "critical", "water_stress_status": "high",
         "road_access": False, "infrastructure_services": [], "asset_deficiency_indicators": ["a", "b"]}


def envelope(values):
    return {
        name: {"value": "unknown"} if values.get(name, DEFAULTS[name]) is None
        else {"value": values.get(name, DEFAULTS[name]), "verification_state": "verified"}
        for name in DSS_FACT_CONTRACT
    }


class NeedIndexTests(unittest.TestCase):
    def test_need_index_explains_every_point_and_reports_missing_facts(self):
        low = need_index(DEFAULTS)
        high = need_index({**DEFAULTS, **NEEDY})
        self.assertEqual((low["score"], low["band"], low["confidence"]), (0.0, "low", 1.0))
        self.assertEqual(high["band"], "high")
        # water 25 + groundwater 15 + water stress 0.75*10 + road 15 + services 10 + deficiencies 2/4*10
        self.assertEqual(high["score"], 77.5)
        self.assertEqual(high["contributions"][0]["factor"], "water_source_present")
        self.assertEqual(
            round(sum(item["points"] for item in high["contributions"]), 1),
            round(high["score"] * 1.0, 1),  # every factor known, so points sum to the score
        )

    def test_unknown_facts_lower_confidence_and_too_few_known_facts_withhold_a_score(self):
        partial = need_index({**DEFAULTS, "groundwater_status": None, "water_stress_status": "unrecognised"})
        self.assertEqual(partial["confidence"], 0.75)
        self.assertEqual(set(partial["missing_factors"]), {"groundwater_status", "water_stress_status"})
        sparse = need_index({"water_source_present": False})
        self.assertIsNone(sparse["score"])
        self.assertEqual(sparse["band"], "insufficient_data")

    def test_similarity_ignores_unknowns_and_requires_enough_shared_facts(self):
        a = feature_vector(DEFAULTS)
        self.assertEqual(similarity(a, a)[0], 1.0)
        far = feature_vector({**DEFAULTS, **NEEDY, "claim_right_type": "CFR", "has_active_title": False})
        self.assertLess(similarity(a, far)[0], 0.75)
        # A well-served case must not count as similar to a water-stressed one.
        self.assertLess(similarity(a, feature_vector({**DEFAULTS, **NEEDY}))[0], 0.75)
        self.assertIsNone(similarity(a, feature_vector({"road_access": True}))[0])


class InsightServiceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.reviewer = User(external_id="insight-reviewer", role="reviewer")
        self.owner = User(external_id="insight-owner", role="user")
        self.session.add_all([self.reviewer, self.owner]); self.session.flush()
        self.village = FRAVillageProfile(
            state_code="TN", state_name="Tamil Nadu", district_code="TN-01", district_name="Salem",
            block_code="TN-01-01", block_name="Yercaud", village_code="TN-01-01-001",
            village_name="Kottachedu", boundary=BOUNDARY, tribal_groups_json=[], socioeconomic_json={},
            provenance_json={}, reference_version="test-v1",
        )
        self.rule = SchemeRuleSet(
            scheme_code="JJM", display_name="Jal Jeevan Mission review", version="r1",
            required_facts_json=["water_source_present"], condition_json={"absent": {"fact": "water_source_present"}},
            required_evidence_json=["water_source_present"], recommendation_text="Refer.",
            source_reference="candidate://rule", created_by=self.reviewer.id,
        )
        self.session.add_all([self.village, self.rule]); self.session.flush()
        self.clock = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def tearDown(self):
        self.session.close(); self.engine.dispose()

    def _case(self, number, facts, outcome=None, owner=None):
        holder = RightsHolder(display_name=f"Holder {number}", holder_type="individual")
        claim = FRAClaim(claim_number=number, right_type="IFR", status="granted", rights_holder=holder,
                         village=self.village, submitted_by=(owner or self.reviewer).id)
        self.session.add(claim); self.session.flush()
        self.clock += timedelta(minutes=1)
        self.session.add(DSSFactSnapshot(
            claim_id=claim.id, derivation_version=CURRENT_FACT_VERSION, idempotency_key=str(uuid.uuid4()),
            facts_json=envelope(facts), sources_json={}, created_by=self.reviewer.id, created_at=self.clock,
        ))
        if outcome:
            self.session.add(DSSRecommendation(
                claim=claim, rule_set=self.rule, rule_version="r1", actor_id=self.reviewer.id,
                idempotency_key=str(uuid.uuid4()), outcome=outcome, input_json={}, output_json={},
                created_at=self.clock,
            ))
        self.session.flush()
        return claim

    def test_ranks_by_need_and_suggests_schemes_recommended_for_similar_cases(self):
        needy = {**NEEDY}
        for index in range(3):
            self._case(f"PEER-{index}", needy, outcome="recommended")
        target = self._case("TARGET", needy)                      # never evaluated for JJM
        insufficient = self._case("GAP", needy, outcome="insufficient_data")
        decided = self._case("DECIDED", needy, outcome="not_recommended")
        self._case("WELL-SERVED", {})

        result = dss_insights(self.session, privileged=True)
        by_number = {item["claim_number"]: item for item in result["items"]}

        self.assertEqual(result["items"][-1]["claim_number"], "WELL-SERVED")
        self.assertEqual(by_number["WELL-SERVED"]["priority_rank"], len(result["items"]))
        suggestion = by_number["TARGET"]["suggestions"][0]
        self.assertEqual((suggestion["scheme_code"], suggestion["own_rule_outcome"]), ("JJM", "not_evaluated"))
        self.assertEqual(suggestion["supporting_cases"], 3)
        self.assertEqual(by_number["GAP"]["suggestions"][0]["own_rule_outcome"], "insufficient_data")
        # A governed rule outcome is never contradicted.
        self.assertEqual(by_number["DECIDED"]["suggestions"], [])
        self.assertEqual(by_number["WELL-SERVED"]["suggestions"], [])
        self.assertIn("similar_cases", by_number["TARGET"])
        self.assertIn("do not determine eligibility", result["disclaimer"])
        self.assertEqual(result["summary"]["by_need_band"]["high"], 6)
        self.assertEqual(target.claim_number, "TARGET"); self.assertTrue(insufficient and decided)

    def test_owners_see_only_their_cases_and_no_other_claim_identifiers(self):
        for index in range(3):
            self._case(f"PEER-{index}", NEEDY, outcome="recommended")
        own = self._case("OWN", NEEDY, owner=self.owner)
        visible = select(FRAClaim.id).where(FRAClaim.submitted_by == self.owner.id)

        result = dss_insights(self.session, visible_claim_ids=visible, privileged=False)

        self.assertEqual([item["claim_id"] for item in result["items"]], [str(own.id)])
        self.assertNotIn("similar_cases", result["items"][0])
        self.assertEqual(result["items"][0]["suggestions"][0]["scheme_code"], "JJM")

    def test_too_few_comparable_cases_produce_no_suggestion(self):
        self._case("PEER-0", NEEDY, outcome="recommended")
        self._case("TARGET", NEEDY)
        target = next(i for i in dss_insights(self.session)["items"] if i["claim_number"] == "TARGET")
        self.assertEqual(target["suggestions"], [])


if __name__ == "__main__":
    unittest.main()


import tests.test_fra_planning_api as planning_api  # noqa: E402  (module import: avoid re-collecting its tests)


class InsightAPITests(unittest.TestCase):
    setUp = planning_api.FRAPlanningAPITests.setUp
    tearDown = planning_api.FRAPlanningAPITests.tearDown
    headers = staticmethod(planning_api.FRAPlanningAPITests.headers)

    def test_insights_endpoint_is_scoped_by_role_and_hides_peer_identifiers(self):
        with self.factory() as session:
            claim = session.scalar(select(FRAClaim).where(FRAClaim.claim_number == "TN-PLAN-1"))
            reviewer = session.scalar(select(User).where(User.external_id == "planning-reviewer"))
            session.add(DSSFactSnapshot(
                claim_id=claim.id, derivation_version=CURRENT_FACT_VERSION, idempotency_key="api-insight",
                facts_json=envelope(NEEDY), sources_json={}, created_by=reviewer.id,
            ))
            session.commit()
            claim_id = str(claim.id)

        anonymous = self.client.get("/api/fra/dss/insights")
        self.assertEqual(anonymous.status_code, 401)
        owner_view = self.client.get("/api/fra/dss/insights", headers=self.headers())
        self.assertEqual(owner_view.status_code, 200)
        self.assertEqual(owner_view.json()["items"], [])  # the claim belongs to the reviewer
        staff = self.client.get("/api/fra/dss/insights?right_type=IFR", headers=self.headers("planning-reviewer"))
        self.assertEqual(staff.status_code, 200)
        body = staff.json()
        self.assertEqual([item["claim_id"] for item in body["items"]], [claim_id])
        self.assertEqual(body["items"][0]["need"]["band"], "high")
        self.assertEqual(body["method"]["version"], "fra-dss-insights-v1")
        self.assertIn("similar_cases", body["items"][0])
        other_type = self.client.get("/api/fra/dss/insights?right_type=CFR", headers=self.headers("planning-reviewer"))
        self.assertEqual(other_type.json()["items"], [])
        hidden = self.client.get(f"/api/fra/dss/insights?claim_id={claim_id}", headers=self.headers())
        self.assertEqual(hidden.status_code, 404)

"""Jurisdiction-scoped reviewer access (district / block) across FRA routes."""

from datetime import datetime, timedelta, timezone
import unittest

import jwt
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.auth import AuthenticatedUser, settings
from app.db.base import Base
from app.db.fra_completion_models import FRAVillageProfile
from app.db.fra_models import FRAClaim, RightsHolder
from app.db.jurisdiction_models import UserJurisdiction
from app.db.models import AuditEvent, User
from app.db.session import get_db
from app.main import app
from app.services.jurisdiction import JurisdictionError, area_matches, resolve_location
from tests.test_fra_reports import BOUNDARY


def reviewer(*areas):
    return AuthenticatedUser("id", "r", "reviewer", None, tuple(areas))


class ScopeRuleTests(unittest.TestCase):
    def test_area_matching_is_by_district_and_optional_block(self):
        areas = (("Thanjavur", None), ("Salem", "Attur"))
        self.assertTrue(area_matches({"district": "thanjavur ", "block": "Any"}, areas))
        self.assertTrue(area_matches({"district": "Salem", "block": "attur"}, areas))
        self.assertFalse(area_matches({"district": "Salem", "block": "Omalur"}, areas))
        self.assertFalse(area_matches({"district": None, "block": None}, areas))  # unknown location fails closed

    def test_resolve_location_pins_single_area_and_refuses_others(self):
        self.assertEqual(resolve_location(reviewer(("Thanjavur", None))), ("Thanjavur", None, None))
        self.assertEqual(resolve_location(reviewer(("Salem", "Attur")), "salem"), ("salem", "Attur", None))
        with self.assertRaises(JurisdictionError) as outside:
            resolve_location(reviewer(("Thanjavur", None)), "Salem")
        self.assertEqual(outside.exception.status_code, 403)
        with self.assertRaises(JurisdictionError) as choose:
            resolve_location(reviewer(("Thanjavur", None), ("Salem", None)))
        self.assertEqual(choose.exception.status_code, 400)
        state_wide = AuthenticatedUser("id", "a", "admin", None, (("Thanjavur", None),))
        self.assertEqual(resolve_location(state_wide, "Salem"), ("Salem", None, None))


class JurisdictionAPITests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False},
                                    poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)

        def db_override():
            with self.factory() as session:
                yield session

        app.dependency_overrides[get_db] = db_override
        with self.factory() as session:
            users = {name: User(external_id=name, display_name=name, role=role) for name, role in (
                ("scoped", "reviewer"), ("statewide", "reviewer"), ("boss", "admin"), ("citizen", "user"))}
            session.add_all(users.values()); session.flush()
            self.claims = {}
            for district, block, code in (("Thanjavur", "Kumbakonam", "TJ"), ("Salem", "Attur", "SL")):
                village = FRAVillageProfile(
                    state_code="TN", state_name="Tamil Nadu", district_code=f"TN-{code}", district_name=district,
                    block_code=f"TN-{code}-1", block_name=block, village_code=f"TN-{code}-1-1",
                    village_name=f"{district} village", boundary=BOUNDARY, tribal_groups_json=[],
                    socioeconomic_json={}, provenance_json={"synthetic": True}, reference_version="t", synthetic=True)
                session.add(village); session.flush()
                claim = FRAClaim(claim_number=f"{code}-1", right_type="CFR", status="submitted",
                                 rights_holder=RightsHolder(display_name=f"{code} holder", holder_type="community"),
                                 submitted_by=users["citizen"].id, village_id=village.id, provenance_json={"synthetic": True})
                session.add(claim); session.flush()
                self.claims[district] = (str(claim.id), str(village.id))
            session.add(UserJurisdiction(user_id=users["scoped"].id, district="Thanjavur", department="forest",
                                         granted_by=users["boss"].id))
            session.commit()
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close(); app.dependency_overrides.clear(); self.engine.dispose()

    @staticmethod
    def headers(external_id):
        now = datetime.now(timezone.utc)
        token = jwt.encode({"sub": external_id, "iat": now, "exp": now + timedelta(minutes=5),
                            "iss": settings.auth_issuer, "aud": settings.auth_audience},
                           settings.auth_secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    def test_session_reports_scope_and_department(self):
        data = self.client.get("/api/auth/session", headers=self.headers("scoped")).json()
        self.assertTrue(data["restricted"])
        self.assertEqual(data["jurisdictions"], [{"district": "Thanjavur", "block": None}])
        self.assertEqual((data["scope"], data["department"]), ("Thanjavur", "forest"))
        self.assertFalse(self.client.get("/api/auth/session", headers=self.headers("statewide")).json()["restricted"])

    def test_restricted_reviewer_sees_and_opens_only_cases_in_scope(self):
        scoped, statewide = self.headers("scoped"), self.headers("statewide")
        numbers = lambda h: sorted(item["claim_number"] for item in self.client.get("/api/fra/cases", headers=h).json()["items"])
        self.assertEqual(numbers(scoped), ["TJ-1"])
        self.assertEqual(numbers(statewide), ["SL-1", "TJ-1"])
        self.assertEqual(self.client.get(f"/api/fra/cases/{self.claims['Thanjavur'][0]}", headers=scoped).status_code, 200)
        self.assertEqual(self.client.get(f"/api/fra/cases/{self.claims['Salem'][0]}", headers=scoped).status_code, 404)
        self.assertEqual(self.client.get("/api/fra/cases?district=Salem", headers=scoped).status_code, 403)

    def test_location_filtered_views_are_pinned_to_the_assigned_district(self):
        scoped = self.headers("scoped")
        for path in ("/api/fra/dashboard/verifier", "/api/fra/dashboard/planner", "/api/fra/dashboard/actions",
                     "/api/fra/land-cover/monitoring"):
            self.assertEqual(self.client.get(path, headers=scoped).status_code, 200, path)
            self.assertEqual(self.client.get(path + "?district=Salem", headers=scoped).status_code, 403, path)
        monitoring = self.client.get("/api/fra/land-cover/monitoring", headers=scoped).json()
        self.assertEqual([item["claim_number"] for item in monitoring["items"]], ["TJ-1"])
        batch = self.client.post("/api/fra/land-cover/batch", json={"district": "Salem"}, headers=scoped)
        self.assertEqual(batch.status_code, 403)

    def test_atlas_gives_full_detail_in_scope_and_public_view_elsewhere(self):
        scoped = self.headers("scoped")
        count = lambda path, h: self.client.get(path, headers=h).json()["claim_count"]
        self.assertEqual(count("/api/fra/atlas/summary", scoped), 1)  # pinned to Thanjavur
        self.assertEqual(count("/api/fra/atlas/summary", self.headers("statewide")), 2)
        # Outside the jurisdiction the request still works, with the public (non-privileged) view.
        self.assertEqual(self.client.get("/api/fra/atlas/features?district=Salem&layers=claim", headers=scoped).status_code, 200)

    def test_sensors_are_limited_to_the_jurisdiction(self):
        scoped, statewide = self.headers("scoped"), self.headers("statewide")
        body = lambda code, district: {"device_code": code, "sensor_kind": "rainfall", "village_id": self.claims[district][1]}
        self.assertEqual(self.client.post("/api/iot/devices", json=body("RG-SL", "Salem"), headers=scoped).status_code, 403)
        self.assertEqual(self.client.post("/api/iot/devices", json=body("RG-TJ", "Thanjavur"), headers=scoped).status_code, 201)
        salem = self.client.post("/api/iot/devices", json=body("RG-SL", "Salem"), headers=statewide).json()["device"]
        self.assertEqual([item["device_code"] for item in self.client.get("/api/iot/devices", headers=scoped).json()["items"]], ["RG-TJ"])
        self.assertEqual(self.client.get(f"/api/iot/devices/{salem['id']}/readings", headers=scoped).status_code, 404)
        self.assertEqual(len(self.client.get("/api/iot/devices", headers=statewide).json()["items"]), 2)

    def test_admin_assigns_validates_and_audits_jurisdictions(self):
        boss, scoped = self.headers("boss"), self.headers("scoped")
        self.assertEqual(self.client.put("/api/admin/users/statewide/jurisdictions", json={"areas": []}, headers=scoped).status_code, 403)
        bad = self.client.put("/api/admin/users/statewide/jurisdictions", json={"areas": [{"district": "Atlantis"}]}, headers=boss)
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(self.client.put("/api/admin/users/boss/jurisdictions", json={"areas": [{"district": "Salem"}]},
                                         headers=boss).status_code, 422)  # admins stay state-wide
        updated = self.client.put("/api/admin/users/statewide/jurisdictions",
                                  json={"areas": [{"district": "Salem", "block": "Attur"}], "department": "revenue"}, headers=boss)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["areas"], [{"district": "Salem", "block": "Attur"}])
        cases = self.client.get("/api/fra/cases", headers=self.headers("statewide")).json()["items"]
        self.assertEqual([item["claim_number"] for item in cases], ["SL-1"])
        self.client.put("/api/admin/users/statewide/jurisdictions", json={"areas": []}, headers=boss)
        self.assertEqual(len(self.client.get("/api/fra/cases", headers=self.headers("statewide")).json()["items"]), 2)
        listing = self.client.get("/api/admin/jurisdictions", headers=boss).json()
        self.assertIn("forest", listing["departments"])
        with self.factory() as session:
            self.assertEqual(len(session.scalars(select(AuditEvent).where(AuditEvent.action == "user_jurisdictions_set")).all()), 2)

    def test_multiple_areas_require_choosing_one_for_filtered_views(self):
        with self.factory() as session:
            scoped = session.scalar(select(User).where(User.external_id == "scoped"))
            boss = session.scalar(select(User).where(User.external_id == "boss"))
            session.add(UserJurisdiction(user_id=scoped.id, district="Salem", granted_by=boss.id)); session.commit()
        headers = self.headers("scoped")
        self.assertEqual(self.client.get("/api/fra/dashboard/verifier", headers=headers).status_code, 400)
        self.assertEqual(self.client.get("/api/fra/dashboard/verifier?district=Salem", headers=headers).status_code, 200)
        self.assertEqual(len(self.client.get("/api/fra/cases", headers=headers).json()["items"]), 2)


if __name__ == "__main__":
    unittest.main()

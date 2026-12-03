"""Advisory potential-FRA-area candidates in the FRA Atlas."""

import json
import unittest
import uuid
from datetime import date

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.fra_completion_models import AssetFeature, FRAVillageProfile
from app.db.fra_models import FRAClaim, FRAGeometryVersion, RightsHolder
from app.db.fra_operational_models import SpatialImportBatch, SpatialReferenceFeature
from app.db.models import User
from app.services.fra_atlas import AtlasFilters, atlas_features, atlas_summary, import_village_profiles
from app.services.fra_spatial_policy import _area_sqm
from tests.test_fra_atlas import atlas_payload


def box(west, south, east, north):
    return {"type": "MultiPolygon", "coordinates": [[[
        [west, south], [east, south], [east, north], [west, north], [west, south],
    ]]]}


# Kottur village spans 79.10-79.12 E, 10.70-10.72 N (see atlas_payload).
FOREST = box(79.10, 10.70, 79.11, 10.72)          # west half of the village
LIVE_CLAIM = box(79.10, 10.70, 79.105, 10.71)      # submitted claim inside the forest
REJECTED_CLAIM = box(79.105, 10.71, 79.11, 10.72)  # rejected: must not cover land
FARM = box(79.106, 10.701, 79.108, 10.703)         # verified cultivation, unclaimed forest
UNVERIFIED_HOME = box(79.102, 10.715, 79.103, 10.716)


class PotentialAreaTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        admin = User(external_id=f"admin-{uuid.uuid4()}", display_name="Admin", role="admin")
        self.session.add(admin)
        self.session.flush()
        self.admin = admin
        import_village_profiles(self.session, atlas_payload(), actor_id=admin.id)
        self.village = self.session.scalar(
            select(FRAVillageProfile).where(FRAVillageProfile.village_name == "Kottur")
        )

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def _forest(self):
        batch = SpatialImportBatch(
            dataset_kind="forest_area", source_authority="Synthetic forest reference",
            source_version="demo-1", state="published", record_count=1, valid_count=1,
            provenance_json={}, synthetic=True, created_by=self.admin.id,
            reviewed_by=self.admin.id, idempotency_key=f"forest-{uuid.uuid4()}",
        )
        self.session.add(batch)
        self.session.flush()
        self.session.add(SpatialReferenceFeature(
            import_batch=batch, dataset_kind="forest_area", source_authority=batch.source_authority,
            source_version=batch.source_version, source_record_id="forest-1", geometry=FOREST,
            properties_json={"name": "Reserve forest block"}, provenance_json={},
            published=True, synthetic=True,
        ))

    def _claim(self, number, status, geometry):
        holder = RightsHolder(display_name=f"Holder {number}", holder_type="individual", claimant_category="ST")
        claim = FRAClaim(
            claim_number=number, right_type="IFR", status=status, rights_holder=holder,
            village=self.village, submitted_by=self.admin.id, provenance_json={"synthetic": True},
        )
        self.session.add_all([claim, FRAGeometryVersion(
            claim=claim, version=1, geometry=geometry, source="reviewed_boundary",
            provenance_json={}, boundary_quality="reviewed", created_by=self.admin.id,
        )])

    def _asset(self, asset_class, geometry, state):
        self.session.add(AssetFeature(
            village_id=self.village.id, asset_class=asset_class, polygon_geometry=geometry,
            observed_value_json={"present": True}, acquired_at=date(2026, 1, 2), confidence=.8,
            source_type="model", source_reference="scene-1", provenance_json={},
            verification_state=state, synthetic=True,
        ))

    def _scenario(self):
        self._forest()
        self._claim("TN-LIVE-1", "submitted", LIVE_CLAIM)
        self._claim("TN-REJECTED-1", "rejected", REJECTED_CLAIM)
        self._asset("agricultural_land", FARM, "verified")
        self._asset("homestead", UNVERIFIED_HOME, "unverified")
        self.session.flush()

    def _potential(self, *, privileged=True, **filters):
        collection = atlas_features(
            self.session, AtlasFilters(layers=("potential_fra_area",), **filters), privileged=privileged,
        )
        return [item for item in collection["features"] if item["properties"]["kind"] == "potential"]

    def test_unclaimed_forest_and_verified_cultivation_become_advisory_candidates(self):
        self._scenario()
        features = {item["properties"]["suggested_right_type"]: item for item in self._potential()}

        self.assertEqual(set(features), {"CFR", "IFR"})
        cfr, ifr = features["CFR"]["properties"], features["IFR"]["properties"]
        # A live claim is subtracted; the rejected claim does not cover any land.
        self.assertAlmostEqual(cfr["area_sqm"], _area_sqm(FOREST) - _area_sqm(LIVE_CLAIM), delta=5)
        self.assertAlmostEqual(cfr["excluded_claim_area_sqm"], _area_sqm(LIVE_CLAIM), delta=5)
        # Only the verified farm counts; the unverified homestead never creates evidence.
        self.assertAlmostEqual(ifr["area_sqm"], _area_sqm(FARM), delta=5)
        self.assertEqual(ifr["evidence_asset_count"], 1)
        self.assertEqual(ifr["basis"], "occupation_evidence_on_unclaimed_forest_land")
        for item in (cfr, ifr):
            self.assertEqual(item["legal_role"], "advisory_candidate_not_a_claim")
            self.assertEqual(item["status"], "advisory_candidate")
            self.assertTrue(item["synthetic"])
            self.assertIn("not a claim", item["disclaimer"])
            self.assertEqual(item["forest_sources"][0]["dataset_kind"], "forest_area")

    def test_filters_apply_and_unprivileged_users_see_no_evidence_identifiers(self):
        self._scenario()
        self.assertEqual(
            [item["properties"]["suggested_right_type"] for item in self._potential(right_type="IFR")], ["IFR"],
        )
        self.assertEqual(self._potential(status="granted"), [])
        self.assertEqual(self._potential(claimant_category="ST"), [])
        self.assertEqual(self._potential(village="Maruthur Demo"), [])
        self.assertEqual(self._potential(min_area_sqm=10_000_000), [])
        public = self._potential(privileged=False)
        self.assertEqual(len(public), 2)
        self.assertNotIn("evidence_asset_ids", json.dumps(public))
        self.assertNotIn("village_id", json.dumps(public))

    def test_no_forest_reference_means_no_candidates_and_summary_totals_match(self):
        self._claim("TN-LIVE-1", "submitted", LIVE_CLAIM)
        self._asset("agricultural_land", FARM, "verified")
        self.session.flush()
        self.assertEqual(self._potential(), [])
        self.assertEqual(atlas_summary(self.session, AtlasFilters()).potential_candidate_count, 0)

        self._forest()
        self.session.flush()
        summary = atlas_summary(self.session, AtlasFilters())
        features = self._potential()
        self.assertEqual(summary.potential_candidate_count, 2)
        self.assertAlmostEqual(
            summary.potential_cfr_area_sqm,
            sum(f["properties"]["area_sqm"] for f in features if f["properties"]["suggested_right_type"] == "CFR"),
        )

    def test_fully_claimed_forest_leaves_no_candidate(self):
        self._forest()
        self._claim("TN-CFR-1", "granted", FOREST)
        self._asset("agricultural_land", FARM, "verified")
        self.session.flush()
        self.assertEqual(self._potential(), [])


if __name__ == "__main__":
    unittest.main()

import unittest

from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

from app.db.base import Base
from app.db.models import ClaimConflict, Parcel


class DatabaseModelTests(unittest.TestCase):
    def test_metadata_creates_all_land_claim_tables(self):
        engine = create_engine("sqlite+pysqlite:///:memory:")

        Base.metadata.create_all(engine)

        self.assertEqual(
            set(inspect(engine).get_table_names()),
            {
                "administrative_aliases",
                "audit_events",
                "claim_conflicts",
                "claims",
                "documents",
                "ocr_results",
                "parcels",
                "notifications",
                "users",
                "contact_otps", "account_credentials", "user_plots", "community_profiles",
                "land_cover_analyses", "ocr_page_artifacts", "sensor_devices", "sensor_readings", "user_jurisdictions",
                "plot_submissions", "portal_publications", "user_resources",
                "support_tickets", "ticket_messages", "ticket_attachments",
                "rights_holders",
                "gram_sabhas",
                "fra_claims",
                "fra_decisions",
                "fra_geometry_versions",
                "fra_evidence_items",
                "fra_titles",
                "satellite_observations",
                "scheme_rule_sets",
                "dss_recommendations",
                "fra_import_batches",
                "fra_archive_records",
                "fra_extraction_runs",
                "fra_field_reviews",
                "processing_jobs",
                "model_versions",
                "inference_runs",
                "fra_village_profiles",
                "fra_village_asset_profiles",
                "asset_features",
                "dss_referrals",
                "report_artifacts",
                "fra_intake_items",
                "spatial_import_batches",
                "spatial_reference_features",
                "imagery_scenes",
                "imagery_artifacts",
                "dss_fact_snapshots",
                "scheme_catalog_entries",
            },
        )

    def test_parcel_uses_postgis_multipolygon_in_postgresql(self):
        ddl = str(
            CreateTable(Parcel.__table__).compile(dialect=postgresql.dialect())
        ).upper()

        self.assertIn("GEOMETRY(MULTIPOLYGON,4326)", ddl.replace(" ", ""))

    def test_conflict_pair_and_type_are_unique(self):
        constraints = {
            tuple(column.name for column in constraint.columns)
            for constraint in ClaimConflict.__table__.constraints
            if hasattr(constraint, "columns")
        }

        self.assertIn(("claim_a_id", "claim_b_id", "conflict_type"), constraints)


if __name__ == "__main__":
    unittest.main()

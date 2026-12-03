"""IoT sensor registration, token authentication, validation, idempotency and flags."""

from datetime import datetime, timedelta, timezone
import unittest

from sqlalchemy import func, select

from app.db.sensor_models import SensorDevice, SensorReading
from app.db.models import AuditEvent
from app.services import iot_sensors as service
import tests.test_fra_planning_api as planning_api  # module import: avoid re-collecting its tests


class IoTSensorUnitTests(unittest.TestCase):
    def test_quality_flag_uses_reference_limits_only_where_they_exist(self):
        self.assertEqual(service.quality_flag("fluoride_mg_l", 2.1), "above_reference")
        self.assertEqual(service.quality_flag("fluoride_mg_l", 1.5), "within_reference")
        self.assertEqual(service.quality_flag("water_ph", 6.2), "below_reference")
        self.assertEqual(service.quality_flag("water_ph", 7.4), "within_reference")
        self.assertEqual(service.quality_flag("depth_to_water_m", 40), "no_reference")

    def test_every_kind_reports_only_registered_metrics(self):
        for kind, metrics in service.KIND_METRICS.items():
            self.assertTrue(metrics)
            self.assertTrue(metrics <= set(service.METRICS), kind)
        self.assertTrue(set(service.REFERENCE_LIMITS) <= service.KIND_METRICS["water_quality"])


class IoTSensorAPITests(unittest.TestCase):
    setUp = planning_api.FRAPlanningAPITests.setUp
    tearDown = planning_api.FRAPlanningAPITests.tearDown
    headers = staticmethod(planning_api.FRAPlanningAPITests.headers)

    def register(self, **overrides):
        body = {"device_code": "WQ-KOTTUR-01", "display_name": "Kottur hand pump", "sensor_kind": "water_quality",
                "village_id": self.village_id, "longitude": 79.38, "latitude": 10.96}
        body.update(overrides)
        return self.client.post("/api/iot/devices", json=body, headers=self.headers("planning-reviewer"))

    def post_readings(self, token, readings, device_code="WQ-KOTTUR-01"):
        return self.client.post("/api/iot/readings", json={"device_code": device_code, "readings": readings},
                                headers={"X-Device-Token": token} if token is not None else {})

    def test_registration_is_staff_only_and_token_is_shown_once_and_stored_hashed(self):
        body = {"device_code": "WQ-X", "sensor_kind": "water_quality", "village_id": self.village_id}
        self.assertEqual(self.client.post("/api/iot/devices", json=body).status_code, 401)
        self.assertEqual(self.client.post("/api/iot/devices", json=body, headers=self.headers()).status_code, 403)
        self.assertEqual(self.client.get("/api/iot/devices", headers=self.headers()).status_code, 403)

        response = self.register()
        self.assertEqual(response.status_code, 201, response.text)
        data = response.json()
        token = data["device_token"]
        self.assertGreaterEqual(len(token), 40)
        self.assertEqual(data["device"]["village"], "Kottur Demo")
        self.assertFalse(data["device"]["synthetic"])
        with self.factory() as session:
            device = session.scalar(select(SensorDevice))
            self.assertNotEqual(device.token_hash, token)
            self.assertNotIn(token, str(device.provenance_json))
            self.assertEqual(session.scalar(select(func.count()).select_from(AuditEvent)
                                            .where(AuditEvent.action == "sensor_device_registered")), 1)
        listing = self.client.get("/api/iot/devices", headers=self.headers("planning-reviewer")).json()
        self.assertEqual(listing["count"], 1)
        self.assertNotIn("device_token", listing["items"][0])
        self.assertNotIn("token_hash", str(listing))

        self.assertEqual(self.register().status_code, 422)  # duplicate code
        self.assertEqual(self.register(device_code="WQ-NOWHERE", village_id=None).status_code, 422)
        self.assertEqual(self.register(device_code="WQ-HALF", latitude=None).status_code, 422)

    def test_ingestion_authenticates_validates_flags_and_is_idempotent(self):
        token = self.register().json()["device_token"]
        now = datetime.now(timezone.utc)
        batch = [
            {"metric": "fluoride_mg_l", "value": 2.4, "unit": "mg/L", "measured_at": (now - timedelta(hours=2)).isoformat(),
             "idempotency_key": "f-1"},
            {"metric": "water_ph", "value": 7.1, "measured_at": (now - timedelta(hours=2)).isoformat(),
             "idempotency_key": "ph-1"},
        ]
        self.assertEqual(self.post_readings(None, batch).status_code, 401)
        self.assertEqual(self.post_readings("wrong-token", batch).status_code, 401)
        self.assertEqual(self.post_readings(token, batch, device_code="UNKNOWN").status_code, 401)

        first = self.post_readings(token, batch)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json(), {"device_code": "WQ-KOTTUR-01", "stored": 2, "duplicates": 0, "flagged": 1})
        again = self.post_readings(token, batch).json()
        self.assertEqual((again["stored"], again["duplicates"]), (0, 2))

        # Invalid rows refuse the whole batch: nothing from it is stored.
        for bad in (
            {"metric": "soil_ph", "value": 6.0, "measured_at": now.isoformat()},          # wrong kind
            {"metric": "water_ph", "value": 15.0, "measured_at": now.isoformat()},        # physically impossible
            {"metric": "tds_mg_l", "value": 300, "unit": "ppm", "measured_at": now.isoformat()},  # wrong unit
            {"metric": "water_ph", "value": 7.0, "measured_at": (now + timedelta(days=1)).isoformat()},  # future
        ):
            ok = {"metric": "turbidity_ntu", "value": 1.0, "measured_at": now.isoformat(), "idempotency_key": "t-ok"}
            self.assertEqual(self.post_readings(token, [ok, bad]).status_code, 422, bad)
        with self.factory() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(SensorReading)), 2)

        listing = self.client.get("/api/iot/devices", headers=self.headers("planning-reviewer")).json()
        item = listing["items"][0]
        self.assertEqual(listing["flagged_devices"], 1)
        self.assertEqual([flag["metric"] for flag in item["flags"]], ["fluoride_mg_l"])
        self.assertIsNotNone(item["last_seen_at"])
        self.assertIn("IS 10500", listing["reference_source"])
        readings = self.client.get(f"/api/iot/devices/{item['id']}/readings",
                                   headers=self.headers("planning-reviewer")).json()
        self.assertEqual(len(readings["items"]), 2)

    def test_deactivation_and_rotation_revoke_old_tokens(self):
        data = self.register().json()
        device_id, token = data["device"]["id"], data["device_token"]
        reading = [{"metric": "water_ph", "value": 7.0, "measured_at": datetime.now(timezone.utc).isoformat()}]
        reviewer = self.headers("planning-reviewer")

        self.assertEqual(self.client.patch(f"/api/iot/devices/{device_id}", json={"active": False}, headers=reviewer).status_code, 200)
        self.assertEqual(self.post_readings(token, reading).status_code, 401)
        self.client.patch(f"/api/iot/devices/{device_id}", json={"active": True}, headers=reviewer)
        self.assertEqual(self.post_readings(token, reading).status_code, 200)

        rotated = self.client.post(f"/api/iot/devices/{device_id}/token", headers=reviewer).json()["device_token"]
        self.assertEqual(self.post_readings(token, reading).status_code, 401)
        self.assertEqual(self.post_readings(rotated, reading).status_code, 200)
        self.assertEqual(self.client.post(f"/api/iot/devices/{device_id}/token", headers=self.headers()).status_code, 403)

    def test_demo_script_creates_only_labelled_synthetic_devices_and_is_repeatable(self):
        import contextlib, io, json, sys
        from unittest.mock import patch
        from scripts import seed_synthetic_sensors as demo

        def run(*argv):
            out = io.StringIO()
            with patch.object(demo, "get_session_factory", return_value=self.factory), \
                    patch.object(sys, "argv", ["seed", *argv]), contextlib.redirect_stdout(out):
                demo.main()
            return json.loads(out.getvalue())

        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            run("--actor", "planning-reviewer")  # missing --confirm-synthetic
        first = run("--actor", "planning-reviewer", "--confirm-synthetic")
        self.assertTrue(first["synthetic"])
        self.assertEqual(len(first["devices"]), len(demo.PROFILES))
        self.assertTrue(all(item["device_code"].startswith("DEMO-") for item in first["devices"]))
        second = run("--actor", "planning-reviewer", "--confirm-synthetic")
        self.assertEqual(sum(item["stored"] for item in second["devices"]), 0)
        self.assertTrue(all(item["new_device_token"] is None for item in second["devices"]))
        with self.factory() as session:
            self.assertTrue(all(device.synthetic for device in session.scalars(select(SensorDevice))))
        listing = self.client.get("/api/iot/devices", headers=self.headers("planning-reviewer")).json()
        self.assertEqual(listing["synthetic_devices"], len(demo.PROFILES))


if __name__ == "__main__":
    unittest.main()


class SensorFactTests(unittest.TestCase):
    setUp = planning_api.FRAPlanningAPITests.setUp
    tearDown = planning_api.FRAPlanningAPITests.tearDown

    def _device_with_depths(self, session, depths, *, synthetic=False, kind="groundwater_level", metric="depth_to_water_m"):
        from app.db.fra_models import FRAClaim
        from app.db.models import User
        claim = session.scalar(select(FRAClaim).where(FRAClaim.claim_number == "TN-PLAN-1"))
        reviewer = session.scalar(select(User).where(User.external_id == "planning-reviewer"))
        device, _ = service.register_device(session, actor_id=reviewer.id, device_code=f"{kind}-{synthetic}",
                                            display_name="", sensor_kind=kind, claim_id=claim.id, synthetic=synthetic)
        now = datetime.now(timezone.utc)
        service.ingest_readings(session, device, [
            {"metric": metric, "value": value, "measured_at": now - timedelta(days=day + 1), "idempotency_key": f"k{day}"}
            for day, value in enumerate(depths)], now=now)
        return claim, reviewer

    def _derive(self, session, claim, reviewer):
        from app.services.dss_facts import CURRENT_FACT_VERSION, derive_facts
        return derive_facts(session, claim, CURRENT_FACT_VERSION, reviewer.id, f"k-{datetime.now().timestamp()}")

    def test_groundwater_depth_fills_unknown_status_with_sensor_provenance(self):
        with self.factory() as session:
            claim, reviewer = self._device_with_depths(session, [24.0, 26.0, 31.0, 22.0])
            snapshot = self._derive(session, claim, reviewer)
            fact = snapshot.facts_json["groundwater_status"]
            self.assertEqual(fact["value"], "high")  # median 25 m -> 20-40 m band
            self.assertEqual(fact["verification_state"], "sensor_observation")
            self.assertEqual(fact["median_depth_to_water_m"], 25.0)
            self.assertEqual(snapshot.sources_json["groundwater_status"]["reading_count"], 4)

    def test_too_few_readings_leave_groundwater_unknown(self):
        with self.factory() as session:
            claim, reviewer = self._device_with_depths(session, [24.0, 26.0])
            self.assertEqual(self._derive(session, claim, reviewer).facts_json["groundwater_status"]["value"], "unknown")

    def test_synthetic_sensors_never_inform_real_villages(self):
        from app.db.fra_completion_models import FRAVillageProfile
        with self.factory() as session:
            for village in session.scalars(select(FRAVillageProfile)):
                village.synthetic = False
            claim, reviewer = self._device_with_depths(session, [50.0, 55.0, 60.0], synthetic=True)
            self.assertEqual(self._derive(session, claim, reviewer).facts_json["groundwater_status"]["value"], "unknown")

    def test_water_quality_exceedances_are_reported_as_quality_flags(self):
        with self.factory() as session:
            claim, reviewer = self._device_with_depths(session, [2.3, 2.1, 1.0], kind="water_quality", metric="fluoride_mg_l")
            flags = self._derive(session, claim, reviewer).facts_json["source_quality_flags"]["value"]["sensor_water_quality_flags"]
            self.assertEqual([(item["metric"], item["value"], item["quality_flag"]) for item in flags],
                             [("fluoride_mg_l", 2.3, "above_reference")])

    def test_published_groundwater_layer_takes_precedence(self):
        from app.services import dss_facts
        from unittest.mock import patch
        with self.factory() as session:
            claim, reviewer = self._device_with_depths(session, [50.0, 55.0, 60.0])
            published = ({"value": "safe", "verification_state": "verified"}, {"verification_state": "verified"})
            with patch.object(dss_facts, "_reference_status", return_value=published):
                fact = self._derive(session, claim, reviewer).facts_json["groundwater_status"]
            self.assertEqual(fact["value"], "safe")

"""Add clearly labelled SYNTHETIC field sensors and readings for demonstration.

Nothing here is a real measurement. Devices are created only for villages that
are themselves marked synthetic, are stored with synthetic=True and a DEMO-
code prefix, and every reading is generated from a fixed random seed. The UI
labels them "(synthetic demo)". Real deployments register devices through
POST /api/iot/devices and post readings through POST /api/iot/readings.

    python -m scripts.seed_synthetic_sensors --actor priya --confirm-synthetic
    docker compose exec api python -m scripts.seed_synthetic_sensors --actor priya --confirm-synthetic

Running it again adds no duplicates: existing DEMO devices are kept and repeated
readings are skipped by their idempotency keys.
"""

import argparse
from datetime import datetime, timedelta, timezone
import json
import random

from sqlalchemy import select

from app.db.fra_completion_models import FRAVillageProfile
from app.db.models import User
from app.db.sensor_models import SensorDevice
from app.db.session import get_session_factory
from app.services import iot_sensors

SEED = 20261202
DAYS = 14
# kind -> metric -> (typical low, typical high); deliberately includes one out-of-limit metric
# so the reference-limit flag is visible in the demo.
PROFILES = {
    "water_quality": {"water_ph": (6.9, 7.8), "tds_mg_l": (350, 900), "turbidity_ntu": (0.5, 3.5),
                      "nitrate_mg_l": (8, 30), "fluoride_mg_l": (1.2, 2.2)},
    "groundwater_level": {"depth_to_water_m": (6, 14)},
    "soil_moisture": {"volumetric_water_content_percent": (14, 32)},
}


def synthetic_readings(kind, rng, now):
    readings = []
    for day in range(DAYS, 0, -1):
        measured = (now - timedelta(days=day)).replace(hour=6, minute=0, second=0, microsecond=0)
        for metric, (low, high) in PROFILES[kind].items():
            readings.append({"metric": metric, "value": round(rng.uniform(low, high), 2),
                             "measured_at": measured, "idempotency_key": f"demo:{metric}:{measured.date()}"})
    return readings


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--actor", required=True, help="external id of the reviewer/admin recorded as registrar")
    parser.add_argument("--villages", type=int, default=3, help="number of synthetic villages to equip (default 3)")
    parser.add_argument("--confirm-synthetic", action="store_true")
    args = parser.parse_args()
    if not args.confirm_synthetic:
        parser.error("Pass --confirm-synthetic to add labelled synthetic sensors and readings.")
    now = datetime.now(timezone.utc)
    report = {"synthetic": True, "devices": []}
    with get_session_factory()() as db:
        actor = db.scalar(select(User).where(User.external_id == args.actor.strip().lower()))
        if actor is None or actor.role not in {"reviewer", "admin"}:
            parser.error("--actor must be an existing reviewer or admin account")
        villages = db.scalars(select(FRAVillageProfile).where(FRAVillageProfile.synthetic.is_(True))
                              .order_by(FRAVillageProfile.village_code).limit(max(1, args.villages))).all()
        if not villages:
            parser.error("No synthetic FRA villages exist; load the synthetic reference data first.")
        for village in villages:
            for kind in PROFILES:
                code = f"DEMO-{kind.upper().replace('_', '-')}-{village.village_code}"[:64]
                device = db.scalar(select(SensorDevice).where(SensorDevice.device_code == code))
                token = None
                if device is None:
                    device, token = iot_sensors.register_device(
                        db, actor_id=actor.id, device_code=code, sensor_kind=kind, village_id=village.id,
                        display_name=f"{village.village_name} {kind.replace('_', ' ')}", synthetic=True,
                        notes="Synthetic demonstration device; readings are generated, not measured.")
                elif not device.synthetic:
                    parser.error(f"{code} exists and is not synthetic; refusing to add generated readings to it.")
                rng = random.Random(f"{SEED}:{code}")
                result = iot_sensors.ingest_readings(db, device, synthetic_readings(kind, rng, now), now=now)
                report["devices"].append({"device_code": code, "village": village.village_name,
                                          "new_device_token": token, **result})
        db.commit()
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

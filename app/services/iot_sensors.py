"""IoT field-sensor contract: device registration, authenticated ingestion, summaries.

Devices are registered by staff against an FRA village or case. Registration
returns a one-time device token; only its SHA-256 digest is stored. A device
(or its gateway) posts batches of readings with that token. Every reading is
checked against the metric's physical range (impossible values are refused),
then flagged against reference limits where an established limit exists.

Reference limits are the BIS IS 10500:2012 *permissible* limits for drinking
water. They are screening flags for follow-up testing, not compliance findings.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets

from sqlalchemy import or_, select

from app.db.fra_completion_models import FRAVillageProfile
from app.db.fra_models import FRAClaim
from app.db.sensor_models import SENSOR_KINDS, SensorDevice, SensorReading
from app.services.audit import record_audit

CONTRACT_VERSION = "fra-iot-sensors-v1"
MAX_BATCH = 500
MAX_CLOCK_SKEW = timedelta(minutes=10)
DISCLAIMER = (
    "Sensor readings are field observations. Reference-limit flags are screening "
    "prompts for confirmatory testing, not compliance or health findings."
)

# metric -> (unit, physical minimum, physical maximum)
METRICS = {
    "volumetric_water_content_percent": ("%", 0, 100),
    "soil_ph": ("pH", 0, 14),
    "organic_carbon_percent": ("%", 0, 100),
    "electrical_conductivity_ds_m": ("dS/m", 0, 50),
    "water_ph": ("pH", 0, 14),
    "tds_mg_l": ("mg/L", 0, 50000),
    "turbidity_ntu": ("NTU", 0, 4000),
    "nitrate_mg_l": ("mg/L", 0, 1000),
    "fluoride_mg_l": ("mg/L", 0, 100),
    "depth_to_water_m": ("m", 0, 1000),
    "rainfall_mm": ("mm", 0, 2000),
    "air_temperature_c": ("°C", -40, 60),
    "relative_humidity_percent": ("%", 0, 100),
}
KIND_METRICS = {
    "soil_moisture": {"volumetric_water_content_percent"},
    "soil_health": {"soil_ph", "organic_carbon_percent", "electrical_conductivity_ds_m"},
    "water_quality": {"water_ph", "tds_mg_l", "turbidity_ntu", "nitrate_mg_l", "fluoride_mg_l"},
    "groundwater_level": {"depth_to_water_m"},
    "rainfall": {"rainfall_mm"},
    "weather": {"air_temperature_c", "relative_humidity_percent"},
}
# BIS IS 10500:2012 permissible limits (absence of an alternate source).
REFERENCE_LIMITS = {
    "water_ph": (6.5, 8.5),
    "tds_mg_l": (None, 2000),
    "turbidity_ntu": (None, 5),
    "nitrate_mg_l": (None, 45),
    "fluoride_mg_l": (None, 1.5),
}
REFERENCE_SOURCE = "BIS IS 10500:2012 permissible limits (drinking water)"


class SensorValidationError(ValueError):
    pass


class SensorAuthenticationError(PermissionError):
    pass


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def register_device(db, *, actor_id, device_code, display_name, sensor_kind, village_id=None,
                    claim_id=None, longitude=None, latitude=None, synthetic=False, notes=""):
    code = " ".join(str(device_code or "").split())
    if not code or len(code) > 64:
        raise SensorValidationError("Device code is required (at most 64 characters).")
    if sensor_kind not in SENSOR_KINDS:
        raise SensorValidationError(f"Sensor kind must be one of: {', '.join(SENSOR_KINDS)}.")
    if village_id is None and claim_id is None:
        raise SensorValidationError("Link the device to an FRA village or an FRA case.")
    if village_id is not None and db.get(FRAVillageProfile, village_id) is None:
        raise SensorValidationError("FRA village not found.")
    if claim_id is not None and db.get(FRAClaim, claim_id) is None:
        raise SensorValidationError("FRA case not found.")
    if (longitude is None) != (latitude is None):
        raise SensorValidationError("Give both longitude and latitude, or neither.")
    if longitude is not None and not (-180 <= longitude <= 180 and -90 <= latitude <= 90):
        raise SensorValidationError("Coordinates are outside the valid range.")
    if db.scalar(select(SensorDevice.id).where(SensorDevice.device_code == code)):
        raise SensorValidationError("A device with this code is already registered.")
    token = secrets.token_urlsafe(32)
    device = SensorDevice(
        device_code=code, display_name=" ".join(str(display_name or code).split())[:200],
        sensor_kind=sensor_kind, village_id=village_id, claim_id=claim_id,
        longitude=longitude, latitude=latitude, token_hash=_digest(token), active=True,
        synthetic=bool(synthetic), provenance_json={"contract_version": CONTRACT_VERSION, "notes": notes[:1000]},
        created_by=actor_id,
    )
    db.add(device)
    db.flush()
    record_audit(db, actor_id=actor_id, action="sensor_device_registered", entity_type="sensor_device",
                 entity_id=device.id, after={"device_code": code, "sensor_kind": sensor_kind, "synthetic": device.synthetic})
    return device, token


def rotate_token(db, device, *, actor_id):
    token = secrets.token_urlsafe(32)
    device.token_hash = _digest(token)
    record_audit(db, actor_id=actor_id, action="sensor_device_token_rotated", entity_type="sensor_device",
                 entity_id=device.id)
    db.flush()
    return token


def set_active(db, device, *, actor_id, active: bool):
    device.active = active
    record_audit(db, actor_id=actor_id, action="sensor_device_activated" if active else "sensor_device_deactivated",
                 entity_type="sensor_device", entity_id=device.id)
    db.flush()


def authenticate_device(db, device_code: str, token: str) -> SensorDevice:
    device = db.scalar(select(SensorDevice).where(SensorDevice.device_code == (device_code or "").strip()))
    expected = device.token_hash if device else _digest("unknown-device")
    if not token or not hmac.compare_digest(expected, _digest(token)) or device is None or not device.active:
        raise SensorAuthenticationError("Unknown device or invalid device token.")
    return device


def quality_flag(metric: str, value: float) -> str:
    low, high = REFERENCE_LIMITS.get(metric, (None, None))
    if low is not None and value < low:
        return "below_reference"
    if high is not None and value > high:
        return "above_reference"
    return "within_reference" if metric in REFERENCE_LIMITS else "no_reference"


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def ingest_readings(db, device: SensorDevice, readings: list[dict], *, now=None) -> dict:
    """Store a batch atomically. Duplicate idempotency keys are skipped, invalid rows refuse the batch."""
    now = now or datetime.now(timezone.utc)
    if not readings or len(readings) > MAX_BATCH:
        raise SensorValidationError(f"Send between 1 and {MAX_BATCH} readings per request.")
    allowed = KIND_METRICS[device.sensor_kind]
    prepared, keys = [], set()
    for index, item in enumerate(readings):
        metric = item.get("metric")
        if metric not in allowed:
            raise SensorValidationError(f"Reading {index}: {device.sensor_kind} devices report {', '.join(sorted(allowed))}.")
        unit, minimum, maximum = METRICS[metric]
        if item.get("unit") not in (None, unit):
            raise SensorValidationError(f"Reading {index}: {metric} must be sent in {unit}.")
        value = item.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or not minimum <= value <= maximum:
            raise SensorValidationError(f"Reading {index}: {metric} must be a number between {minimum} and {maximum}.")
        measured = _aware(item["measured_at"])
        if measured > now + MAX_CLOCK_SKEW:
            raise SensorValidationError(f"Reading {index}: measurement time is in the future.")
        key = str(item.get("idempotency_key") or "").strip()[:128] or f"{metric}:{measured.isoformat()}"
        if key in keys:
            continue
        keys.add(key)
        prepared.append((metric, float(value), unit, measured, key))
    existing = set(db.scalars(select(SensorReading.idempotency_key).where(
        SensorReading.device_id == device.id, SensorReading.idempotency_key.in_(keys))))
    stored, flagged = 0, 0
    for metric, value, unit, measured, key in prepared:
        if key in existing:
            continue
        flag = quality_flag(metric, value)
        flagged += flag in {"above_reference", "below_reference"}
        db.add(SensorReading(device_id=device.id, metric=metric, value=value, unit=unit, measured_at=measured,
                             received_at=now, quality_flag=flag, idempotency_key=key))
        stored += 1
    device.last_seen_at = now
    db.flush()
    return {"stored": stored, "duplicates": len(prepared) - stored, "flagged": flagged}


def latest_by_metric(db, device) -> list[dict]:
    rows = db.scalars(select(SensorReading).where(SensorReading.device_id == device.id)
                      .order_by(SensorReading.measured_at.desc())).all()
    latest = {}
    for row in rows:
        latest.setdefault(row.metric, row)
    return [reading_json(row) for row in sorted(latest.values(), key=lambda item: item.metric)]


def reading_json(row) -> dict:
    return {"metric": row.metric, "value": row.value, "unit": row.unit,
            "measured_at": _aware(row.measured_at).isoformat(), "quality_flag": row.quality_flag,
            "reference_limits": REFERENCE_LIMITS.get(row.metric)}


def device_json(db, device, *, include_latest=True) -> dict:
    village = db.get(FRAVillageProfile, device.village_id) if device.village_id else None
    claim = db.get(FRAClaim, device.claim_id) if device.claim_id else None
    data = {
        "id": str(device.id), "device_code": device.device_code, "display_name": device.display_name,
        "sensor_kind": device.sensor_kind, "metrics": sorted(KIND_METRICS[device.sensor_kind]),
        "village_id": str(device.village_id) if device.village_id else None,
        "village": village.village_name if village else None,
        "district": village.district_name if village else None,
        "claim_id": str(device.claim_id) if device.claim_id else None,
        "claim_number": claim.claim_number if claim else None,
        "longitude": device.longitude, "latitude": device.latitude,
        "active": device.active, "synthetic": device.synthetic,
        "last_seen_at": _aware(device.last_seen_at).isoformat() if device.last_seen_at else None,
    }
    if include_latest:
        data["latest"] = latest_by_metric(db, device)
        data["flags"] = [item for item in data["latest"] if item["quality_flag"] in {"above_reference", "below_reference"}]
    return data


def list_devices(db, *, district=None, village=None, kind=None) -> list[dict]:
    devices = db.scalars(select(SensorDevice).order_by(SensorDevice.device_code)).all()
    result = []
    for device in devices:
        if kind and device.sensor_kind != kind:
            continue
        item = device_json(db, device)
        if district and (item["district"] or "").casefold() != district.casefold():
            continue
        if village and (item["village"] or "").casefold() != village.casefold():
            continue
        result.append(item)
    return result


FACT_WINDOW = timedelta(days=90)
MIN_GROUNDWATER_READINGS = 3
# Depth-to-water class boundaries follow the CGWB depth ranges (m below ground level).
# Mapping them to the DSS stress vocabulary is this project's documented screening
# convention, not a CGWB stage-of-extraction category.
GROUNDWATER_DEPTH_BANDS = ((10.0, "low"), (20.0, "moderate"), (40.0, "high"), (float("inf"), "critical"))
GROUNDWATER_SOURCE_VERSION = f"{CONTRACT_VERSION}:groundwater-depth-v1"


def _devices_for_place(db, *, claim_id, village_id, village_synthetic: bool, kind: str):
    links = [SensorDevice.claim_id == claim_id]
    if village_id is not None:
        links.append(SensorDevice.village_id == village_id)
    devices = db.scalars(select(SensorDevice).where(SensorDevice.sensor_kind == kind,
                                                    SensorDevice.active.is_(True), or_(*links))).all()
    # Generated demo readings never reach decisions about real places.
    return [device for device in devices if not device.synthetic or village_synthetic]


def groundwater_status_fact(db, *, claim_id, village_id, village_synthetic=False, now=None):
    """Return (status, source) from recent depth-to-water readings, or None when evidence is insufficient."""
    now = now or datetime.now(timezone.utc)
    devices = _devices_for_place(db, claim_id=claim_id, village_id=village_id,
                                 village_synthetic=village_synthetic, kind="groundwater_level")
    if not devices:
        return None
    rows = db.scalars(select(SensorReading).where(
        SensorReading.device_id.in_([device.id for device in devices]),
        SensorReading.metric == "depth_to_water_m",
        SensorReading.measured_at >= now - FACT_WINDOW,
    ).order_by(SensorReading.measured_at)).all()
    rows = [row for row in rows if _aware(row.measured_at) >= now - FACT_WINDOW]
    if len(rows) < MIN_GROUNDWATER_READINGS:
        return None
    values = sorted(row.value for row in rows)
    middle = len(values) // 2
    median = values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2
    status = next(label for limit, label in GROUNDWATER_DEPTH_BANDS if median <= limit)
    return status, {
        "source_entity_type": "sensor_device_set",
        "source_entity_id": ",".join(sorted(str(device.id) for device in devices)),
        "source_version": GROUNDWATER_SOURCE_VERSION,
        "observed_at": _aware(rows[-1].measured_at).isoformat(),
        "verification_state": "sensor_observation",
        "median_depth_to_water_m": round(median, 2),
        "reading_count": len(rows),
        "synthetic": any(device.synthetic for device in devices),
    }


def water_quality_flags(db, *, claim_id, village_id, village_synthetic=False, now=None) -> list[dict]:
    """Latest out-of-reference water-quality readings near a case (screening prompts only)."""
    now = now or datetime.now(timezone.utc)
    flags = []
    for device in _devices_for_place(db, claim_id=claim_id, village_id=village_id,
                                     village_synthetic=village_synthetic, kind="water_quality"):
        for item in latest_by_metric(db, device):
            if item["quality_flag"] in {"above_reference", "below_reference"} and \
                    datetime.fromisoformat(item["measured_at"]) >= now - FACT_WINDOW:
                flags.append({"device_code": device.device_code, "synthetic": device.synthetic, **item})
    return flags


__all__ = [
    "groundwater_status_fact", "water_quality_flags",
    "CONTRACT_VERSION", "DISCLAIMER", "KIND_METRICS", "METRICS", "REFERENCE_LIMITS", "REFERENCE_SOURCE",
    "SensorAuthenticationError", "SensorValidationError", "authenticate_device", "device_json",
    "ingest_readings", "list_devices", "quality_flag", "register_device", "rotate_token", "set_active",
]

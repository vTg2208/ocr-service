"""IoT field sensors: staff registration and review, token-authenticated device ingestion."""

from datetime import datetime
from typing import Literal
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import AuthenticatedUser, require_reviewer
from app.db.sensor_models import SensorDevice, SensorReading
from app.db.session import get_db
from app.db.fra_completion_models import FRAVillageProfile
from app.db.fra_models import FRAClaim
from app.services import iot_sensors as service
from app.services.jurisdiction import claim_in_scope, village_in_scope

router = APIRouter(tags=["IoT field sensors"])
SensorKind = Literal["soil_moisture", "soil_health", "water_quality", "groundwater_level", "rainfall", "weather"]


class DeviceRegistration(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    device_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    display_name: str = Field(default="", max_length=200)
    sensor_kind: SensorKind
    village_id: uuid.UUID | None = None
    claim_id: uuid.UUID | None = None
    longitude: float | None = Field(default=None, ge=-180, le=180)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    notes: str = Field(default="", max_length=1000)


class DeviceState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    metric: str = Field(min_length=1, max_length=64)
    value: float
    unit: str | None = Field(default=None, max_length=32)
    measured_at: datetime
    idempotency_key: str | None = Field(default=None, max_length=128)


class ReadingBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    device_code: str = Field(min_length=1, max_length=64)
    readings: list[Reading] = Field(min_length=1, max_length=service.MAX_BATCH)


def private(data, status_code=200):
    return JSONResponse(data, status_code=status_code, headers={"Cache-Control": "no-store"})


def place_in_scope(db, user, *, village_id=None, claim_id=None) -> bool:
    if not user.restricted:
        return True
    village = db.get(FRAVillageProfile, village_id) if village_id else None
    claim = db.get(FRAClaim, claim_id) if claim_id else None
    checks = [village_in_scope(village, user)] if village else []
    checks += [claim_in_scope(claim, user)] if claim else []
    return bool(checks) and all(checks)


def find_device(db, device_id, user) -> SensorDevice:
    device = db.get(SensorDevice, device_id)
    if device is None or not place_in_scope(db, user, village_id=device.village_id, claim_id=device.claim_id):
        raise HTTPException(404, "Sensor device not found.")
    return device


@router.get("/api/iot/metadata")
def metadata(user: AuthenticatedUser = Depends(require_reviewer)):
    return private({
        "contract_version": service.CONTRACT_VERSION,
        "kinds": {kind: sorted(metrics) for kind, metrics in service.KIND_METRICS.items()},
        "metrics": {name: {"unit": unit, "min": low, "max": high} for name, (unit, low, high) in service.METRICS.items()},
        "reference_limits": service.REFERENCE_LIMITS, "reference_source": service.REFERENCE_SOURCE,
        "disclaimer": service.DISCLAIMER,
    })


@router.get("/api/iot/devices")
def list_devices(district: str | None = None, village: str | None = None, kind: SensorKind | None = None,
                 user: AuthenticatedUser = Depends(require_reviewer), db: Session = Depends(get_db)):
    items = [item for item in service.list_devices(db, district=district, village=village, kind=kind)
             if place_in_scope(db, user, village_id=item["village_id"] and uuid.UUID(item["village_id"]),
                               claim_id=item["claim_id"] and uuid.UUID(item["claim_id"]))]
    return private({
        "items": items, "count": len(items),
        "flagged_devices": sum(bool(item["flags"]) for item in items),
        "synthetic_devices": sum(item["synthetic"] for item in items),
        "reference_source": service.REFERENCE_SOURCE, "disclaimer": service.DISCLAIMER,
    })


@router.post("/api/iot/devices", status_code=201)
def register_device(payload: DeviceRegistration, user: AuthenticatedUser = Depends(require_reviewer),
                    db: Session = Depends(get_db)):
    if not place_in_scope(db, user, village_id=payload.village_id, claim_id=payload.claim_id):
        raise HTTPException(403, "That village or case is outside your assigned jurisdiction.")
    try:
        device, token = service.register_device(db, actor_id=user.id, **payload.model_dump())
    except service.SensorValidationError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return private({
        "device": service.device_json(db, device),
        "device_token": token,
        "token_notice": "Shown once. Store it on the device; only a hash is kept on the server.",
    }, 201)


@router.post("/api/iot/devices/{device_id}/token")
def rotate_token(device_id: uuid.UUID, user: AuthenticatedUser = Depends(require_reviewer),
                 db: Session = Depends(get_db)):
    device = find_device(db, device_id, user)
    token = service.rotate_token(db, device, actor_id=user.id)
    db.commit()
    return private({"device_token": token, "token_notice": "Shown once. The previous token no longer works."})


@router.patch("/api/iot/devices/{device_id}")
def set_state(device_id: uuid.UUID, payload: DeviceState, user: AuthenticatedUser = Depends(require_reviewer),
              db: Session = Depends(get_db)):
    device = find_device(db, device_id, user)
    service.set_active(db, device, actor_id=user.id, active=payload.active)
    db.commit()
    return private({"device": service.device_json(db, device)})


@router.get("/api/iot/devices/{device_id}/readings")
def device_readings(device_id: uuid.UUID, metric: str | None = None, limit: int = 200,
                    user: AuthenticatedUser = Depends(require_reviewer), db: Session = Depends(get_db)):
    device = find_device(db, device_id, user)
    query = select(SensorReading).where(SensorReading.device_id == device.id)
    if metric:
        query = query.where(SensorReading.metric == metric)
    rows = db.scalars(query.order_by(SensorReading.measured_at.desc()).limit(max(1, min(limit, 1000)))).all()
    return private({"device": service.device_json(db, device, include_latest=False),
                    "items": [service.reading_json(row) for row in rows], "disclaimer": service.DISCLAIMER})


@router.post("/api/iot/readings")
def ingest(payload: ReadingBatch, x_device_token: str | None = Header(None), db: Session = Depends(get_db)):
    try:
        device = service.authenticate_device(db, payload.device_code, x_device_token or "")
    except service.SensorAuthenticationError as exc:
        raise HTTPException(401, str(exc)) from exc
    try:
        result = service.ingest_readings(db, device, [item.model_dump() for item in payload.readings])
    except service.SensorValidationError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return private({"device_code": device.device_code, **result})

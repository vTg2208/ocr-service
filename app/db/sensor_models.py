"""IoT field sensors (soil, water quality, groundwater, weather) linked to FRA places."""
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, JSON, String, UniqueConstraint, Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.db.models import utcnow

SENSOR_KINDS = ("soil_moisture", "soil_health", "water_quality", "groundwater_level", "rainfall", "weather")


class SensorDevice(Base):
    __tablename__ = "sensor_devices"
    __table_args__ = (
        CheckConstraint(
            "sensor_kind IN ('soil_moisture','soil_health','water_quality','groundwater_level','rainfall','weather')",
            name="ck_sensor_devices_kind",
        ),
        UniqueConstraint("device_code", name="uq_sensor_devices_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True, default=uuid.uuid4)
    device_code: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    sensor_kind: Mapped[str] = mapped_column(String(40), nullable=False)
    village_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(), ForeignKey("fra_village_profiles.id"))
    claim_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(), ForeignKey("fra_claims.id"))
    longitude: Mapped[float | None] = mapped_column(Float)
    latitude: Mapped[float | None] = mapped_column(Float)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    provenance_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    readings: Mapped[list["SensorReading"]] = relationship(back_populates="device")


class SensorReading(Base):
    __tablename__ = "sensor_readings"
    __table_args__ = (
        UniqueConstraint("device_id", "idempotency_key", name="uq_sensor_readings_idempotency"),
        Index("ix_sensor_readings_device_measured", "device_id", "measured_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True, default=uuid.uuid4)
    device_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("sensor_devices.id"), nullable=False)
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    quality_flag: Mapped[str] = mapped_column(String(32), nullable=False, default="within_reference")
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)

    device: Mapped[SensorDevice] = relationship(back_populates="readings")

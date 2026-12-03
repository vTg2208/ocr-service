"""Jurisdiction assignments that limit what a reviewer can see and act on.

A reviewer with no assignment keeps state-wide access (the previous behaviour).
A reviewer with one or more assignments is limited to FRA cases located in those
districts (optionally a single block/taluk within a district). Administrators are
always state-wide. ``department`` records the officer's line department (for
example tribal welfare, forest, revenue, planning, or an NGO partner); it is
shown with the scope and audited, but access is decided by location.
"""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models import utcnow

DEPARTMENTS = ("tribal_welfare", "forest", "revenue", "rural_development", "planning", "mota", "ngo_partner", "other")


class UserJurisdiction(Base):
    __tablename__ = "user_jurisdictions"
    __table_args__ = (UniqueConstraint("user_id", "district", "block", name="uq_user_jurisdictions_area"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("users.id"), nullable=False, index=True)
    district: Mapped[str] = mapped_column(String(255), nullable=False)
    block: Mapped[str | None] = mapped_column(String(255))
    department: Mapped[str | None] = mapped_column(String(64))
    granted_by: Mapped[uuid.UUID] = mapped_column(Uuid(), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

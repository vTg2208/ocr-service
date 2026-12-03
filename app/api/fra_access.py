"""Shared case visibility checks for authenticated FRA routes."""

import uuid

from fastapi import Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import AuthenticatedUser, get_current_user
from app.db.fra_models import FRAClaim
from app.db.models import Document
from app.services.fra_cases import can_view_case
from app.services.jurisdiction import JurisdictionError, claim_in_scope, resolve_location


def claim_for_user(db: Session, claim_id: uuid.UUID, user: AuthenticatedUser) -> FRAClaim:
    claim = db.get(FRAClaim, claim_id)
    if claim is None or not can_view_case(
        claim, user_id=user.id, privileged=user.role in {"reviewer", "admin"}
    ) or not claim_in_scope(claim, user):
        raise HTTPException(status_code=404, detail="FRA claim not found.")
    return claim


def visible_claim_ids(user: AuthenticatedUser, db: Session | None = None):
    """SQL scope for case-bound lists; state-wide staff need no restriction (None)."""
    if user.role in {"reviewer", "admin"}:
        if not user.restricted:
            return None
        if db is None:
            raise RuntimeError("A database session is required to scope a restricted reviewer.")
        allowed = [claim.id for claim in db.scalars(select(FRAClaim)) if claim_in_scope(claim, user)]
        return select(FRAClaim.id).where(FRAClaim.id.in_(allowed))
    return select(FRAClaim.id).where(FRAClaim.submitted_by == user.id)


def scoped_location(user: AuthenticatedUser, district=None, block=None, village=None):
    try:
        return resolve_location(user, district, block, village)
    except JurisdictionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def location_scope(
    district: str | None = Query(None, max_length=255), block: str | None = Query(None, max_length=255),
    village: str | None = Query(None, max_length=255), user: AuthenticatedUser = Depends(get_current_user),
) -> dict:
    """Dependency form of the district/block/village filter, pinned to the user's jurisdiction."""
    district, block, village = scoped_location(user, district, block, village)
    return {"district": district, "block": block, "village": village}


def document_for_user(db: Session, document_id: uuid.UUID, user: AuthenticatedUser) -> Document:
    document = db.get(Document, document_id)
    if document is None or (
        user.role not in {"reviewer", "admin"} and document.uploaded_by != user.id
    ):
        raise HTTPException(status_code=404, detail="Document not found.")
    return document

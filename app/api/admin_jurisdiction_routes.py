"""Administrator management of reviewer jurisdictions (district / block scope)."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import AuthenticatedUser, require_admin
from app.db.jurisdiction_models import DEPARTMENTS, UserJurisdiction
from app.db.models import User
from app.db.session import get_db
from app.services.jurisdiction import set_jurisdictions

router = APIRouter(prefix="/api/admin", tags=["Administration"])


class Area(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    district: str = Field(min_length=1, max_length=255)
    block: str | None = Field(default=None, max_length=255)


class JurisdictionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    areas: list[Area] = Field(default_factory=list, max_length=50)
    department: str | None = Field(default=None, max_length=64)


def _user(db, external_id) -> User:
    user = db.scalar(select(User).where(User.external_id == external_id.strip().lower()))
    if user is None:
        raise HTTPException(404, "User not found.")
    return user


def _view(db, user: User) -> dict:
    rows = db.scalars(select(UserJurisdiction).where(UserJurisdiction.user_id == user.id)
                      .order_by(UserJurisdiction.district, UserJurisdiction.block)).all()
    return {"external_id": user.external_id, "display_name": user.display_name, "role": user.role,
            "areas": [{"district": row.district, "block": row.block} for row in rows],
            "department": next((row.department for row in rows if row.department), None),
            "scope": "State-wide" if not rows or user.role != "reviewer" else "Restricted"}


@router.get("/jurisdictions")
def list_staff(_admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    staff = db.scalars(select(User).where(User.role.in_(("reviewer", "admin"))).order_by(User.external_id)).all()
    return {"items": [_view(db, user) for user in staff], "departments": list(DEPARTMENTS)}


@router.get("/users/{external_id}/jurisdictions")
def get_user_jurisdictions(external_id: str, _admin: AuthenticatedUser = Depends(require_admin),
                           db: Session = Depends(get_db)):
    return _view(db, _user(db, external_id))


@router.put("/users/{external_id}/jurisdictions")
def put_user_jurisdictions(external_id: str, payload: JurisdictionUpdate,
                           admin: AuthenticatedUser = Depends(require_admin), db: Session = Depends(get_db)):
    user = _user(db, external_id)
    try:
        set_jurisdictions(db, user=user, areas=[area.model_dump() for area in payload.areas],
                          department=payload.department, actor_id=admin.id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return _view(db, user)

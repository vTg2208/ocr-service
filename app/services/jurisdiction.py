"""Jurisdiction scope for reviewers (district / block), resolved from case locations.

Rules
- Administrators and reviewers without assignments are state-wide.
- A restricted reviewer sees and acts on a case only when the case's resolved
  location (village, Gram Sabha, parcel or reviewed location) falls in one of
  their assigned areas. Cases with no resolvable district are outside every
  restricted scope (fail closed).
- Location-filtered views (dashboards, Atlas, monitoring) are pinned to the
  assigned area: one assignment is applied automatically; with several, the
  request must name one of them.
"""

from app.services.fra_locations import claim_location, normalized


class JurisdictionError(PermissionError):
    def __init__(self, message: str, status_code: int = 403):
        super().__init__(message)
        self.status_code = status_code


def area_matches(location: dict, jurisdictions) -> bool:
    district = normalized(location.get("district"))
    if not district:
        return False
    block = normalized(location.get("block"))
    return any(
        district == normalized(area_district) and (not area_block or block == normalized(area_block))
        for area_district, area_block in jurisdictions
    )


def location_in_scope(user, location: dict) -> bool:
    return not getattr(user, "restricted", False) or area_matches(location, user.jurisdictions)


def claim_in_scope(claim, user) -> bool:
    return not getattr(user, "restricted", False) or area_matches(claim_location(claim), user.jurisdictions)


def village_in_scope(village, user) -> bool:
    return location_in_scope(user, {"district": village.district_name, "block": village.block_name})


def describe(user) -> str:
    if not getattr(user, "restricted", False):
        return "State-wide"
    return "; ".join(f"{district}{f' / {block}' if block else ''}" for district, block in user.jurisdictions)


def resolve_location(user, district=None, block=None, village=None):
    """Return the (district, block, village) filter a request may use, or raise JurisdictionError."""
    if not getattr(user, "restricted", False):
        return district, block, village
    areas = list(user.jurisdictions)
    if not normalized(district):
        if len(areas) != 1:
            raise JurisdictionError(
                "Choose one of your assigned districts: " + describe(user) + ".", status_code=400)
        district = areas[0][0]
    in_district = [area for area in areas if normalized(area[0]) == normalized(district)]
    if not in_district:
        raise JurisdictionError("That district is outside your assigned jurisdiction (" + describe(user) + ").")
    if any(not area_block for _, area_block in in_district):
        return district, block, village  # the whole district is assigned
    blocks = [area_block for _, area_block in in_district]
    if not normalized(block):
        if len(blocks) != 1:
            raise JurisdictionError("Choose one of your assigned blocks: " + ", ".join(blocks) + ".", status_code=400)
        block = blocks[0]
    if normalized(block) not in {normalized(item) for item in blocks}:
        raise JurisdictionError("That block is outside your assigned jurisdiction (" + describe(user) + ").")
    return district, block, village


def known_areas(db) -> dict:
    """District -> set of block names from the FRA village reference."""
    from sqlalchemy import select
    from app.db.fra_completion_models import FRAVillageProfile
    areas: dict[str, set] = {}
    for district, block in db.execute(select(FRAVillageProfile.district_name, FRAVillageProfile.block_name)):
        areas.setdefault(normalized(district), set()).add(normalized(block))
    return areas


def set_jurisdictions(db, *, user, areas, department=None, actor_id):
    """Replace a reviewer's assignments (empty list = state-wide). Validates against the village reference."""
    from sqlalchemy import delete, select
    from app.db.jurisdiction_models import DEPARTMENTS, UserJurisdiction
    from app.services.audit import record_audit
    if user.role != "reviewer" and areas:
        raise ValueError("Only reviewer accounts can be limited to a jurisdiction; administrators are state-wide.")
    if department is not None and not areas:
        raise ValueError("A department is recorded with assigned areas; state-wide reviewers have none.")
    if department is not None and department not in DEPARTMENTS:
        raise ValueError("Department must be one of: " + ", ".join(DEPARTMENTS) + ".")
    reference = known_areas(db)
    cleaned = []
    for area in areas:
        district = " ".join(str(area.get("district") or "").split())
        block = " ".join(str(area.get("block") or "").split()) or None
        if normalized(district) not in reference:
            raise ValueError(f"Unknown district: {district or '(blank)'}.")
        if block and normalized(block) not in reference[normalized(district)]:
            raise ValueError(f"Unknown block {block} in {district}.")
        key = (normalized(district), normalized(block))
        if key not in {(normalized(d), normalized(b)) for d, b in cleaned}:
            cleaned.append((district, block))
    before = [(row.district, row.block) for row in db.scalars(select(UserJurisdiction).where(UserJurisdiction.user_id == user.id))]
    db.execute(delete(UserJurisdiction).where(UserJurisdiction.user_id == user.id))
    for district, block in cleaned:
        db.add(UserJurisdiction(user_id=user.id, district=district, block=block, department=department, granted_by=actor_id))
    db.flush()
    record_audit(db, actor_id=actor_id, action="user_jurisdictions_set", entity_type="user", entity_id=user.id,
                 before={"areas": before}, after={"areas": cleaned, "department": department})
    return cleaned


__all__ = ["JurisdictionError", "area_matches", "claim_in_scope", "describe", "known_areas", "location_in_scope",
           "resolve_location", "set_jurisdictions", "village_in_scope"]

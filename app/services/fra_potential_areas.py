"""Advisory "potential FRA area" candidates for the FRA Atlas.

A potential area is **not** a claim, a recommendation to grant rights, or a legal
finding. It is a reviewable map hint that combines three kinds of existing evidence:

1. Published forest reference layers (``forest_area``, ``forest_compartment``)
   intersecting a canonical FRA village boundary.
2. The current boundaries of live FRA claims in that village, which are
   subtracted. Rejected, withdrawn and superseded claims do not cover land.
3. Reviewed satellite or field asset observations of cultivation or habitation
   (``agricultural_land``, ``homestead``), for example land-cover results a
   reviewer has verified.

Two candidate kinds are produced per village:

* ``unclaimed_forest_land`` - forest land inside the village that no live claim
  covers. It suggests the Gram Sabha could review a **CFR** (community forest
  resource) claim.
* ``occupation_evidence_on_unclaimed_forest_land`` - the part of that land where
  verified observations show cultivation or habitation. It suggests the Gram
  Sabha could review a possible **IFR** (individual forest rights) claim.

Only verified observations count. Unreviewed model output never creates a candidate.
"""

from dataclasses import dataclass
import hashlib

from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.ops import unary_union

from app.services.fra_spatial_policy import _area_sqm

METHOD_VERSION = "fra-potential-areas-v1"
LAYER = "potential_fra_area"
FOREST_REFERENCE_KINDS = frozenset({"forest_area", "forest_compartment"})
NON_COVERING_CLAIM_STATUSES = frozenset({"rejected", "withdrawn", "superseded"})
OCCUPATION_ASSET_CLASSES = frozenset({"agricultural_land", "homestead"})
MIN_FOREST_CANDIDATE_SQM = 1_000.0
MIN_OCCUPATION_CANDIDATE_SQM = 100.0
DISCLAIMER = (
    "Advisory map hint for Gram Sabha and FRA committee review only. It is not a "
    "claim, an eligibility finding, or evidence of any person's rights."
)


@dataclass(frozen=True)
class PotentialArea:
    village: object
    basis: str
    suggested_right_type: str
    geometry: dict
    area_sqm: float
    forest_area_sqm: float
    excluded_claim_area_sqm: float
    evidence_asset_ids: tuple
    evidence_area_sqm: float
    forest_sources: tuple
    synthetic: bool


def _polygonal(geometry):
    """Return only the polygon parts of a shapely geometry as a MultiPolygon (or None)."""
    if geometry is None or geometry.is_empty:
        return None
    if isinstance(geometry, Polygon):
        return MultiPolygon([geometry])
    if isinstance(geometry, MultiPolygon):
        return geometry
    parts = [
        polygon
        for part in getattr(geometry, "geoms", [])
        for polygon in ((part,) if isinstance(part, Polygon) else getattr(part, "geoms", ()))
        if isinstance(polygon, Polygon) and not polygon.is_empty
    ]
    return MultiPolygon(parts) if parts else None


def _valid(geometry):
    return geometry if geometry.is_valid else geometry.buffer(0)


def _area(geometry) -> float:
    polygons = _polygonal(geometry)
    return _area_sqm(mapping(polygons)) if polygons is not None else 0.0


def _current_geometry(claim):
    if not claim.geometry_versions:
        return None
    return max(claim.geometry_versions, key=lambda item: item.version).geometry


def potential_areas_for_village(village, forest_references, claims, assets) -> list[PotentialArea]:
    """Compute advisory candidates for one village from already-loaded records."""
    boundary = _valid(shape(village.boundary))
    forest_parts, sources, synthetic = [], set(), bool(village.synthetic)
    for reference in forest_references:
        geometry = _valid(shape(reference.geometry))
        if not geometry.intersects(boundary):
            continue
        forest_parts.append(geometry)
        sources.add((reference.dataset_kind, reference.source_authority, reference.source_version))
        synthetic = synthetic or bool(reference.synthetic)
    if not forest_parts:
        return []
    forest = _polygonal(unary_union(forest_parts).intersection(boundary))
    if forest is None:
        return []
    covering = []
    for claim in claims:
        if claim.status in NON_COVERING_CLAIM_STATUSES:
            continue
        geometry = _current_geometry(claim)
        if geometry is None:
            continue
        claim_shape = _valid(shape(geometry))
        if claim_shape.intersects(forest):
            covering.append(claim_shape)
            synthetic = synthetic or bool((claim.provenance_json or {}).get("synthetic"))
    claimed = unary_union(covering) if covering else None
    open_forest = _polygonal(forest.difference(claimed) if claimed is not None else forest)
    forest_area = _area(forest)
    excluded = forest_area - (_area(open_forest) if open_forest is not None else 0.0)
    if open_forest is None:
        return []

    evidence_shapes, evidence_ids, evidence_synthetic = [], [], False
    for asset in assets:
        if asset.asset_class not in OCCUPATION_ASSET_CLASSES or asset.verification_state != "verified":
            continue
        raw = asset.polygon_geometry or asset.point_geometry_json
        if raw is None:
            continue
        observed = _valid(shape(raw))
        if not observed.intersects(open_forest):
            continue
        evidence_ids.append(asset.id)
        evidence_synthetic = evidence_synthetic or bool(asset.synthetic)
        if observed.geom_type in {"Polygon", "MultiPolygon"}:
            evidence_shapes.append(observed)

    results = []
    open_area = _area(open_forest)
    sorted_sources = tuple(sorted(sources))
    if open_area >= MIN_FOREST_CANDIDATE_SQM:
        results.append(PotentialArea(
            village=village, basis="unclaimed_forest_land", suggested_right_type="CFR",
            geometry=mapping(open_forest), area_sqm=round(open_area, 2),
            forest_area_sqm=round(forest_area, 2), excluded_claim_area_sqm=round(max(excluded, 0.0), 2),
            evidence_asset_ids=tuple(evidence_ids), evidence_area_sqm=0.0,
            forest_sources=sorted_sources, synthetic=synthetic or evidence_synthetic,
        ))
    occupied = _polygonal(unary_union(evidence_shapes).intersection(open_forest)) if evidence_shapes else None
    occupied_area = _area(occupied)
    if occupied is not None and occupied_area >= MIN_OCCUPATION_CANDIDATE_SQM:
        results.append(PotentialArea(
            village=village, basis="occupation_evidence_on_unclaimed_forest_land",
            suggested_right_type="IFR", geometry=mapping(occupied), area_sqm=round(occupied_area, 2),
            forest_area_sqm=round(forest_area, 2), excluded_claim_area_sqm=round(max(excluded, 0.0), 2),
            evidence_asset_ids=tuple(evidence_ids), evidence_area_sqm=round(occupied_area, 2),
            forest_sources=sorted_sources, synthetic=synthetic or evidence_synthetic,
        ))
    return results


def compute_potential_areas(villages, references, claims, assets, claim_village) -> list[PotentialArea]:
    """Candidates for every given village.

    ``claim_village(claim)`` returns the canonical village id a claim belongs to,
    or None. Unlinked claims are still subtracted wherever their boundary falls.
    """
    forest = [item for item in references if item.dataset_kind in FOREST_REFERENCE_KINDS and item.published]
    results = []
    for village in villages:
        boundary = _valid(shape(village.boundary))
        local_claims = [
            claim for claim in claims
            if claim_village(claim) == village.id
            or (_current_geometry(claim) is not None and _valid(shape(_current_geometry(claim))).intersects(boundary))
        ]
        local_assets = [
            asset for asset in assets
            if asset.village_id == village.id
            or (asset.village_id is None and (asset.polygon_geometry or asset.point_geometry_json) is not None
                and _valid(shape(asset.polygon_geometry or asset.point_geometry_json)).intersects(boundary))
        ]
        results.extend(potential_areas_for_village(village, forest, local_claims, local_assets))
    return results


def potential_feature(candidate: PotentialArea, *, privileged: bool) -> dict:
    village = candidate.village
    label = "Potential CFR area" if candidate.suggested_right_type == "CFR" else "Potential IFR area"
    properties = {
        "kind": "potential",
        "layer": LAYER,
        "name": f"{label} · {village.village_name}",
        "basis": candidate.basis,
        "suggested_right_type": candidate.suggested_right_type,
        "right_type": candidate.suggested_right_type,
        "status": "advisory_candidate",
        "district": village.district_name,
        "block": village.block_name,
        "village": village.village_name,
        "area_sqm": candidate.area_sqm,
        "forest_area_sqm": candidate.forest_area_sqm,
        "excluded_claim_area_sqm": candidate.excluded_claim_area_sqm,
        "evidence_asset_count": len(candidate.evidence_asset_ids),
        "evidence_area_sqm": candidate.evidence_area_sqm,
        "forest_sources": [
            {"dataset_kind": kind, "source_authority": authority, "source_version": version}
            for kind, authority, version in candidate.forest_sources
        ],
        "method_version": METHOD_VERSION,
        "legal_role": "advisory_candidate_not_a_claim",
        "disclaimer": DISCLAIMER,
        "synthetic": candidate.synthetic,
    }
    if privileged:
        properties["village_id"] = str(village.id)
        properties["evidence_asset_ids"] = [str(item) for item in candidate.evidence_asset_ids]
    digest = hashlib.sha256(f"{village.id}:{candidate.basis}".encode("ascii")).hexdigest()[:20]
    return {"type": "Feature", "id": f"potential-{digest}", "geometry": candidate.geometry, "properties": properties}

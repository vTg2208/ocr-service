"""AI-assisted, explainable DSS insights layered on top of the governed rule engine.

Two transparent techniques, both computed from the persisted
``fra-dss-facts-v1`` snapshots and rule recommendations:

1. **Development need index (0-100).** A documented, weighted score of
   development gaps (water, groundwater and water stress, roads, services,
   tenure security, mapped deficiencies). Every point is traced to a fact, and
   unknown facts are reported rather than guessed. Its *confidence* is the share
   of the total weight backed by known facts.

2. **Similar-case suggestions (k-nearest neighbours).** Each case's facts become
   a feature vector compared with a Gower-style distance that skips unknown
   values. When most of the most similar cases were *recommended* a scheme by
   the governed rules, and this case's own rule evaluation for that scheme is
   missing or ``insufficient_data``, the scheme is suggested for review together
   with the supporting cases' similarity.

These insights rank and prompt human review. They never change a rule outcome,
never turn ``not_recommended`` into a suggestion, and never establish
eligibility or sanction a benefit.
"""

from dataclasses import dataclass

from sqlalchemy import select

from app.db.fra_models import DSSRecommendation, FRAClaim
from app.db.fra_operational_models import DSSFactSnapshot
from app.services.dss_facts import CURRENT_FACT_VERSION, fact_values
from app.services.fra_locations import claim_location, location_matches

METHOD_VERSION = "fra-dss-insights-v1"
K_NEIGHBOURS = 5
# At 0.6 a well-served case still matched water-stressed cases through shared
# administrative traits (right type, title status), so require a 3/4 match.
MIN_SIMILARITY = 0.75
MIN_SHARED_FEATURES = 4
MIN_SUPPORTING_NEIGHBOURS = 2
MIN_SUPPORT = 0.5
MIN_KNOWN_WEIGHT = 40
DISCLAIMER = (
    "AI-assisted prioritisation and similar-case suggestions support planning "
    "review only. They do not determine eligibility, replace the governed scheme "
    "rules, or approve or sanction any benefit."
)

# Ordinal scale for groundwater and water-stress categories (0 = no stress, 1 = most severe).
STRESS_SCALE = {
    "low": 0.0, "safe": 0.0, "none": 0.0, "normal": 0.0,
    "moderate": 0.5, "medium": 0.5, "semi_critical": 0.5,
    "high": 0.75, "critical": 1.0, "over_exploited": 1.0, "severe": 1.0,
}

# (fact, label, weight). Each factor yields a need fraction in [0, 1] or None (unknown).
NEED_FACTORS = (
    ("water_source_present", "No verified water source", 25),
    ("groundwater_status", "Groundwater stress", 15),
    ("water_stress_status", "Water stress", 10),
    ("road_access", "No verified road access", 15),
    ("has_active_title", "Forest-rights title not yet secured", 15),
    ("infrastructure_services", "No recorded public services", 10),
    ("asset_deficiency_indicators", "Mapped asset deficiencies", 10),
)
TOTAL_WEIGHT = sum(weight for _, _, weight in NEED_FACTORS)

# Facts used for similarity. Kinds: bool, unit (already 0..1), ordinal, category.
SIMILARITY_FEATURES = (
    ("claim_right_type", "category"),
    ("has_active_title", "bool"),
    ("water_source_present", "bool"),
    ("homestead_observation", "bool"),
    ("agricultural_observation", "bool"),
    ("agricultural_land_fraction", "unit"),
    ("forest_cover_present", "bool"),
    ("groundwater_status", "ordinal"),
    ("water_stress_status", "ordinal"),
    ("road_access", "bool"),
    ("infrastructure_services", "count"),
    ("mapped_asset_coverage_percent", "percent"),
)


def _stress(value):
    if not isinstance(value, str):
        return None
    return STRESS_SCALE.get(value.strip().casefold().replace(" ", "_").replace("-", "_"))


def _factor_need(fact: str, value):
    if value is None:
        return None
    if fact in {"water_source_present", "road_access", "has_active_title"}:
        return None if not isinstance(value, bool) else (0.0 if value else 1.0)
    if fact in {"groundwater_status", "water_stress_status"}:
        return _stress(value)
    if fact == "infrastructure_services":
        return 1.0 if isinstance(value, list) and not value else 0.0 if isinstance(value, list) else None
    if fact == "asset_deficiency_indicators":
        return min(len(value), 4) / 4 if isinstance(value, list) else None
    return None


def need_index(facts: dict) -> dict:
    """Explainable development-need score for one fact snapshot."""
    contributions, missing, known_weight, points = [], [], 0, 0.0
    for fact, label, weight in NEED_FACTORS:
        need = _factor_need(fact, facts.get(fact))
        if need is None:
            missing.append(fact)
            continue
        known_weight += weight
        earned = round(weight * need, 2)
        points += earned
        if earned:
            contributions.append({"factor": fact, "label": label, "points": earned, "max_points": weight})
    contributions.sort(key=lambda item: -item["points"])
    confidence = round(known_weight / TOTAL_WEIGHT, 2)
    if known_weight < MIN_KNOWN_WEIGHT:
        return {"score": None, "band": "insufficient_data", "confidence": confidence,
                "contributions": contributions, "missing_factors": missing}
    score = round(100 * points / known_weight, 1)
    band = "high" if score >= 70 else "medium" if score >= 40 else "low"
    return {"score": score, "band": band, "confidence": confidence,
            "contributions": contributions, "missing_factors": missing}


def _feature_value(kind: str, value):
    if value is None:
        return None
    if kind == "bool":
        return float(value) if isinstance(value, bool) else None
    if kind == "unit":
        return min(max(float(value), 0.0), 1.0) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if kind == "percent":
        return min(max(float(value) / 100, 0.0), 1.0) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    if kind == "ordinal":
        return _stress(value)
    if kind == "count":
        return min(len(value), 5) / 5 if isinstance(value, list) else None
    if kind == "category":
        return str(value) if value else None
    return None


def feature_vector(facts: dict) -> dict:
    return {name: _feature_value(kind, facts.get(name)) for name, kind in SIMILARITY_FEATURES}


def similarity(left: dict, right: dict) -> tuple[float | None, int]:
    """Gower-style similarity over features known in both vectors."""
    distances = []
    for name, kind in SIMILARITY_FEATURES:
        a, b = left.get(name), right.get(name)
        if a is None or b is None:
            continue
        distances.append(0.0 if a == b else 1.0 if kind == "category" else abs(a - b))
    if len(distances) < MIN_SHARED_FEATURES:
        return None, len(distances)
    return round(1 - sum(distances) / len(distances), 4), len(distances)


@dataclass
class _Case:
    claim: FRAClaim
    snapshot: DSSFactSnapshot
    facts: dict
    vector: dict


def _latest_snapshots(session) -> dict:
    latest = {}
    for snapshot in session.scalars(
        select(DSSFactSnapshot)
        .where(DSSFactSnapshot.derivation_version == CURRENT_FACT_VERSION)
        .order_by(DSSFactSnapshot.created_at.desc(), DSSFactSnapshot.id.desc())
    ):
        latest.setdefault(snapshot.claim_id, snapshot)
    return latest


def _latest_outcomes(session) -> dict:
    """{claim_id: {scheme_code: (outcome, scheme_name)}} from the newest recommendation per scheme."""
    outcomes: dict = {}
    for item in session.scalars(
        select(DSSRecommendation).order_by(DSSRecommendation.created_at.desc(), DSSRecommendation.id.desc())
    ):
        outcomes.setdefault(item.claim_id, {}).setdefault(
            item.rule_set.scheme_code, (item.outcome, item.rule_set.display_name),
        )
    return outcomes


def _peer_suggestions(target: _Case, population: list[_Case], outcomes: dict) -> tuple[list, list]:
    scored = []
    for other in population:
        if other.claim.id == target.claim.id:
            continue
        value, _shared = similarity(target.vector, other.vector)
        if value is not None and value >= MIN_SIMILARITY:
            scored.append((value, other))
    scored.sort(key=lambda item: (-item[0], item[1].claim.claim_number))
    neighbours = scored[:K_NEIGHBOURS]
    if len(neighbours) < MIN_SUPPORTING_NEIGHBOURS:
        return [], neighbours
    own = outcomes.get(target.claim.id, {})
    schemes: dict = {}
    for value, other in neighbours:
        for code, (outcome, name) in outcomes.get(other.claim.id, {}).items():
            if outcome == "recommended":
                entry = schemes.setdefault(code, {"name": name, "similarities": []})
                entry["similarities"].append(value)
    total_similarity = sum(value for value, _ in neighbours)
    suggestions = []
    for code, entry in schemes.items():
        own_outcome = own.get(code, (None, None))[0]
        if own_outcome in {"recommended", "not_recommended"}:
            continue  # the governed rules have already decided for this case
        support = round(sum(entry["similarities"]) / total_similarity, 2)
        if len(entry["similarities"]) < MIN_SUPPORTING_NEIGHBOURS or support < MIN_SUPPORT:
            continue
        suggestions.append({
            "scheme_code": code,
            "scheme_name": entry["name"],
            "support": support,
            "supporting_cases": len(entry["similarities"]),
            "compared_cases": len(neighbours),
            "mean_similarity": round(sum(entry["similarities"]) / len(entry["similarities"]), 2),
            "own_rule_outcome": own_outcome or "not_evaluated",
            "next_step": "Derive current facts and run the governed rule for this scheme.",
        })
    suggestions.sort(key=lambda item: (-item["support"], item["scheme_code"]))
    return suggestions, neighbours


def dss_insights(
    session, *, visible_claim_ids=None, claim_id=None, district=None, block=None,
    village=None, right_type=None, privileged: bool = False,
) -> dict:
    snapshots = _latest_snapshots(session)
    claims = {claim.id: claim for claim in session.scalars(select(FRAClaim).where(FRAClaim.id.in_(list(snapshots))))}
    population = []
    for claim_key, snapshot in snapshots.items():
        claim = claims.get(claim_key)
        if claim is None:
            continue
        facts = fact_values(snapshot)
        population.append(_Case(claim, snapshot, facts, feature_vector(facts)))
    visible = None
    if visible_claim_ids is not None:
        visible = set(session.scalars(visible_claim_ids))
    normalized_right = right_type.strip().upper() if right_type else None
    targets = [
        case for case in population
        if (visible is None or case.claim.id in visible)
        and (claim_id is None or case.claim.id == claim_id)
        and (not normalized_right or case.claim.right_type == normalized_right)
        and location_matches(claim_location(case.claim), district=district, block=block, village=village)
    ]
    outcomes = _latest_outcomes(session)
    items = []
    for case in targets:
        location = claim_location(case.claim)
        suggestions, neighbours = _peer_suggestions(case, population, outcomes)
        item = {
            "claim_id": str(case.claim.id),
            "claim_number": case.claim.claim_number,
            "right_type": case.claim.right_type,
            "status": case.claim.status,
            "district": location.get("district"),
            "block": location.get("block"),
            "village": location.get("village"),
            "need": need_index(case.facts),
            "suggestions": suggestions,
            "compared_cases": len(neighbours),
            "fact_snapshot_id": str(case.snapshot.id),
            "fact_version": case.snapshot.derivation_version,
            "facts_derived_at": case.snapshot.created_at.isoformat() if case.snapshot.created_at else None,
        }
        if privileged:
            item["similar_cases"] = [
                {"claim_id": str(other.claim.id), "claim_number": other.claim.claim_number, "similarity": value}
                for value, other in neighbours
            ]
        items.append(item)
    items.sort(key=lambda item: (
        item["need"]["score"] is None, -(item["need"]["score"] or 0), item["claim_number"],
    ))
    for rank, item in enumerate(items, start=1):
        item["priority_rank"] = rank if item["need"]["score"] is not None else None
    bands = {band: 0 for band in ("high", "medium", "low", "insufficient_data")}
    for item in items:
        bands[item["need"]["band"]] += 1
    return {
        "items": items,
        "summary": {
            "cases": len(items),
            "by_need_band": bands,
            "with_suggestions": sum(bool(item["suggestions"]) for item in items),
        },
        "method": {
            "version": METHOD_VERSION,
            "fact_version": CURRENT_FACT_VERSION,
            "need_factors": [{"factor": f, "label": label, "weight": w} for f, label, w in NEED_FACTORS],
            "similarity": {
                "algorithm": "k-nearest neighbours, Gower distance over known facts",
                "k": K_NEIGHBOURS, "min_similarity": MIN_SIMILARITY,
                "min_shared_features": MIN_SHARED_FEATURES,
                "min_supporting_cases": MIN_SUPPORTING_NEIGHBOURS, "min_support": MIN_SUPPORT,
            },
        },
        "disclaimer": DISCLAIMER,
    }


__all__ = ["DISCLAIMER", "METHOD_VERSION", "dss_insights", "feature_vector", "need_index", "similarity"]

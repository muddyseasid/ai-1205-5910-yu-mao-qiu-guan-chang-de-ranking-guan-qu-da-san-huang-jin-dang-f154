"""District quota weight rebasing anchored on the player's current query district."""

from __future__ import annotations

from typing import Mapping

# When the player switches districts, the anchor district receives this share of
# the total quota weight; the remaining share is distributed proportionally to the
# original relative weights of the other districts.
DEFAULT_ANCHOR_WEIGHT_SHARE = 0.5


def rebase_district_weights(
    district_weights: Mapping[str, float],
    query_district: str,
    anchor_share: float = DEFAULT_ANCHOR_WEIGHT_SHARE,
) -> dict[str, float]:
    """Rebase quota weights so the query district anchors the allocation.

    The anchor (player's current district) is guaranteed the largest single weight;
    every other district keeps its original relative ordering among the residual
    weight mass. Districts absent from the input are not invented. When the anchor
    district is missing from the weights, it is inserted and the residual is shared
    equally among the existing districts.
    """
    cleaned = {
        str(district).strip().lower(): max(0.0, float(weight))
        for district, weight in district_weights.items()
        if str(district).strip()
    }
    anchor = str(query_district or "").strip().lower()
    if not anchor:
        return dict(cleaned)

    share = min(0.95, max(0.05, float(anchor_share)))
    residual_mass = 1.0 - share

    others = {d: w for d, w in cleaned.items() if d != anchor}
    other_total = sum(others.values())

    rebased: dict[str, float] = {}
    if other_total > 0.0:
        for district, weight in others.items():
            rebased[district] = round(residual_mass * weight / other_total, 6)
    elif others:
        equal_share = round(residual_mass / len(others), 6)
        for district in others:
            rebased[district] = equal_share

    # Preserve deterministic ordering with the anchor first.
    result = {anchor: round(share, 6)}
    for district in sorted(rebased):
        result[district] = rebased[district]
    # Absorb rounding residual into the anchor so weights sum to exactly 1.0.
    residual = round(1.0 - sum(result.values()), 6)
    result[anchor] = round(result[anchor] + residual, 6)
    return result


def resolve_quota_weights(
    base_weights: Mapping[str, float],
    query_district: str,
    anchor_share: float = DEFAULT_ANCHOR_WEIGHT_SHARE,
) -> tuple[dict[str, float], bool]:
    """Return effective weights and whether rebasing was applied."""
    anchor = str(query_district or "").strip().lower()
    if not anchor:
        return {k.strip().lower(): float(v) for k, v in base_weights.items()}, False
    return rebase_district_weights(base_weights, anchor, anchor_share), True

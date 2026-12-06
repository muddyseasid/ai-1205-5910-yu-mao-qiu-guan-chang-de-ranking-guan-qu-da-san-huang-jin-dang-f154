"""Greedy sliding-window diversity scatter algorithm across districts and brands."""

from __future__ import annotations

from ..shuttle_mtl_scorer.contracts import MtlScoreBatch, ScoredCourtCandidate
from .contracts import (
    DiversityRerankBatch,
    DiversityWindowRule,
    ScatteredCourtItem,
)


def scatter_with_window(
    score_batch: MtlScoreBatch,
    rule: DiversityWindowRule,
    cache_refresh_count: int = 0,
) -> DiversityRerankBatch:
    """Reorder scored courts using sliding-window district and brand repeat penalties."""
    candidates = list(score_batch.items)
    if not candidates:
        return DiversityRerankBatch(
            request_id=score_batch.request_id,
            policy_version=rule.policy_version,
            config_hash=rule.config_hash,
            items=(),
            swap_count=0,
            distinct_districts=0,
            distinct_brands=0,
            circuit_breaker_bypass=rule.circuit_breaker_open,
            cache_refresh_count=cache_refresh_count,
        )

    if rule.circuit_breaker_open:
        bypass_items = tuple(
            ScatteredCourtItem(
                court_id=item.court_id,
                venue_id=item.venue_id,
                venue_name=item.venue_name,
                district_code=item.district_code,
                brand_code=item.brand_code,
                surface_type=item.surface_type,
                vacant_court_count=item.vacant_court_count,
                slot_start_hhmm=item.slot_start_hhmm,
                minutes_to_kickoff=item.minutes_to_kickoff,
                base_score=item.debiased_score,
                diversity_penalty=0.0,
                scattered_score=item.debiased_score,
                original_rank=idx + 1,
                scattered_rank=idx + 1,
                district_collision_in_window=0,
                brand_collision_in_window=0,
                is_ood=item.is_ood,
                countdown_refreshed=item.countdown_refreshed,
                is_query_bookable=item.is_query_bookable,
                reach_tier=item.reach_tier,
                distance_over_limit_km=item.distance_over_limit_km,
                commute_minutes=item.commute_minutes,
            )
            for idx, item in enumerate(candidates)
        )
        return DiversityRerankBatch(
            request_id=score_batch.request_id,
            policy_version=rule.policy_version,
            config_hash=rule.config_hash,
            items=bypass_items,
            swap_count=0,
            distinct_districts=len({item.district_code for item in bypass_items}),
            distinct_brands=len({item.brand_code for item in bypass_items}),
            circuit_breaker_bypass=True,
            cache_refresh_count=cache_refresh_count,
        )

    remaining: list[tuple[int, ScoredCourtCandidate]] = [
        (idx + 1, cand) for idx, cand in enumerate(candidates)
    ]
    selected: list[ScatteredCourtItem] = []
    d_lookback = max(0, rule.district_window_size - 1)
    b_lookback = max(0, rule.brand_window_size - 1)
    swap_count = 0

    while remaining:
        recent_districts = [item.district_code for item in selected[-d_lookback:]] if d_lookback > 0 else []
        recent_brands = [item.brand_code for item in selected[-b_lookback:]] if b_lookback > 0 else []

        best_pos = 0
        best_score = float("-inf")
        best_penalty = 0.0
        best_d_hits = 0
        best_b_hits = 0

        for idx, (_, cand) in enumerate(remaining):
            d_hits = recent_districts.count(cand.district_code)
            b_hits = recent_brands.count(cand.brand_code)
            penalty = d_hits * rule.district_repeat_penalty + b_hits * rule.brand_repeat_penalty
            adjusted = cand.debiased_score - penalty
            if adjusted > best_score + 1e-12:
                best_score = adjusted
                best_pos = idx
                best_penalty = penalty
                best_d_hits = d_hits
                best_b_hits = b_hits

        orig_rank, chosen = remaining.pop(best_pos)
        new_rank = len(selected) + 1
        if orig_rank != new_rank:
            swap_count += 1
        selected.append(
            ScatteredCourtItem(
                court_id=chosen.court_id,
                venue_id=chosen.venue_id,
                venue_name=chosen.venue_name,
                district_code=chosen.district_code,
                brand_code=chosen.brand_code,
                surface_type=chosen.surface_type,
                vacant_court_count=chosen.vacant_court_count,
                slot_start_hhmm=chosen.slot_start_hhmm,
                minutes_to_kickoff=chosen.minutes_to_kickoff,
                base_score=chosen.debiased_score,
                diversity_penalty=round(best_penalty, 6),
                scattered_score=round(best_score, 6),
                original_rank=orig_rank,
                scattered_rank=new_rank,
                district_collision_in_window=best_d_hits,
                brand_collision_in_window=best_b_hits,
                is_ood=chosen.is_ood,
                countdown_refreshed=chosen.countdown_refreshed,
                is_query_bookable=chosen.is_query_bookable,
                reach_tier=chosen.reach_tier,
                distance_over_limit_km=chosen.distance_over_limit_km,
                commute_minutes=chosen.commute_minutes,
            )
        )

    return DiversityRerankBatch(
        request_id=score_batch.request_id,
        policy_version=rule.policy_version,
        config_hash=rule.config_hash,
        items=tuple(selected),
        swap_count=swap_count,
        distinct_districts=len({item.district_code for item in selected}),
        distinct_brands=len({item.brand_code for item in selected}),
        circuit_breaker_bypass=False,
        cache_refresh_count=cache_refresh_count,
    )

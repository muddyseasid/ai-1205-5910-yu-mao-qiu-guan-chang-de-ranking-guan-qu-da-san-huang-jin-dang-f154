"""Half-open prime time window [start, end) evaluation and exponential urgency decay."""

from __future__ import annotations

import math
import re

from ..venue_diversity_window.contracts import DiversityRerankBatch
from .contracts import (
    PrimeSlotCourtItem,
    PrimeSlotUrgencyBatch,
    PrimeUrgencyRule,
)

HHMM_PATTERN = re.compile(r"^(\d{1,2}):(\d{2})$")


def parse_hhmm_to_minute(slot_hhmm: str) -> int | None:
    """Parse 'HH:MM' into minute-of-day [0, 1439], returning None when malformed."""
    match = HHMM_PATTERN.match(slot_hhmm.strip())
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2))
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        return None
    return hour * 60 + minute


def is_in_half_open_prime_window(
    minute_of_day: int | None,
    prime_start_minute: int,
    prime_end_minute: int,
) -> bool:
    """Check membership in half-open prime evening window [start, end)."""
    if minute_of_day is None:
        return False
    return prime_start_minute <= minute_of_day < prime_end_minute


def compute_urgency_boost(
    minutes_to_kickoff: int,
    vacant_court_count: int,
    in_prime_window: bool,
    rule: PrimeUrgencyRule,
) -> tuple[float, bool]:
    """Compute bounded kickoff urgency boost and expired-slot flag."""
    if minutes_to_kickoff < 0:
        return 0.0, True
    if rule.circuit_breaker_open or not in_prime_window or vacant_court_count <= 0:
        return 0.0, False
    if minutes_to_kickoff > rule.max_kickoff_horizon_minutes:
        return 0.0, False

    decay = math.exp(-math.log(2.0) * float(minutes_to_kickoff) / max(1.0, rule.urgency_half_life_minutes))
    inventory_bonus = 1.0 + 0.05 * float(min(4, vacant_court_count - 1))
    boost = rule.prime_urgency_boost * decay * inventory_bonus
    return round(boost, 6), False


def apply_prime_slot_urgency(
    diversity_batch: DiversityRerankBatch,
    rule: PrimeUrgencyRule,
    cache_refresh_count: int = 0,
) -> PrimeSlotUrgencyBatch:
    """Apply half-open prime window weighting and kickoff urgency decay to scattered courts."""
    if not diversity_batch.items:
        return PrimeSlotUrgencyBatch(
            request_id=diversity_batch.request_id,
            policy_version=rule.policy_version,
            config_hash=rule.config_hash,
            items=(),
            prime_slot_count=0,
            expired_slot_count=0,
            circuit_breaker_bypass=rule.circuit_breaker_open,
            cache_refresh_count=cache_refresh_count,
        )

    evaluated: list[PrimeSlotCourtItem] = []
    prime_count = 0
    expired_count = 0

    for item in diversity_batch.items:
        minute_val = parse_hhmm_to_minute(item.slot_start_hhmm)
        in_prime = is_in_half_open_prime_window(
            minute_val,
            rule.prime_start_minute,
            rule.prime_end_minute,
        )
        boost, is_expired = compute_urgency_boost(
            minutes_to_kickoff=item.minutes_to_kickoff,
            vacant_court_count=item.vacant_court_count,
            in_prime_window=in_prime,
            rule=rule,
        )
        if in_prime:
            prime_count += 1
        if is_expired:
            expired_count += 1

        # Expired slots receive deterministic suppression so active slots remain prioritized
        expiry_penalty = -0.50 if is_expired else 0.0
        final_score = item.scattered_score + boost + expiry_penalty
        evaluated.append(
            PrimeSlotCourtItem(
                court_id=item.court_id,
                venue_id=item.venue_id,
                venue_name=item.venue_name,
                district_code=item.district_code,
                brand_code=item.brand_code,
                surface_type=item.surface_type,
                vacant_court_count=item.vacant_court_count,
                slot_start_hhmm=item.slot_start_hhmm,
                slot_minute_of_day=-1 if minute_val is None else minute_val,
                minutes_to_kickoff=item.minutes_to_kickoff,
                is_prime_window=in_prime,
                is_expired_slot=is_expired,
                base_scattered_score=item.scattered_score,
                urgency_boost=boost,
                final_rank_score=round(final_score, 6),
                final_rank=0,
                is_ood=item.is_ood,
                countdown_refreshed=item.countdown_refreshed,
                is_query_bookable=item.is_query_bookable,
                reach_tier=item.reach_tier,
                distance_over_limit_km=item.distance_over_limit_km,
                commute_minutes=item.commute_minutes,
            )
        )

    evaluated.sort(key=lambda row: (-row.final_rank_score, row.court_id))
    ranked = tuple(
        PrimeSlotCourtItem(
            court_id=row.court_id,
            venue_id=row.venue_id,
            venue_name=row.venue_name,
            district_code=row.district_code,
            brand_code=row.brand_code,
            surface_type=row.surface_type,
            vacant_court_count=row.vacant_court_count,
            slot_start_hhmm=row.slot_start_hhmm,
            slot_minute_of_day=row.slot_minute_of_day,
            minutes_to_kickoff=row.minutes_to_kickoff,
            is_prime_window=row.is_prime_window,
            is_expired_slot=row.is_expired_slot,
            base_scattered_score=row.base_scattered_score,
            urgency_boost=row.urgency_boost,
            final_rank_score=row.final_rank_score,
            final_rank=idx + 1,
            is_ood=row.is_ood,
            countdown_refreshed=row.countdown_refreshed,
            is_query_bookable=row.is_query_bookable,
            reach_tier=row.reach_tier,
            distance_over_limit_km=row.distance_over_limit_km,
            commute_minutes=row.commute_minutes,
        )
        for idx, row in enumerate(evaluated)
    )

    return PrimeSlotUrgencyBatch(
        request_id=diversity_batch.request_id,
        policy_version=rule.policy_version,
        config_hash=rule.config_hash,
        items=ranked,
        prime_slot_count=prime_count,
        expired_slot_count=expired_count,
        circuit_breaker_bypass=rule.circuit_breaker_open,
        cache_refresh_count=cache_refresh_count,
    )

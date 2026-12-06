"""Query-time countdown refresh and commuting-reachability tiering algorithms."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .contracts import (
    QueryAwareCourt,
    QueryHorizonBatch,
    QueryTimeContext,
    TIER_REACHABLE_OVERFLOW,
    TIER_UNBOOKABLE,
    TIER_UNREACHABLE,
    TIER_WITHIN_COMMUTE,
    parse_hhmm_to_minute,
)

# Slots whose kickoff is more than one day away are treated as malformed rather
# than silently wrapped across midnight.
_MAX_FORWARD_HORIZON_MINUTES = 1440


def _coerce_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return int(round(parsed))


def _coerce_distance(value: Any) -> float:
    if value is None or isinstance(value, bool):
        return 0.0
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(parsed) or parsed < 0.0:
        return 0.0
    return parsed


def _coerce_vacancy(value: Any) -> int:
    parsed = _coerce_int(value)
    if parsed is None or parsed < 0:
        return 0
    return parsed


def refresh_minutes_to_kickoff(
    slot_minute_of_day: int | None,
    query_minute_of_day: int | None,
    source_minutes_to_kickoff: int | None,
) -> tuple[int, bool]:
    """Recompute minutes-to-kickoff against the current query instant.

    Returns ``(minutes_to_kickoff, refreshed)``. When the query time or slot time
    is malformed, the source countdown is preserved and ``refreshed`` is False.

    A slot earlier in the day is treated as already expired (negative countdown),
    matching the half-open same-day booking semantics of the evening pipeline; the
    raw source countdown is only consulted to disambiguate an explicit next-day
    slot, which callers encode via a source countdown greater than the same-day
    forward horizon.
    """
    if slot_minute_of_day is None or query_minute_of_day is None:
        fallback = source_minutes_to_kickoff if source_minutes_to_kickoff is not None else 0
        return fallback, False

    same_day_delta = slot_minute_of_day - query_minute_of_day
    if same_day_delta >= 0:
        return same_day_delta, True

    # Negative same-day delta means the slot already started today. Honor an
    # explicit next-day source countdown only when it is internally consistent.
    if (
        source_minutes_to_kickoff is not None
        and source_minutes_to_kickoff >= 0
        and source_minutes_to_kickoff == same_day_delta + _MAX_FORWARD_HORIZON_MINUTES
    ):
        return int(source_minutes_to_kickoff), True
    return same_day_delta, True


def estimate_commute_minutes(distance_km: float, speed_kmh: float) -> float:
    """Convert straight/commuting distance into travel minutes at a bounded speed."""
    safe_speed = max(0.1, float(speed_kmh))
    return max(0.0, float(distance_km)) / safe_speed * 60.0


def classify_reach_tier(
    is_bookable: bool,
    distance_km: float,
    max_distance_km: float,
    commute_minutes: float,
    minutes_to_kickoff: int,
    buffer_minutes: int,
) -> tuple[str, bool, float, bool]:
    """Decide the commuting tier for a court from distance and remaining time.

    Returns ``(reach_tier, within_commute_limit, distance_over_limit_km, reachable)``.
    Hard rule: a court the player cannot physically reach before kickoff (minus
    the safety buffer) is never recommended, regardless of how many slots remain.
    """
    over_limit = max(0.0, round(distance_km - max_distance_km, 6))
    within_limit = distance_km <= max_distance_km

    if not is_bookable:
        return TIER_UNBOOKABLE, within_limit, over_limit, False

    # Reachability is a hard constraint shared by every bookable tier.
    available = minutes_to_kickoff - max(0, int(buffer_minutes))
    if available < 0 or commute_minutes > float(max(0, available)):
        return TIER_UNREACHABLE, within_limit, over_limit, False

    if within_limit:
        return TIER_WITHIN_COMMUTE, True, 0.0, True
    return TIER_REACHABLE_OVERFLOW, False, over_limit, True


def build_query_horizon(
    context: QueryTimeContext,
    raw_candidates: Sequence[Mapping[str, Any]],
) -> QueryHorizonBatch:
    """Annotate every candidate with refreshed countdown, bookability, and tier."""
    items: list[QueryAwareCourt] = []
    bookable = 0
    expired = 0
    within = 0
    overflow = 0
    unreachable = 0
    refreshed_count = 0

    for raw in raw_candidates:
        slot_hhmm = str(raw.get("slot_start_hhmm", "")).strip()
        slot_minute = parse_hhmm_to_minute(slot_hhmm) if slot_hhmm else None
        source_countdown = _coerce_int(raw.get("minutes_to_kickoff"))
        countdown, refreshed = refresh_minutes_to_kickoff(
            slot_minute_of_day=slot_minute,
            query_minute_of_day=context.query_minute_of_day,
            source_minutes_to_kickoff=source_countdown,
        )
        if refreshed:
            refreshed_count += 1

        vacancy = _coerce_vacancy(raw.get("vacant_court_count"))
        is_expired = countdown < 0
        is_bookable = (not is_expired) and vacancy > 0
        if is_expired:
            expired += 1
        if is_bookable:
            bookable += 1

        distance = _coerce_distance(raw.get("distance_km"))
        commute = round(
            estimate_commute_minutes(distance, context.commute_speed_kmh),
            4,
        )
        tier, within_limit, over_limit, reachable = classify_reach_tier(
            is_bookable=is_bookable,
            distance_km=distance,
            max_distance_km=context.max_distance_km,
            commute_minutes=commute,
            minutes_to_kickoff=countdown,
            buffer_minutes=context.buffer_minutes,
        )
        if tier == TIER_WITHIN_COMMUTE:
            within += 1
        elif tier == TIER_REACHABLE_OVERFLOW:
            overflow += 1
        elif tier == TIER_UNREACHABLE:
            unreachable += 1

        items.append(
            QueryAwareCourt(
                court_id=str(raw.get("court_id", "")).strip(),
                slot_start_hhmm=slot_hhmm,
                slot_minute_of_day=slot_minute,
                source_minutes_to_kickoff=source_countdown,
                minutes_to_kickoff=countdown,
                countdown_refreshed=refreshed,
                is_bookable=is_bookable,
                is_expired_slot=is_expired,
                distance_km=distance,
                distance_over_limit_km=over_limit,
                commute_minutes=commute,
                reachable=reachable,
                reach_tier=tier,
                within_commute_limit=within_limit,
                raw_candidate=dict(raw),
            )
        )

    return QueryHorizonBatch(
        request_id=context.request_id,
        query_time_hhmm=context.query_time_hhmm,
        query_minute_of_day=context.query_minute_of_day,
        query_time_valid=context.query_time_valid,
        max_distance_km=context.max_distance_km,
        commute_speed_kmh=context.commute_speed_kmh,
        buffer_minutes=context.buffer_minutes,
        query_district=context.query_district,
        items=tuple(items),
        bookable_count=bookable,
        expired_count=expired,
        within_commute_count=within,
        reachable_overflow_count=overflow,
        unreachable_count=unreachable,
        refreshed_countdown_count=refreshed_count,
    )

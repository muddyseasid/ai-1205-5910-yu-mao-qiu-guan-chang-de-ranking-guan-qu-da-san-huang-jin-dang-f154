"""Public contracts for M0 query-time countdown refresh and commuting reachability."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


# Reachability tiers ordered by priority. A court is only ever placed in a tier
# whose hard constraints it satisfies, so an unreachable far court can never be
# recommended merely to fill a slot.
TIER_WITHIN_COMMUTE = "within_commute"
TIER_REACHABLE_OVERFLOW = "reachable_overflow"
TIER_UNREACHABLE = "unreachable"
TIER_UNBOOKABLE = "unbookable"

VALID_TIERS = (
    TIER_WITHIN_COMMUTE,
    TIER_REACHABLE_OVERFLOW,
    TIER_UNREACHABLE,
    TIER_UNBOOKABLE,
)


@dataclass(frozen=True)
class QueryTimeContext:
    """Parsed query instant and commuting limits carried through the M0 stage."""

    request_id: str
    query_minute_of_day: int | None
    query_time_hhmm: str
    max_distance_km: float
    commute_speed_kmh: float
    buffer_minutes: int
    query_time_valid: bool
    query_district: str = ""

    @classmethod
    def from_mapping(
        cls,
        raw: Mapping[str, Any],
        default_max_distance_km: float = 8.0,
        default_commute_speed_kmh: float = 24.0,
        default_buffer_minutes: int = 10,
    ) -> "QueryTimeContext":
        """Build a query context from a rerank request payload with safe fallbacks."""
        request_id = str(raw.get("request_id", "REQ-HTTP-001")).strip() or "REQ-HTTP-001"
        query_time_hhmm = str(raw.get("query_time_hhmm", "")).strip()
        query_minute = parse_hhmm_to_minute(query_time_hhmm) if query_time_hhmm else None

        def _finite_float(key: str, fallback: float, min_bound: float) -> float:
            value = raw.get(key)
            if value is None or isinstance(value, bool):
                return fallback
            try:
                parsed = float(value)
            except (TypeError, ValueError):
                return fallback
            if not _is_finite(parsed) or parsed < min_bound:
                return fallback
            return parsed

        max_distance = _finite_float("max_distance_km", default_max_distance_km, 0.0)
        commute_speed = _finite_float("commute_speed_kmh", default_commute_speed_kmh, 0.1)
        buffer_val = raw.get("commute_buffer_minutes", default_buffer_minutes)
        try:
            buffer_minutes = max(0, int(float(buffer_val)))
        except (TypeError, ValueError):
            buffer_minutes = max(0, int(default_buffer_minutes))

        query_district = str(raw.get("query_district", "")).strip().lower()
        return cls(
            request_id=request_id,
            query_minute_of_day=query_minute,
            query_time_hhmm=query_time_hhmm,
            max_distance_km=max_distance,
            commute_speed_kmh=commute_speed,
            buffer_minutes=buffer_minutes,
            query_time_valid=query_minute is not None,
            query_district=query_district,
        )


@dataclass(frozen=True)
class QueryAwareCourt:
    """A raw candidate annotated with refreshed countdown, bookability, and reach tier."""

    court_id: str
    slot_start_hhmm: str
    slot_minute_of_day: int | None
    source_minutes_to_kickoff: int | None
    minutes_to_kickoff: int
    countdown_refreshed: bool
    is_bookable: bool
    is_expired_slot: bool
    distance_km: float
    distance_over_limit_km: float
    commute_minutes: float
    reachable: bool
    reach_tier: str
    within_commute_limit: bool
    raw_candidate: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class QueryHorizonBatch:
    """M0 output: candidates partitioned by bookability and commuting reachability."""

    request_id: str
    query_time_hhmm: str
    query_minute_of_day: int | None
    query_time_valid: bool
    max_distance_km: float
    commute_speed_kmh: float
    buffer_minutes: int
    query_district: str
    items: tuple[QueryAwareCourt, ...]
    bookable_count: int
    expired_count: int
    within_commute_count: int
    reachable_overflow_count: int
    unreachable_count: int
    refreshed_countdown_count: int

    def bookable_items(self) -> tuple[QueryAwareCourt, ...]:
        """Return still-bookable courts, within-commute first then reachable overflow."""
        ordered = sorted(
            (item for item in self.items if item.is_bookable),
            key=lambda item: (
                0 if item.reach_tier == TIER_WITHIN_COMMUTE else 1,
                -item.minutes_to_kickoff,
                item.court_id,
            ),
        )
        return tuple(ordered)


def _is_finite(value: float) -> bool:
    import math

    return math.isfinite(value)


def parse_hhmm_to_minute(slot_hhmm: str) -> int | None:
    """Parse 'HH:MM' into minute-of-day [0, 1439], returning None when malformed."""
    import re

    match = re.match(r"^(\d{1,2}):(\d{2})$", slot_hhmm.strip())
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2))
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        return None
    return hour * 60 + minute

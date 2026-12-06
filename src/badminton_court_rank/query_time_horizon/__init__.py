"""M0 query-time horizon: countdown refresh, bookability, and commuting tiering."""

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
from .horizon import (
    classify_reach_tier,
    estimate_commute_minutes,
    refresh_minutes_to_kickoff,
)
from .service import QueryTimeHorizonService

__all__ = [
    "QueryAwareCourt",
    "QueryHorizonBatch",
    "QueryTimeContext",
    "QueryTimeHorizonService",
    "TIER_REACHABLE_OVERFLOW",
    "TIER_UNBOOKABLE",
    "TIER_UNREACHABLE",
    "TIER_WITHIN_COMMUTE",
    "classify_reach_tier",
    "estimate_commute_minutes",
    "parse_hhmm_to_minute",
    "refresh_minutes_to_kickoff",
]

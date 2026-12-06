"""Service facade for M0 query-time countdown and commuting reachability."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .contracts import QueryHorizonBatch, QueryTimeContext
from .horizon import build_query_horizon


class QueryTimeHorizonService:
    """Stateless-per-request service refreshing countdowns and tiering reachability."""

    def __init__(
        self,
        default_max_distance_km: float = 8.0,
        default_commute_speed_kmh: float = 24.0,
        default_buffer_minutes: int = 10,
    ) -> None:
        self._default_max_distance_km = float(default_max_distance_km)
        self._default_commute_speed_kmh = float(default_commute_speed_kmh)
        self._default_buffer_minutes = int(default_buffer_minutes)

    @classmethod
    def from_defaults_config(
        cls,
        defaults_config: Mapping[str, Any] | None = None,
    ) -> "QueryTimeHorizonService":
        """Build the service from court_rank_defaults.json commuting section."""
        cfg = dict(defaults_config or {})
        commuting = cfg.get("commuting", {})
        return cls(
            default_max_distance_km=float(commuting.get("default_max_distance_km", 8.0)),
            default_commute_speed_kmh=float(commuting.get("commute_speed_kmh", 24.0)),
            default_buffer_minutes=int(commuting.get("commute_buffer_minutes", 10)),
        )

    def build_context(self, request_payload: Mapping[str, Any]) -> QueryTimeContext:
        """Parse the request-level query time and commuting limits."""
        return QueryTimeContext.from_mapping(
            request_payload,
            default_max_distance_km=self._default_max_distance_km,
            default_commute_speed_kmh=self._default_commute_speed_kmh,
            default_buffer_minutes=self._default_buffer_minutes,
        )

    def evaluate(
        self,
        context: QueryTimeContext,
        raw_candidates: Sequence[Mapping[str, Any]],
    ) -> QueryHorizonBatch:
        """Refresh countdowns, bookability, and reachability tiers for all candidates."""
        return build_query_horizon(context=context, raw_candidates=raw_candidates)

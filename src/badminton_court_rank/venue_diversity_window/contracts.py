"""Public contracts for M3 sliding-window district and brand diversity reranking."""

from __future__ import annotations

from dataclasses import dataclass

from ..court_policy_versions.contracts import PolicySnapshot


@dataclass(frozen=True)
class DiversityWindowRule:
    """Compiled sliding-window diversity rule bound to a specific policy config_hash."""

    policy_version: str
    config_hash: str
    district_window_size: int
    brand_window_size: int
    district_repeat_penalty: float
    brand_repeat_penalty: float
    circuit_breaker_open: bool

    @classmethod
    def from_policy(cls, snapshot: PolicySnapshot) -> "DiversityWindowRule":
        return cls(
            policy_version=snapshot.policy_version,
            config_hash=snapshot.config_hash,
            district_window_size=snapshot.district_window_size,
            brand_window_size=snapshot.brand_window_size,
            district_repeat_penalty=snapshot.district_repeat_penalty,
            brand_repeat_penalty=snapshot.brand_repeat_penalty,
            circuit_breaker_open=snapshot.circuit_breaker_open,
        )


@dataclass(frozen=True)
class ScatteredCourtItem:
    """Ranked court candidate after sliding-window district/brand diversity penalty."""

    court_id: str
    venue_id: str
    venue_name: str
    district_code: str
    brand_code: str
    surface_type: str
    vacant_court_count: int
    slot_start_hhmm: str
    minutes_to_kickoff: int
    base_score: float
    diversity_penalty: float
    scattered_score: float
    original_rank: int
    scattered_rank: int
    district_collision_in_window: int
    brand_collision_in_window: int
    is_ood: bool
    countdown_refreshed: bool = False
    is_query_bookable: bool = True
    reach_tier: str = ""
    distance_over_limit_km: float = 0.0
    commute_minutes: float = 0.0


@dataclass(frozen=True)
class DiversityRerankBatch:
    """Output batch produced by M3 diversity scatter reranker."""

    request_id: str
    policy_version: str
    config_hash: str
    items: tuple[ScatteredCourtItem, ...]
    swap_count: int
    distinct_districts: int
    distinct_brands: int
    circuit_breaker_bypass: bool = False
    cache_refresh_count: int = 0

"""Public contracts for M4 prime slot half-open window and urgency decay."""

from __future__ import annotations

from dataclasses import dataclass

from ..court_policy_versions.contracts import PolicySnapshot


@dataclass(frozen=True)
class PrimeUrgencyRule:
    """Compiled prime evening slot window and decay parameters bound to config_hash."""

    policy_version: str
    config_hash: str
    prime_start_minute: int
    prime_end_minute: int
    prime_urgency_boost: float
    urgency_half_life_minutes: float
    max_kickoff_horizon_minutes: int
    circuit_breaker_open: bool

    @classmethod
    def from_policy(cls, snapshot: PolicySnapshot) -> "PrimeUrgencyRule":
        return cls(
            policy_version=snapshot.policy_version,
            config_hash=snapshot.config_hash,
            prime_start_minute=snapshot.prime_start_minute,
            prime_end_minute=snapshot.prime_end_minute,
            prime_urgency_boost=snapshot.prime_urgency_boost,
            urgency_half_life_minutes=snapshot.urgency_half_life_minutes,
            max_kickoff_horizon_minutes=snapshot.max_kickoff_horizon_minutes,
            circuit_breaker_open=snapshot.circuit_breaker_open,
        )


@dataclass(frozen=True)
class PrimeSlotCourtItem:
    """Court item annotated with half-open prime window membership and urgency boost."""

    court_id: str
    venue_id: str
    venue_name: str
    district_code: str
    brand_code: str
    surface_type: str
    vacant_court_count: int
    slot_start_hhmm: str
    slot_minute_of_day: int
    minutes_to_kickoff: int
    is_prime_window: bool
    is_expired_slot: bool
    base_scattered_score: float
    urgency_boost: float
    final_rank_score: float
    final_rank: int
    is_ood: bool
    countdown_refreshed: bool = False
    is_query_bookable: bool = True
    reach_tier: str = ""
    distance_over_limit_km: float = 0.0
    commute_minutes: float = 0.0


@dataclass(frozen=True)
class PrimeSlotUrgencyBatch:
    """Batch output from M4 sorted descending by final_rank_score."""

    request_id: str
    policy_version: str
    config_hash: str
    items: tuple[PrimeSlotCourtItem, ...]
    prime_slot_count: int
    expired_slot_count: int
    circuit_breaker_bypass: bool = False
    cache_refresh_count: int = 0

"""Public contracts for M5 Hamilton Largest Remainder quota allocation."""

from __future__ import annotations

from dataclasses import dataclass, field


class QuotaConservationError(RuntimeError):
    """Raised when allocated integer quotas fail strict sum conservation."""


@dataclass(frozen=True)
class DistrictQuotaAllocation:
    """Allocated slot count and remainder diagnostics for a single district."""

    district_code: str
    weight: float
    exact_quota: float
    floor_quota: int
    remainder: float
    allocated_slots: int
    actual_selected_slots: int = 0

    def to_dict(self) -> dict[str, float | int | str]:
        """Serialize district allocation metrics for audit payloads."""
        return {
            "district_code": self.district_code,
            "weight": self.weight,
            "exact_quota": self.exact_quota,
            "floor_quota": self.floor_quota,
            "remainder": self.remainder,
            "allocated_slots": self.allocated_slots,
            "actual_selected_slots": self.actual_selected_slots,
        }


@dataclass(frozen=True)
class RankedBookingCourt:
    """Final court display entry after quota-constrained selection."""

    final_position: int
    court_id: str
    venue_id: str
    venue_name: str
    district_code: str
    brand_code: str
    surface_type: str
    vacant_court_count: int
    slot_start_hhmm: str
    minutes_to_kickoff: int
    is_prime_window: bool
    is_expired_slot: bool
    is_ood: bool
    urgency_boost: float
    final_rank_score: float
    quota_bucket_source: str
    is_query_bookable: bool = True
    reach_tier: str = ""
    within_commute_limit: bool = True
    distance_over_limit_km: float = 0.0
    commute_minutes: float = 0.0
    countdown_refreshed: bool = False

    def to_dict(self) -> dict[str, float | int | str | bool]:
        """Serialize ranked court entry into a JSON-compatible dictionary."""
        return {
            "final_position": self.final_position,
            "court_id": self.court_id,
            "venue_id": self.venue_id,
            "venue_name": self.venue_name,
            "district_code": self.district_code,
            "brand_code": self.brand_code,
            "surface_type": self.surface_type,
            "vacant_court_count": self.vacant_court_count,
            "slot_start_hhmm": self.slot_start_hhmm,
            "minutes_to_kickoff": self.minutes_to_kickoff,
            "is_prime_window": self.is_prime_window,
            "is_expired_slot": self.is_expired_slot,
            "is_ood": self.is_ood,
            "urgency_boost": self.urgency_boost,
            "final_rank_score": self.final_rank_score,
            "quota_bucket_source": self.quota_bucket_source,
            "is_query_bookable": self.is_query_bookable,
            "reach_tier": self.reach_tier,
            "within_commute_limit": self.within_commute_limit,
            "distance_over_limit_km": self.distance_over_limit_km,
            "commute_minutes": self.commute_minutes,
            "countdown_refreshed": self.countdown_refreshed,
        }


@dataclass(frozen=True)
class QuotaAllocationResult:
    """Final ranked court list paired with conserved district quota breakdown."""

    request_id: str
    policy_version: str
    config_hash: str
    requested_top_k: int
    effective_total_slots: int
    total_allocated_slots: int
    conservation_verified: bool
    district_allocations: tuple[DistrictQuotaAllocation, ...]
    selected_courts: tuple[RankedBookingCourt, ...] = ()
    quota_metadata: dict[str, int] = field(default_factory=dict)
    query_district: str = ""
    quota_weights_rebased: bool = False
    effective_district_weights: dict[str, float] = field(default_factory=dict)
    within_commute_selected: int = 0
    reachable_overflow_selected: int = 0

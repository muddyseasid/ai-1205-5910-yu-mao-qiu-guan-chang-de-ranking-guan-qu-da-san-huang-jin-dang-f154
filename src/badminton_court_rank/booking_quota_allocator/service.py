"""Service facade for M5 booking display quota allocation."""

from __future__ import annotations

from typing import Any, Mapping

from ..prime_slot_urgency.contracts import PrimeSlotUrgencyBatch
from .contracts import DistrictQuotaAllocation, QuotaAllocationResult
from .quota_balancer import allocate_largest_remainder, select_courts_by_quota


class BookingQuotaAllocatorService:
    """Balances display slot quotas across districts with strict conservation."""

    def __init__(
        self,
        default_district_weights: Mapping[str, float] | None = None,
        min_floor: int = 0,
        max_cap: int | None = None,
    ) -> None:
        self._default_weights = {
            k.strip().lower(): float(v)
            for k, v in (default_district_weights or {"chaoyang": 0.4, "haidian": 0.35, "xicheng": 0.25}).items()
        }
        self._min_floor = max(0, int(min_floor))
        self._max_cap = max_cap

    @classmethod
    def from_policies_config(cls, policies_config: Mapping[str, Any]) -> "BookingQuotaAllocatorService":
        """Build quota allocator service from court_rank_policies.json."""
        weights = policies_config.get("district_quota_weights", {})
        init_policy = policies_config.get("initial_policy", {})
        return cls(
            default_district_weights=weights,
            min_floor=int(init_policy.get("min_floor_per_district", 0)),
            max_cap=init_policy.get("max_cap_per_district"),
        )

    def allocate_quotas(
        self,
        total_slots: int,
        district_weights: Mapping[str, float] | None = None,
        min_floor: int | None = None,
        max_cap: int | None = None,
    ) -> tuple[dict[str, int], tuple[DistrictQuotaAllocation, ...]]:
        """Compute exact Hamilton Largest Remainder integer quotas."""
        weights = district_weights if district_weights is not None else self._default_weights
        floor_val = self._min_floor if min_floor is None else min_floor
        cap_val = self._max_cap if max_cap is None else max_cap
        return allocate_largest_remainder(
            total_slots=total_slots,
            district_weights=weights,
            min_floor=floor_val,
            max_cap=cap_val,
        )

    def select_top_courts(
        self,
        urgency_batch: PrimeSlotUrgencyBatch,
        top_k: int,
        district_weights: Mapping[str, float] | None = None,
        min_floor: int | None = None,
        max_cap: int | None = None,
        query_district: str = "",
        anchor_share: float | None = None,
    ) -> QuotaAllocationResult:
        """Select top-k courts honoring conserved district display quotas.

        When ``query_district`` is provided the quota weights are rebased so the
        player's current district anchors the Hamilton allocation.
        """
        weights = district_weights if district_weights is not None else self._default_weights
        floor_val = self._min_floor if min_floor is None else min_floor
        cap_val = self._max_cap if max_cap is None else max_cap
        return select_courts_by_quota(
            urgency_batch=urgency_batch,
            district_weights=weights,
            top_k=top_k,
            min_floor=floor_val,
            max_cap=cap_val,
            query_district=query_district,
            anchor_share=anchor_share,
        )

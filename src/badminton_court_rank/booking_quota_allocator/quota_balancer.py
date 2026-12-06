"""Largest Remainder Method (Hamilton) integer quota balancing with sum conservation."""

from __future__ import annotations

from decimal import Decimal, ROUND_FLOOR
from typing import Mapping

from ..prime_slot_urgency.contracts import PrimeSlotCourtItem, PrimeSlotUrgencyBatch
from ..query_time_horizon.contracts import (
    TIER_REACHABLE_OVERFLOW,
    TIER_WITHIN_COMMUTE,
)
from .contracts import (
    DistrictQuotaAllocation,
    QuotaAllocationResult,
    QuotaConservationError,
    RankedBookingCourt,
)
from .weight_rebaser import resolve_quota_weights


def allocate_largest_remainder(
    total_slots: int,
    district_weights: Mapping[str, float],
    min_floor: int = 0,
    max_cap: int | None = None,
) -> tuple[dict[str, int], tuple[DistrictQuotaAllocation, ...]]:
    """Allocate integer display quotas across districts with strict conservation."""
    if total_slots < 0:
        raise QuotaConservationError(f"total_slots must be >= 0, got {total_slots}")
    if not district_weights:
        if total_slots > 0:
            raise QuotaConservationError("cannot allocate positive slots with empty district_weights")
        return {}, ()

    cleaned: list[tuple[str, Decimal]] = []
    for district, raw_w in sorted(district_weights.items()):
        w_val = Decimal(str(max(0.0, float(raw_w))))
        cleaned.append((district.strip().lower(), w_val))

    if total_slots == 0:
        zero_alloc = {d: 0 for d, _ in cleaned}
        details = tuple(
            DistrictQuotaAllocation(
                district_code=d,
                weight=float(w),
                exact_quota=0.0,
                floor_quota=0,
                remainder=0.0,
                allocated_slots=0,
            )
            for d, w in cleaned
        )
        return zero_alloc, details

    total_weight = sum((w for _, w in cleaned), Decimal("0"))
    if total_weight <= Decimal("0"):
        equal_w = Decimal("1")
        cleaned = [(d, equal_w) for d, _ in cleaned]
        total_weight = Decimal(len(cleaned))

    n_districts = len(cleaned)
    effective_floor = max(0, min_floor)
    if effective_floor * n_districts > total_slots:
        effective_floor = total_slots // n_districts

    effective_cap = total_slots if max_cap is None else max(effective_floor, int(max_cap))
    if effective_cap * n_districts < total_slots:
        raise QuotaConservationError(
            f"infeasible cap: {n_districts} * {effective_cap} < total_slots {total_slots}"
        )

    total_dec = Decimal(total_slots)
    exact_map: dict[str, Decimal] = {}
    base_alloc: dict[str, int] = {}
    remainder_map: dict[str, Decimal] = {}

    for district, weight in cleaned:
        exact = (weight / total_weight) * total_dec
        floored = int(exact.to_integral_value(rounding=ROUND_FLOOR))
        bounded = max(effective_floor, min(effective_cap, floored))
        exact_map[district] = exact
        base_alloc[district] = bounded
        remainder_map[district] = exact - Decimal(floored)

    current_sum = sum(base_alloc.values())
    if current_sum < total_slots:
        deficit = total_slots - current_sum
        order = sorted(
            cleaned,
            key=lambda item: (-remainder_map[item[0]], -item[1], item[0]),
        )
        idx = 0
        guard = 0
        while deficit > 0 and guard < total_slots * n_districts + n_districts:
            district = order[idx % n_districts][0]
            if base_alloc[district] < effective_cap:
                base_alloc[district] += 1
                deficit -= 1
            idx += 1
            guard += 1
    elif current_sum > total_slots:
        surplus = current_sum - total_slots
        order = sorted(
            cleaned,
            key=lambda item: (remainder_map[item[0]], item[1], item[0]),
        )
        idx = 0
        guard = 0
        while surplus > 0 and guard < total_slots * n_districts + n_districts:
            district = order[idx % n_districts][0]
            if base_alloc[district] > effective_floor:
                base_alloc[district] -= 1
                surplus -= 1
            idx += 1
            guard += 1

    allocated_sum = sum(base_alloc.values())
    if allocated_sum != total_slots:
        raise QuotaConservationError(
            f"quota conservation violated: allocated {allocated_sum} != expected {total_slots}"
        )

    details = tuple(
        DistrictQuotaAllocation(
            district_code=district,
            weight=round(float(weight / total_weight), 6),
            exact_quota=round(float(exact_map[district]), 6),
            floor_quota=int(exact_map[district].to_integral_value(rounding=ROUND_FLOOR)),
            remainder=round(float(remainder_map[district]), 6),
            allocated_slots=base_alloc[district],
        )
        for district, weight in cleaned
    )
    return base_alloc, details


def _is_within_commute(item: PrimeSlotCourtItem) -> bool:
    """Within-commute bookable courts anchor the primary ranking list."""
    tier = getattr(item, "reach_tier", "") or ""
    if tier:
        return tier == TIER_WITHIN_COMMUTE
    # Backward-compatible fallback when M0 annotations are absent.
    return True


def _is_reachable_overflow(item: PrimeSlotCourtItem) -> bool:
    """Reachable over-limit courts are only used as elastic overflow fill."""
    return (getattr(item, "reach_tier", "") or "") == TIER_REACHABLE_OVERFLOW


def select_courts_by_quota(
    urgency_batch: PrimeSlotUrgencyBatch,
    district_weights: Mapping[str, float],
    top_k: int,
    min_floor: int = 0,
    max_cap: int | None = None,
    query_district: str = "",
    anchor_share: float | None = None,
) -> QuotaAllocationResult:
    """Select final top-k courts respecting conserved district display quotas.

    Selection is layered: within-commute bookable courts fill the primary quota
    seats first; reachable over-limit courts are only pulled in as elastic overflow
    when the within-commute supply cannot fill the requested slots. Unreachable or
    unbookable courts are never selected.
    """
    items = list(urgency_batch.items)
    # Only bookable, physically reachable courts are eligible for the ranking.
    eligible_items = [
        item
        for item in items
        if getattr(item, "is_query_bookable", True)
        and (_is_within_commute(item) or _is_reachable_overflow(item))
    ]
    effective_total = min(max(0, int(top_k)), len(eligible_items))
    base_weights = {k.strip().lower(): float(v) for k, v in district_weights.items()}
    effective_weights, rebased = resolve_quota_weights(
        base_weights,
        query_district,
        anchor_share=0.5 if anchor_share is None else anchor_share,
    )
    for item in items:
        effective_weights.setdefault(item.district_code, 0.05)
    # Re-normalize so the reported effective weights stay self-consistent after
    # any implicit district was appended; the Hamilton pass normalizes again.
    weight_sum = sum(effective_weights.values())
    if weight_sum > 0.0:
        effective_weights = {
            district: round(weight / weight_sum, 6)
            for district, weight in effective_weights.items()
        }

    if effective_total == 0:
        alloc_map, details = allocate_largest_remainder(
            0,
            effective_weights or {"default": 1.0},
            min_floor=0,
            max_cap=max_cap,
        )
        return QuotaAllocationResult(
            request_id=urgency_batch.request_id,
            policy_version=urgency_batch.policy_version,
            config_hash=urgency_batch.config_hash,
            requested_top_k=top_k,
            effective_total_slots=0,
            total_allocated_slots=0,
            conservation_verified=sum(alloc_map.values()) == 0,
            district_allocations=details,
            selected_courts=(),
            quota_metadata={},
            query_district=query_district,
            quota_weights_rebased=rebased,
            effective_district_weights=effective_weights,
        )

    target_quotas, raw_details = allocate_largest_remainder(
        total_slots=effective_total,
        district_weights=effective_weights,
        min_floor=min_floor,
        max_cap=max_cap,
    )

    # Primary pool: within-commute bookable courts, already sorted by final rank.
    primary_pool = [item for item in eligible_items if _is_within_commute(item)]
    # Elastic overflow pool: reachable but beyond the commuting distance limit.
    overflow_pool = [item for item in eligible_items if _is_reachable_overflow(item)]

    chosen_entries: list[tuple[PrimeSlotCourtItem, str]] = []
    chosen_ids: set[str] = set()
    district_taken: dict[str, int] = {d: 0 for d in effective_weights}
    within_selected = 0
    overflow_selected = 0

    def _try_fill(pool: list[PrimeSlotCourtItem], bucket_source: str) -> None:
        """Fill remaining seats from a pool while honoring district quota caps."""
        nonlocal within_selected, overflow_selected
        for item in pool:
            if len(chosen_entries) >= effective_total:
                break
            if item.court_id in chosen_ids:
                continue
            quota = target_quotas.get(item.district_code, 0)
            if district_taken.get(item.district_code, 0) >= quota:
                continue
            chosen_entries.append((item, bucket_source))
            chosen_ids.add(item.court_id)
            district_taken[item.district_code] = district_taken.get(item.district_code, 0) + 1
            if bucket_source == "primary_quota":
                within_selected += 1
            else:
                overflow_selected += 1

    # Pass 1: within-commute courts claim the primary district quota seats.
    _try_fill(primary_pool, "primary_quota")

    # Pass 2: elastic overflow — reachable far courts backfill unfilled quota seats.
    if len(chosen_entries) < effective_total:
        _try_fill(overflow_pool, "reachable_overflow")

    # Pass 3: spillover across district lines (supply shortage) within-commute first.
    if len(chosen_entries) < effective_total:
        for item in primary_pool + overflow_pool:
            if len(chosen_entries) >= effective_total:
                break
            if item.court_id not in chosen_ids:
                source = "spillover_fill"
                chosen_entries.append((item, source))
                chosen_ids.add(item.court_id)
                district_taken[item.district_code] = district_taken.get(item.district_code, 0) + 1
                if _is_reachable_overflow(item):
                    overflow_selected += 1
                else:
                    within_selected += 1

    chosen_entries.sort(key=lambda pair: (pair[0].final_rank, pair[0].court_id))
    selected_courts = tuple(
        RankedBookingCourt(
            final_position=idx + 1,
            court_id=item.court_id,
            venue_id=item.venue_id,
            venue_name=item.venue_name,
            district_code=item.district_code,
            brand_code=item.brand_code,
            surface_type=item.surface_type,
            vacant_court_count=item.vacant_court_count,
            slot_start_hhmm=item.slot_start_hhmm,
            minutes_to_kickoff=item.minutes_to_kickoff,
            is_prime_window=item.is_prime_window,
            is_expired_slot=item.is_expired_slot,
            is_ood=item.is_ood,
            urgency_boost=item.urgency_boost,
            final_rank_score=item.final_rank_score,
            quota_bucket_source=source,
            is_query_bookable=getattr(item, "is_query_bookable", True),
            reach_tier=getattr(item, "reach_tier", ""),
            within_commute_limit=_is_within_commute(item),
            distance_over_limit_km=getattr(item, "distance_over_limit_km", 0.0),
            commute_minutes=getattr(item, "commute_minutes", 0.0),
            countdown_refreshed=getattr(item, "countdown_refreshed", False),
        )
        for idx, (item, source) in enumerate(chosen_entries)
    )

    final_details = tuple(
        DistrictQuotaAllocation(
            district_code=detail.district_code,
            weight=detail.weight,
            exact_quota=detail.exact_quota,
            floor_quota=detail.floor_quota,
            remainder=detail.remainder,
            allocated_slots=detail.allocated_slots,
            actual_selected_slots=district_taken.get(detail.district_code, 0),
        )
        for detail in raw_details
    )
    total_allocated = sum(detail.allocated_slots for detail in final_details)
    if total_allocated != effective_total or len(selected_courts) != effective_total:
        raise QuotaConservationError(
            f"quota conservation failed: allocated={total_allocated}, selected={len(selected_courts)}, expected={effective_total}"
        )

    return QuotaAllocationResult(
        request_id=urgency_batch.request_id,
        policy_version=urgency_batch.policy_version,
        config_hash=urgency_batch.config_hash,
        requested_top_k=top_k,
        effective_total_slots=effective_total,
        total_allocated_slots=total_allocated,
        conservation_verified=True,
        district_allocations=final_details,
        selected_courts=selected_courts,
        quota_metadata=district_taken,
        query_district=query_district,
        quota_weights_rebased=rebased,
        effective_district_weights=effective_weights,
        within_commute_selected=within_selected,
        reachable_overflow_selected=overflow_selected,
    )

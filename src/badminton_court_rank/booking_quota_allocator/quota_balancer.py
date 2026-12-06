"""Largest Remainder Method (Hamilton) integer quota balancing with sum conservation."""

from __future__ import annotations

from decimal import Decimal, ROUND_FLOOR
from typing import Mapping

from ..prime_slot_urgency.contracts import PrimeSlotCourtItem, PrimeSlotUrgencyBatch
from .contracts import (
    DistrictQuotaAllocation,
    QuotaAllocationResult,
    QuotaConservationError,
    RankedBookingCourt,
)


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


def select_courts_by_quota(
    urgency_batch: PrimeSlotUrgencyBatch,
    district_weights: Mapping[str, float],
    top_k: int,
    min_floor: int = 0,
    max_cap: int | None = None,
) -> QuotaAllocationResult:
    """Select final top-k courts respecting conserved district display quotas."""
    items = list(urgency_batch.items)
    effective_total = min(max(0, int(top_k)), len(items))
    if effective_total == 0:
        alloc_map, details = allocate_largest_remainder(
            0,
            district_weights or {"default": 1.0},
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
        )

    active_weights = {k.strip().lower(): float(v) for k, v in district_weights.items()}
    for item in items:
        active_weights.setdefault(item.district_code, 0.05)

    target_quotas, raw_details = allocate_largest_remainder(
        total_slots=effective_total,
        district_weights=active_weights,
        min_floor=min_floor,
        max_cap=max_cap,
    )

    chosen_entries: list[tuple[PrimeSlotCourtItem, str]] = []
    chosen_ids: set[str] = set()
    district_taken: dict[str, int] = {d: 0 for d in active_weights}

    # Pass 1: honor district primary quota seats in priority rank order
    for item in items:
        if len(chosen_entries) >= effective_total:
            break
        quota = target_quotas.get(item.district_code, 0)
        if district_taken.get(item.district_code, 0) < quota:
            chosen_entries.append((item, "primary_quota"))
            chosen_ids.add(item.court_id)
            district_taken[item.district_code] = district_taken.get(item.district_code, 0) + 1

    # Pass 2: redistribute unfilled quota slots from districts with fewer candidates
    for item in items:
        if len(chosen_entries) >= effective_total:
            break
        if item.court_id not in chosen_ids:
            chosen_entries.append((item, "spillover_fill"))
            chosen_ids.add(item.court_id)
            district_taken[item.district_code] = district_taken.get(item.district_code, 0) + 1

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
    )

"""Unit tests for M5 booking_quota_allocator including  conservation."""

import unittest

from badminton_court_rank.booking_quota_allocator import (
    BookingQuotaAllocatorService,
    QuotaConservationError,
)
from badminton_court_rank.prime_slot_urgency import PrimeSlotCourtItem, PrimeSlotUrgencyBatch


def _urgency_item(court_id: str, district: str, rank: int, score: float) -> PrimeSlotCourtItem:
    return PrimeSlotCourtItem(
        court_id=court_id,
        venue_id=f"VN-{court_id}",
        venue_name=f"Venue {court_id}",
        district_code=district,
        brand_code="feiyang",
        surface_type="wooden_maple",
        vacant_court_count=3,
        slot_start_hhmm="19:00",
        slot_minute_of_day=1140,
        minutes_to_kickoff=30,
        is_prime_window=True,
        is_expired_slot=False,
        base_scattered_score=score,
        urgency_boost=0.08,
        final_rank_score=score + 0.08,
        final_rank=rank,
        is_ood=False,
    )


class TestBookingQuotaAllocator(unittest.TestCase):
    """Independent tests for Hamilton Largest Remainder quota allocation and conservation."""

    def setUp(self) -> None:
        self.svc = BookingQuotaAllocatorService(
            default_district_weights={"chaoyang": 0.34, "haidian": 0.28, "xicheng": 0.16, "dongcheng": 0.12, "fengtai": 0.10}
        )

    def test_largest_remainder_exact_fractional_distribution_and_sum_conservation(self) -> None:
        """Largest Remainder Method distributes exact integer quotas summing to total."""
        # 10 * [0.34, 0.28, 0.16, 0.12, 0.10] -> [3.4, 2.8, 1.6, 1.2, 1.0]
        # Floors: 3 + 2 + 1 + 1 + 1 = 8, remainders: haidian(0.8), xicheng(0.6) get +1 -> [3, 3, 2, 1, 1]
        alloc, details = self.svc.allocate_quotas(
            total_slots=10,
            district_weights={"chaoyang": 0.34, "haidian": 0.28, "xicheng": 0.16, "dongcheng": 0.12, "fengtai": 0.10},
        )
        self.assertEqual(sum(alloc.values()), 10)
        self.assertEqual(alloc, {"chaoyang": 3, "haidian": 3, "xicheng": 2, "dongcheng": 1, "fengtai": 1})
        self.assertEqual(sum(d.allocated_slots for d in details), 10)

    def test_equal_remainders_tie_break_deterministically_and_conserve_sum(self) -> None:
        """Exact Decimal ties across districts still conserve total_slots exactly."""
        alloc, _ = self.svc.allocate_quotas(
            total_slots=5,
            district_weights={"chaoyang": 1.0, "haidian": 1.0, "xicheng": 1.0},
        )
        self.assertEqual(sum(alloc.values()), 5)
        self.assertEqual(sorted(alloc.values()), [1, 2, 2])

    def test_zero_total_slots_and_all_zero_weights_handled_safely(self) -> None:
        """Zero requested slots returns 0 allocated; zero weights fall back to uniform weights."""
        zero_alloc, _ = self.svc.allocate_quotas(total_slots=0, district_weights={"chaoyang": 0.5, "haidian": 0.5})
        self.assertEqual(zero_alloc, {"chaoyang": 0, "haidian": 0})

        uniform_alloc, _ = self.svc.allocate_quotas(total_slots=6, district_weights={"a": 0.0, "b": 0.0, "c": 0.0})
        self.assertEqual(uniform_alloc, {"a": 2, "b": 2, "c": 2})

    def test_infeasible_cap_raises_quota_conservation_error(self) -> None:
        """Infeasible max_cap * n_districts < total_slots raises QuotaConservationError."""
        with self.assertRaises(QuotaConservationError):
            self.svc.allocate_quotas(total_slots=10, district_weights={"chaoyang": 0.5, "haidian": 0.5}, max_cap=3)

    def test_select_top_courts_redistributes_spillover_without_losing_slots(self) -> None:
        """When one district lacks supply, spillover seats keep total selected equal to top_k."""
        batch = PrimeSlotUrgencyBatch(
            request_id="REQ-SPILL",
            policy_version="v1.0.0",
            config_hash="h1",
            items=(
                _urgency_item("CT-CY-1", "chaoyang", 1, 0.90),
                _urgency_item("CT-CY-2", "chaoyang", 2, 0.88),
                _urgency_item("CT-CY-3", "chaoyang", 3, 0.86),
                _urgency_item("CT-CY-4", "chaoyang", 4, 0.84),
                _urgency_item("CT-HD-1", "haidian", 5, 0.82),
            ),
            prime_slot_count=5,
            expired_slot_count=0,
        )
        res = self.svc.select_top_courts(
            urgency_batch=batch,
            top_k=4,
            district_weights={"chaoyang": 0.50, "haidian": 0.50},
        )
        self.assertTrue(res.conservation_verified)
        self.assertEqual(res.total_allocated_slots, 4)
        self.assertEqual(len(res.selected_courts), 4)
        self.assertTrue(any(c.quota_bucket_source == "spillover_fill" for c in res.selected_courts))

    def test_empty_urgency_batch_selects_zero_courts_with_verified_conservation(self) -> None:
        """Empty upstream batch returns 0 selected courts and conservation_verified=True."""
        empty = PrimeSlotUrgencyBatch(
            request_id="REQ-EMPTY",
            policy_version="v1.0.0",
            config_hash="h1",
            items=(),
            prime_slot_count=0,
            expired_slot_count=0,
        )
        res = self.svc.select_top_courts(urgency_batch=empty, top_k=5)
        self.assertTrue(res.conservation_verified)
        self.assertEqual(res.effective_total_slots, 0)
        self.assertEqual(len(res.selected_courts), 0)


if __name__ == "__main__":
    unittest.main()

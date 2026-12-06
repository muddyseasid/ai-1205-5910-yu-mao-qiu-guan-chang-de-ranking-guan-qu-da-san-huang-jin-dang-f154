"""Unit tests for district quota weight rebasing and layered commuting selection."""

import unittest

from badminton_court_rank.booking_quota_allocator import (
    BookingQuotaAllocatorService,
    rebase_district_weights,
    resolve_quota_weights,
)
from badminton_court_rank.prime_slot_urgency import PrimeSlotCourtItem, PrimeSlotUrgencyBatch
from badminton_court_rank.query_time_horizon import (
    TIER_REACHABLE_OVERFLOW,
    TIER_UNREACHABLE,
    TIER_WITHIN_COMMUTE,
)

BASE_WEIGHTS = {
    "chaoyang": 0.34,
    "haidian": 0.28,
    "xicheng": 0.16,
    "dongcheng": 0.12,
    "fengtai": 0.10,
}


def _urgency_item(
    court_id: str,
    district: str,
    rank: int,
    score: float,
    reach_tier: str = TIER_WITHIN_COMMUTE,
    bookable: bool = True,
    over_km: float = 0.0,
    commute: float = 5.0,
) -> PrimeSlotCourtItem:
    return PrimeSlotCourtItem(
        court_id=court_id,
        venue_id=f"VN-{court_id}",
        venue_name=f"Venue {court_id}",
        district_code=district,
        brand_code="feiyang",
        surface_type="wooden_maple",
        vacant_court_count=3,
        slot_start_hhmm="20:00",
        slot_minute_of_day=1200,
        minutes_to_kickoff=40,
        is_prime_window=True,
        is_expired_slot=False,
        base_scattered_score=score,
        urgency_boost=0.05,
        final_rank_score=score + 0.05,
        final_rank=rank,
        is_ood=False,
        countdown_refreshed=True,
        is_query_bookable=bookable,
        reach_tier=reach_tier,
        distance_over_limit_km=over_km,
        commute_minutes=commute,
    )


class TestDistrictWeightRebasing(unittest.TestCase):
    """Quota weights must be re-anchored whenever the player switches district."""

    def test_anchor_district_receives_dominant_share(self) -> None:
        rebased = rebase_district_weights(BASE_WEIGHTS, "haidian")
        self.assertAlmostEqual(rebased["haidian"], 0.5, places=5)
        # No other district may outweigh the anchor.
        self.assertTrue(all(w <= rebased["haidian"] for d, w in rebased.items() if d != "haidian"))
        # Residual weights preserve original relative ordering.
        self.assertGreater(rebased["chaoyang"], rebased["xicheng"])
        self.assertGreater(rebased["xicheng"], rebased["dongcheng"])
        self.assertAlmostEqual(sum(rebased.values()), 1.0, places=6)

    def test_switching_district_moves_the_anchor(self) -> None:
        haidian_view = rebase_district_weights(BASE_WEIGHTS, "haidian")
        chaoyang_view = rebase_district_weights(BASE_WEIGHTS, "chaoyang")
        self.assertEqual(max(haidian_view, key=haidian_view.get), "haidian")
        self.assertEqual(max(chaoyang_view, key=chaoyang_view.get), "chaoyang")
        self.assertNotEqual(haidian_view, chaoyang_view)

    def test_empty_query_district_skips_rebasing(self) -> None:
        weights, rebased = resolve_quota_weights(BASE_WEIGHTS, "")
        self.assertFalse(rebased)
        self.assertEqual(weights, BASE_WEIGHTS)

    def test_anchor_missing_from_base_weights_is_inserted(self) -> None:
        rebased = rebase_district_weights({"a": 0.6, "b": 0.4}, "tongzhou")
        self.assertIn("tongzhou", rebased)
        self.assertAlmostEqual(rebased["tongzhou"], 0.5, places=5)
        self.assertAlmostEqual(sum(rebased.values()), 1.0, places=6)


class TestLayeredCourtSelection(unittest.TestCase):
    """Within-commute bookable courts fill first; overflow only backfills gaps."""

    def setUp(self) -> None:
        self.svc = BookingQuotaAllocatorService(default_district_weights=BASE_WEIGHTS)

    def _batch(self, items: tuple[PrimeSlotCourtItem, ...]) -> PrimeSlotUrgencyBatch:
        return PrimeSlotUrgencyBatch(
            request_id="REQ-LAYER",
            policy_version="v1.0.0",
            config_hash="h1",
            items=items,
            prime_slot_count=len(items),
            expired_slot_count=0,
        )

    def test_primary_quota_filled_by_within_commute_courts_first(self) -> None:
        batch = self._batch(
            (
                _urgency_item("CT-CY-1", "chaoyang", 1, 0.90, TIER_WITHIN_COMMUTE),
                _urgency_item("CT-CY-2", "chaoyang", 2, 0.88, TIER_WITHIN_COMMUTE),
                _urgency_item("CT-HD-1", "haidian", 3, 0.86, TIER_REACHABLE_OVERFLOW, over_km=1.2),
                _urgency_item("CT-HD-2", "haidian", 4, 0.84, TIER_WITHIN_COMMUTE),
            )
        )
        res = self.svc.select_top_courts(
            urgency_batch=batch,
            top_k=3,
            district_weights=BASE_WEIGHTS,
            query_district="chaoyang",
        )
        self.assertTrue(res.quota_weights_rebased)
        self.assertEqual(res.within_commute_selected, 3)
        self.assertEqual(res.reachable_overflow_selected, 0)
        self.assertNotIn("CT-HD-1", {c.court_id for c in res.selected_courts})

    def test_overflow_courts_backfill_when_within_commute_supply_runs_out(self) -> None:
        batch = self._batch(
            (
                _urgency_item("CT-CY-1", "chaoyang", 1, 0.90, TIER_WITHIN_COMMUTE),
                _urgency_item("CT-HD-1", "haidian", 2, 0.80, TIER_REACHABLE_OVERFLOW, over_km=0.8),
                _urgency_item("CT-XC-1", "xicheng", 3, 0.70, TIER_REACHABLE_OVERFLOW, over_km=1.5),
            )
        )
        res = self.svc.select_top_courts(
            urgency_batch=batch,
            top_k=3,
            district_weights=BASE_WEIGHTS,
            query_district="chaoyang",
        )
        selected = {c.court_id: c for c in res.selected_courts}
        self.assertEqual(res.within_commute_selected, 1)
        self.assertEqual(res.reachable_overflow_selected, 2)
        self.assertEqual(selected["CT-HD-1"].quota_bucket_source, "reachable_overflow")
        self.assertTrue(selected["CT-HD-1"].distance_over_limit_km > 0.0)

    def test_unreachable_courts_never_selected_even_to_fill_slots(self) -> None:
        batch = self._batch(
            (
                _urgency_item("CT-CY-1", "chaoyang", 1, 0.90, TIER_WITHIN_COMMUTE),
                _urgency_item("CT-RUSH", "haidian", 2, 0.95, TIER_UNREACHABLE, bookable=True, commute=40.0),
            )
        )
        res = self.svc.select_top_courts(
            urgency_batch=batch,
            top_k=4,
            district_weights=BASE_WEIGHTS,
            query_district="chaoyang",
        )
        # Only the reachable court is returned; the list is short rather than padded.
        self.assertEqual(res.effective_total_slots, 1)
        self.assertEqual([c.court_id for c in res.selected_courts], ["CT-CY-1"])
        self.assertTrue(res.conservation_verified)

    def test_rebased_weights_change_district_quota_allocation(self) -> None:
        # All candidates in haidian: anchoring haidian must raise its quota share.
        batch = self._batch(
            tuple(
                _urgency_item(f"CT-HD-{i}", "haidian", i + 1, 0.9 - i * 0.02, TIER_WITHIN_COMMUTE)
                for i in range(6)
            )
        )
        plain = self.svc.select_top_courts(
            urgency_batch=batch, top_k=6, district_weights=BASE_WEIGHTS
        )
        anchored = self.svc.select_top_courts(
            urgency_batch=batch, top_k=6, district_weights=BASE_WEIGHTS, query_district="haidian"
        )
        self.assertFalse(plain.quota_weights_rebased)
        self.assertTrue(anchored.quota_weights_rebased)
        plain_hd = next(d for d in plain.district_allocations if d.district_code == "haidian")
        anchored_hd = next(d for d in anchored.district_allocations if d.district_code == "haidian")
        self.assertGreaterEqual(anchored_hd.allocated_slots, plain_hd.allocated_slots)
        self.assertAlmostEqual(anchored.effective_district_weights["haidian"], 0.5, places=5)


if __name__ == "__main__":
    unittest.main()

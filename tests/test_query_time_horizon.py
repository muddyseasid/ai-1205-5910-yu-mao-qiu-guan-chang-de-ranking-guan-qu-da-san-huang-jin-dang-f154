"""Unit tests for M0 query_time_horizon countdown refresh and reachability tiering."""

import unittest

from badminton_court_rank.query_time_horizon import (
    QueryTimeContext,
    QueryTimeHorizonService,
    TIER_REACHABLE_OVERFLOW,
    TIER_UNBOOKABLE,
    TIER_UNREACHABLE,
    TIER_WITHIN_COMMUTE,
    estimate_commute_minutes,
    refresh_minutes_to_kickoff,
)


def _candidate(
    court_id: str,
    slot: str = "20:00",
    distance: float = 2.0,
    vacant: int = 3,
    source_countdown: int = 120,
) -> dict:
    return {
        "court_id": court_id,
        "district_code": "chaoyang",
        "slot_start_hhmm": slot,
        "distance_km": distance,
        "vacant_court_count": vacant,
        "minutes_to_kickoff": source_countdown,
    }


class TestQueryTimeContext(unittest.TestCase):
    """Parsing of request query time and commuting limits."""

    def test_parses_valid_query_time_and_limits(self) -> None:
        ctx = QueryTimeContext.from_mapping(
            {
                "request_id": "REQ-1",
                "query_time_hhmm": "18:25",
                "max_distance_km": 9.5,
                "commute_speed_kmh": 30.0,
                "commute_buffer_minutes": 8,
                "query_district": "Haidian",
            }
        )
        self.assertEqual(ctx.query_minute_of_day, 18 * 60 + 25)
        self.assertTrue(ctx.query_time_valid)
        self.assertEqual(ctx.max_distance_km, 9.5)
        self.assertEqual(ctx.commute_speed_kmh, 30.0)
        self.assertEqual(ctx.buffer_minutes, 8)
        self.assertEqual(ctx.query_district, "haidian")

    def test_invalid_query_time_marked_invalid_with_fallbacks(self) -> None:
        ctx = QueryTimeContext.from_mapping(
            {"query_time_hhmm": "25:99", "max_distance_km": -3.0}
        )
        self.assertFalse(ctx.query_time_valid)
        self.assertIsNone(ctx.query_minute_of_day)
        # Negative distance falls back to the safe default rather than crashing.
        self.assertEqual(ctx.max_distance_km, 8.0)


class TestCountdownRefresh(unittest.TestCase):
    """Refresh logic must supersede stale source countdowns at query time."""

    def test_future_same_day_slot_uses_refreshed_countdown(self) -> None:
        # Query 19:10, slot 20:00 -> 50 minutes regardless of stale source value.
        countdown, refreshed = refresh_minutes_to_kickoff(
            slot_minute_of_day=1200,
            query_minute_of_day=1150,
            source_minutes_to_kickoff=5,
        )
        self.assertTrue(refreshed)
        self.assertEqual(countdown, 50)

    def test_earlier_slot_today_is_expired_negative(self) -> None:
        # 18:00 slot queried at 19:10 must be expired, never wrapped to next day.
        countdown, refreshed = refresh_minutes_to_kickoff(
            slot_minute_of_day=1080,
            query_minute_of_day=1150,
            source_minutes_to_kickoff=20,
        )
        self.assertTrue(refreshed)
        self.assertEqual(countdown, -70)

    def test_malformed_time_preserves_source_countdown(self) -> None:
        countdown, refreshed = refresh_minutes_to_kickoff(
            slot_minute_of_day=None,
            query_minute_of_day=1000,
            source_minutes_to_kickoff=42,
        )
        self.assertFalse(refreshed)
        self.assertEqual(countdown, 42)

    def test_commute_minutes_basic_conversion(self) -> None:
        # 6 km at 24 km/h -> 15 minutes.
        self.assertEqual(estimate_commute_minutes(6.0, 24.0), 15.0)


class TestReachabilityTiering(unittest.TestCase):
    """Hard reachability rule and within/overflow distance layering."""

    def setUp(self) -> None:
        self.service = QueryTimeHorizonService(
            default_max_distance_km=4.0,
            default_commute_speed_kmh=24.0,
            default_buffer_minutes=10,
        )

    def _evaluate(self, candidates: list[dict], query_time: str = "19:00"):
        ctx = self.service.build_context(
            {"request_id": "REQ-R", "query_time_hhmm": query_time, "max_distance_km": 4.0}
        )
        return self.service.evaluate(ctx, candidates)

    def test_within_commute_bookable_court_tier(self) -> None:
        # 2.4 km -> 6 min travel; 20:00 kickoff with 60 min left is comfortably reachable.
        batch = self._evaluate([_candidate("CT-NEAR", "20:00", distance=2.4)])
        item = batch.items[0]
        self.assertTrue(item.is_bookable)
        self.assertEqual(item.reach_tier, TIER_WITHIN_COMMUTE)
        self.assertTrue(item.within_commute_limit)
        self.assertEqual(batch.within_commute_count, 1)

    def test_over_limit_but_reachable_court_goes_to_overflow(self) -> None:
        # 4.8 km exceeds the 4 km limit but travel is 12 min; 60 min left -> reachable.
        batch = self._evaluate([_candidate("CT-FAR", "20:00", distance=4.8)])
        item = batch.items[0]
        self.assertEqual(item.reach_tier, TIER_REACHABLE_OVERFLOW)
        self.assertFalse(item.within_commute_limit)
        self.assertAlmostEqual(item.distance_over_limit_km, 0.8, places=6)
        self.assertEqual(batch.reachable_overflow_count, 1)

    def test_unreachable_court_hard_excluded_even_with_ample_slots(self) -> None:
        # 10 km -> 25 min travel, but kickoff is in 15 min minus 10 buffer = 5 min window.
        batch = self._evaluate([_candidate("CT-RUSH", "19:15", distance=10.0, source_countdown=15)])
        item = batch.items[0]
        self.assertEqual(item.reach_tier, TIER_UNREACHABLE)
        self.assertFalse(item.reachable)
        self.assertEqual(batch.unreachable_count, 1)

    def test_expired_and_sold_out_courts_are_unbookable(self) -> None:
        candidates = [
            _candidate("CT-EXPIRED", "18:30", source_countdown=-30),
            _candidate("CT-SOLD", "20:00", vacant=0),
        ]
        batch = self._evaluate(candidates, query_time="19:00")
        tiers = {item.court_id: item.reach_tier for item in batch.items}
        self.assertEqual(tiers["CT-EXPIRED"], TIER_UNBOOKABLE)
        self.assertEqual(tiers["CT-SOLD"], TIER_UNBOOKABLE)
        self.assertEqual(batch.bookable_count, 0)
        self.assertEqual(batch.expired_count, 1)

    def test_bookable_items_order_within_commute_before_overflow(self) -> None:
        candidates = [
            _candidate("CT-OVER", "20:30", distance=4.9),
            _candidate("CT-NEAR", "20:00", distance=1.5),
        ]
        batch = self._evaluate(candidates)
        ordered = batch.bookable_items()
        self.assertEqual(ordered[0].court_id, "CT-NEAR")
        self.assertEqual(ordered[0].reach_tier, TIER_WITHIN_COMMUTE)
        self.assertEqual(ordered[1].reach_tier, TIER_REACHABLE_OVERFLOW)


if __name__ == "__main__":
    unittest.main()

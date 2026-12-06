"""Unit tests for M4 prime_slot_urgency including  and ."""

import unittest

from badminton_court_rank.court_policy_versions import PolicySnapshot
from badminton_court_rank.prime_slot_urgency import PrimeSlotUrgencyService
from badminton_court_rank.venue_diversity_window import DiversityRerankBatch, ScatteredCourtItem


def _scattered_item(
    court_id: str,
    slot_hhmm: str,
    minutes_to_kickoff: int,
    vacant: int = 3,
    base_score: float = 0.70,
) -> ScatteredCourtItem:
    return ScatteredCourtItem(
        court_id=court_id,
        venue_id=f"VN-{court_id}",
        venue_name=f"Venue {court_id}",
        district_code="chaoyang",
        brand_code="feiyang",
        surface_type="wooden_maple",
        vacant_court_count=vacant,
        slot_start_hhmm=slot_hhmm,
        minutes_to_kickoff=minutes_to_kickoff,
        base_score=base_score,
        diversity_penalty=0.0,
        scattered_score=base_score,
        original_rank=1,
        scattered_rank=1,
        district_collision_in_window=0,
        brand_collision_in_window=0,
        is_ood=False,
    )


class TestPrimeSlotUrgency(unittest.TestCase):
    """Independent tests for half-open prime evening window [18:00, 22:00) and urgency decay."""

    def test_half_open_prime_window_boundaries(self) -> None:
        """[18:00, 22:00) includes 18:00 and 21:59, excludes 17:59 and 22:00."""
        svc = PrimeSlotUrgencyService()
        self.assertFalse(svc.is_slot_in_prime_window("17:59"))
        self.assertTrue(svc.is_slot_in_prime_window("18:00"))
        self.assertTrue(svc.is_slot_in_prime_window("21:59"))
        self.assertFalse(svc.is_slot_in_prime_window("22:00"))
        self.assertFalse(svc.is_slot_in_prime_window("25:99"))

    def test_imminent_prime_slot_gets_higher_urgency_than_distant_slot(self) -> None:
        """Closer kickoff inside [18:00, 22:00) receives stronger exponential urgency boost."""
        svc = PrimeSlotUrgencyService()
        batch = DiversityRerankBatch(
            request_id="REQ-URG",
            policy_version="v1.0.0",
            config_hash="default",
            items=(
                _scattered_item("CT-FAR", "21:00", minutes_to_kickoff=120, vacant=3, base_score=0.72),
                _scattered_item("CT-NEAR", "19:00", minutes_to_kickoff=20, vacant=3, base_score=0.72),
            ),
            swap_count=0,
            distinct_districts=1,
            distinct_brands=1,
        )
        res = svc.apply_urgency(batch)
        self.assertEqual(res.items[0].court_id, "CT-NEAR")
        self.assertGreater(res.items[0].urgency_boost, res.items[1].urgency_boost)
        self.assertEqual(res.prime_slot_count, 2)

    def test_expired_slot_is_penalized_and_receives_zero_boost(self) -> None:
        """Negative minutes_to_kickoff marks slot expired and drops it below active slots."""
        svc = PrimeSlotUrgencyService()
        batch = DiversityRerankBatch(
            request_id="REQ-EXP",
            policy_version="v1.0.0",
            config_hash="default",
            items=(
                _scattered_item("CT-EXPIRED", "19:00", minutes_to_kickoff=-15, vacant=4, base_score=0.85),
                _scattered_item("CT-ACTIVE", "20:00", minutes_to_kickoff=30, vacant=2, base_score=0.65),
            ),
            swap_count=0,
            distinct_districts=1,
            distinct_brands=1,
        )
        res = svc.apply_urgency(batch)
        self.assertEqual(res.expired_slot_count, 1)
        self.assertEqual(res.items[0].court_id, "CT-ACTIVE")
        self.assertTrue(res.items[1].is_expired_slot)
        self.assertEqual(res.items[1].urgency_boost, 0.0)

    def test_sold_out_prime_slot_receives_zero_urgency_boost(self) -> None:
        """Prime slot with 0 vacant courts must not receive urgency boost."""
        svc = PrimeSlotUrgencyService()
        batch = DiversityRerankBatch(
            request_id="REQ-ZERO-VAC",
            policy_version="v1.0.0",
            config_hash="default",
            items=(_scattered_item("CT-FULL", "19:30", minutes_to_kickoff=15, vacant=0, base_score=0.50),),
            swap_count=0,
            distinct_districts=1,
            distinct_brands=1,
        )
        res = svc.apply_urgency(batch)
        self.assertEqual(res.items[0].urgency_boost, 0.0)
        self.assertTrue(res.items[0].is_prime_window)

    def test_policy_hash_update_refreshes_prime_bounds_and_boost(self) -> None:
        """Updating policy config_hash refreshes prime window bounds and boost factor."""
        p1 = PolicySnapshot(
            policy_version="v1.0.0",
            revision=1,
            config_hash="prime-h1",
            prime_start_minute=1080,
            prime_end_minute=1320,
            prime_urgency_boost=0.12,
        )
        p2 = PolicySnapshot(
            policy_version="v2.0.0",
            revision=2,
            config_hash="prime-h2",
            prime_start_minute=1020,  # 17:00
            prime_end_minute=1350,    # 22:30
            prime_urgency_boost=0.30,
        )
        svc = PrimeSlotUrgencyService(initial_policy=p1)
        self.assertFalse(svc.is_slot_in_prime_window("17:30"))
        svc.on_policy_updated(p2)
        self.assertEqual(svc.active_config_hash, "prime-h2")
        self.assertEqual(svc.cache_refresh_count, 2)
        self.assertTrue(svc.is_slot_in_prime_window("17:30"))
        self.assertFalse(svc.is_slot_in_prime_window("22:30"))

    def test_circuit_breaker_suppresses_urgency_boost(self) -> None:
        """Circuit breaker disables urgency boosts while keeping half-open flags accurate."""
        cb = PolicySnapshot(
            policy_version="v1.2-cb",
            revision=3,
            config_hash="prime-cb",
            circuit_breaker_open=True,
        )
        svc = PrimeSlotUrgencyService(initial_policy=cb)
        batch = DiversityRerankBatch(
            request_id="REQ-CB",
            policy_version="v1.2-cb",
            config_hash="prime-cb",
            items=(_scattered_item("CT-P", "19:00", minutes_to_kickoff=10, vacant=3, base_score=0.70),),
            swap_count=0,
            distinct_districts=1,
            distinct_brands=1,
        )
        res = svc.apply_urgency(batch)
        self.assertTrue(res.circuit_breaker_bypass)
        self.assertEqual(res.items[0].urgency_boost, 0.0)


if __name__ == "__main__":
    unittest.main()

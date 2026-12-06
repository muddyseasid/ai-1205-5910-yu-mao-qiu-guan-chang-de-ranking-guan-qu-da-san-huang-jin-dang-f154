"""Unit tests for M3 venue_diversity_window including  config_hash invalidation."""

import unittest

from badminton_court_rank.court_policy_versions import PolicySnapshot
from badminton_court_rank.shuttle_mtl_scorer import MtlScoreBatch, ScoredCourtCandidate
from badminton_court_rank.venue_diversity_window import VenueDiversityWindowService


def _make_scored_item(
    court_id: str,
    district: str,
    brand: str,
    score: float,
) -> ScoredCourtCandidate:
    return ScoredCourtCandidate(
        court_id=court_id,
        venue_id=f"VN-{court_id}",
        venue_name=f"Venue {court_id}",
        district_code=district,
        brand_code=brand,
        surface_type="wooden_maple",
        vacant_court_count=3,
        slot_start_hhmm="19:00",
        minutes_to_kickoff=40,
        raw_logit=1.0,
        p_book=0.6,
        p_rebook=0.7,
        ips_weight=1.1,
        debiased_score=score,
        softmax_prob=0.25,
        is_ood=False,
        ood_max_z=0.5,
    )


class TestVenueDiversityWindow(unittest.TestCase):
    """Independent tests for district/brand sliding-window scatter reranking."""

    def test_sliding_window_scatters_consecutive_same_district(self) -> None:
        """Top-scoring cluster in one district is interleaved with other districts."""
        policy = PolicySnapshot(
            policy_version="v1.0.0",
            revision=1,
            config_hash="hash-v1",
            district_window_size=3,
            brand_window_size=2,
            district_repeat_penalty=0.25,
            brand_repeat_penalty=0.15,
        )
        svc = VenueDiversityWindowService(initial_policy=policy)
        batch = MtlScoreBatch(
            request_id="REQ-DIV-1",
            items=(
                _make_scored_item("CT-CY-1", "chaoyang", "feiyang", 0.90),
                _make_scored_item("CT-CY-2", "chaoyang", "xinghui", 0.88),
                _make_scored_item("CT-CY-3", "chaoyang", "lanbo", 0.86),
                _make_scored_item("CT-HD-1", "haidian", "qingyu", 0.82),
            ),
            ood_rejected_count=0,
            max_ips_weight=1.1,
            softmax_entropy=1.3,
        )
        result = svc.rerank(batch)
        self.assertEqual(result.items[0].court_id, "CT-CY-1")
        self.assertEqual(result.items[1].district_code, "haidian")
        self.assertGreater(result.swap_count, 0)
        runs = svc.measure_consecutive_runs(result)
        self.assertLessEqual(runs["max_district_run"], 2)

    def test_brand_repeat_penalty_breaks_chain_monopoly(self) -> None:
        """Brand repeat penalty pushes non-identical brands forward inside brand window."""
        policy = PolicySnapshot(
            policy_version="v1.0.0",
            revision=1,
            config_hash="hash-brand",
            district_window_size=1,
            brand_window_size=3,
            district_repeat_penalty=0.0,
            brand_repeat_penalty=0.20,
        )
        svc = VenueDiversityWindowService(initial_policy=policy)
        batch = MtlScoreBatch(
            request_id="REQ-BRAND",
            items=(
                _make_scored_item("CT-1", "chaoyang", "feiyang", 0.92),
                _make_scored_item("CT-2", "haidian", "feiyang", 0.89),
                _make_scored_item("CT-3", "xicheng", "qingyu", 0.84),
            ),
            ood_rejected_count=0,
            max_ips_weight=1.0,
            softmax_entropy=1.0,
        )
        result = svc.rerank(batch)
        self.assertEqual([i.brand_code for i in result.items[:2]], ["feiyang", "qingyu"])

    def test_config_hash_change_invalidates_and_reloads_rule(self) -> None:
        """Updated policy config_hash invalidates cached window rules immediately."""
        p1 = PolicySnapshot(
            policy_version="v1.0.0",
            revision=1,
            config_hash="hash-001",
            district_window_size=2,
            district_repeat_penalty=0.05,
        )
        p2 = PolicySnapshot(
            policy_version="v2.0.0",
            revision=2,
            config_hash="hash-002",
            district_window_size=4,
            district_repeat_penalty=0.35,
        )
        svc = VenueDiversityWindowService(initial_policy=p1)
        self.assertEqual(svc.active_config_hash, "hash-001")
        self.assertEqual(svc.cache_refresh_count, 1)

        svc.on_policy_updated(p1)
        self.assertEqual(svc.cache_refresh_count, 1)

        svc.on_policy_updated(p2)
        self.assertEqual(svc.active_config_hash, "hash-002")
        self.assertEqual(svc.cache_refresh_count, 2)
        self.assertEqual(svc.current_rule().district_window_size, 4)
        self.assertAlmostEqual(svc.current_rule().district_repeat_penalty, 0.35)

    def test_circuit_breaker_bypasses_diversity_penalty(self) -> None:
        """Open circuit breaker preserves original MTL ordering with zero penalties."""
        cb_policy = PolicySnapshot(
            policy_version="v1.1.0-cb",
            revision=2,
            config_hash="hash-cb",
            circuit_breaker_open=True,
        )
        svc = VenueDiversityWindowService(initial_policy=cb_policy)
        batch = MtlScoreBatch(
            request_id="REQ-CB",
            items=(
                _make_scored_item("CT-1", "chaoyang", "feiyang", 0.90),
                _make_scored_item("CT-2", "chaoyang", "feiyang", 0.88),
            ),
            ood_rejected_count=0,
            max_ips_weight=1.0,
            softmax_entropy=0.6,
        )
        result = svc.rerank(batch)
        self.assertTrue(result.circuit_breaker_bypass)
        self.assertEqual(result.swap_count, 0)
        self.assertEqual([i.court_id for i in result.items], ["CT-1", "CT-2"])

    def test_empty_score_batch_handled_gracefully(self) -> None:
        """Empty MTL batch yields empty DiversityRerankBatch with zero counts."""
        svc = VenueDiversityWindowService()
        empty = MtlScoreBatch(
            request_id="REQ-EMPTY",
            items=(),
            ood_rejected_count=0,
            max_ips_weight=1.0,
            softmax_entropy=0.0,
            degraded_mode=True,
            degraded_reason="empty_candidates",
        )
        result = svc.rerank(empty)
        self.assertEqual(len(result.items), 0)
        self.assertEqual(result.distinct_districts, 0)
        self.assertEqual(svc.measure_consecutive_runs(result)["max_district_run"], 0)

    def test_distinct_counts_and_rank_indices_accurate(self) -> None:
        """Scattered items carry sequential scattered_rank and accurate distinct totals."""
        svc = VenueDiversityWindowService()
        batch = MtlScoreBatch(
            request_id="REQ-COUNTS",
            items=(
                _make_scored_item("CT-A", "chaoyang", "b1", 0.85),
                _make_scored_item("CT-B", "haidian", "b2", 0.80),
                _make_scored_item("CT-C", "xicheng", "b3", 0.75),
            ),
            ood_rejected_count=0,
            max_ips_weight=1.0,
            softmax_entropy=1.0,
        )
        result = svc.rerank(batch)
        self.assertEqual([i.scattered_rank for i in result.items], [1, 2, 3])
        self.assertEqual(result.distinct_districts, 3)
        self.assertEqual(result.distinct_brands, 3)


if __name__ == "__main__":
    unittest.main()

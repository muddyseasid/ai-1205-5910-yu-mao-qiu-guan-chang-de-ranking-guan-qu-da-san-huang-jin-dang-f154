"""Unit tests for M2 shuttle_mtl_scorer covering , , and ."""

import math
import unittest

from badminton_court_rank.court_feature_builder import (
    CourtFeatureBuilderService,
    FeatureReferenceStats,
)
from badminton_court_rank.shuttle_mtl_scorer import (
    MtlScorerConfig,
    ShuttleMtlScorerService,
)


class TestShuttleMtlScorer(unittest.TestCase):
    """Independent tests for dual-objective MTL scoring, IPS, Softmax, and OOD guard."""

    def setUp(self) -> None:
        self.stats = {
            "ceiling_height_m": FeatureReferenceStats(mean=9.8, std=1.6, min_val=5.5, max_val=18.0),
            "lighting_lux": FeatureReferenceStats(mean=520.0, std=140.0, min_val=150.0, max_val=1200.0),
            "distance_km": FeatureReferenceStats(mean=3.4, std=2.2, min_val=0.1, max_val=25.0),
            "hourly_price_cny": FeatureReferenceStats(mean=115.0, std=32.0, min_val=35.0, max_val=260.0),
            "cancel_rate": FeatureReferenceStats(mean=0.06, std=0.05, min_val=0.0, max_val=0.65),
        }
        self.feature_svc = CourtFeatureBuilderService(reference_stats=self.stats)
        self.scorer_svc = ShuttleMtlScorerService(
            config=MtlScorerConfig(
                booking_weight=0.64,
                rebook_weight=0.36,
                temperature=1.15,
                propensity_floor=0.12,
                ips_cap=4.5,
                ood_z_threshold=3.8,
                ood_fallback_prior=0.32,
            ),
            reference_stats=self.stats,
        )

    def test_max_shift_softmax_avoids_overflow_on_extreme_logits(self) -> None:
        """Max-shift Softmax produces finite probabilities summing to 1.0 on huge logits."""
        probs = self.scorer_svc.calibrate_logits([1250.0, 1249.0, -1250.0], temperature=1.0)
        self.assertEqual(len(probs), 3)
        self.assertTrue(all(math.isfinite(p) for p in probs))
        self.assertAlmostEqual(sum(probs), 1.0, places=6)
        self.assertGreater(probs[0], probs[1])
        self.assertLess(probs[2], 1e-6)

    def test_ips_debiasing_clips_zero_propensity_and_lifts_buried_court(self) -> None:
        """Zero/tiny exposure propensity is safely floored/capped and lifts low-rank slots."""
        candidates = [
            {
                "court_id": "CT-TOP-EXP",
                "surface_type": "pvc_mat",
                "ceiling_height_m": 10.0,
                "lighting_lux": 550.0,
                "distance_km": 2.5,
                "hourly_price_cny": 115.0,
                "vacant_court_count": 3,
                "total_court_count": 10,
                "cancel_rate": 0.04,
                "historical_pos": 1,
                "exposure_propensity": 0.95,
            },
            {
                "court_id": "CT-BURIED-ZERO-PROP",
                "surface_type": "pvc_mat",
                "ceiling_height_m": 10.0,
                "lighting_lux": 550.0,
                "distance_km": 2.5,
                "hourly_price_cny": 115.0,
                "vacant_court_count": 3,
                "total_court_count": 10,
                "cancel_rate": 0.04,
                "historical_pos": 10,
                "exposure_propensity": 0.0,
            },
        ]
        f_batch = self.feature_svc.build_from_dicts("REQ-IPS", candidates)
        s_batch = self.scorer_svc.score_batch(f_batch)
        by_id = {item.court_id: item for item in s_batch.items}
        self.assertLessEqual(by_id["CT-BURIED-ZERO-PROP"].ips_weight, 4.5)
        self.assertGreater(by_id["CT-BURIED-ZERO-PROP"].ips_weight, by_id["CT-TOP-EXP"].ips_weight)
        self.assertGreater(by_id["CT-BURIED-ZERO-PROP"].debiased_score, by_id["CT-TOP-EXP"].debiased_score)

    def test_ood_candidate_rejected_to_fallback_prior(self) -> None:
        """Extreme out-of-distribution feature profile is flagged OOD and pinned to prior."""
        candidates = [
            {
                "court_id": "CT-IN-DIST",
                "surface_type": "wooden_maple",
                "ceiling_height_m": 11.0,
                "lighting_lux": 600.0,
                "distance_km": 2.0,
                "hourly_price_cny": 110.0,
                "vacant_court_count": 4,
                "total_court_count": 10,
                "cancel_rate": 0.03,
            },
            {
                "court_id": "CT-EXTREME-OOD",
                "surface_type": "wooden_maple",
                "ceiling_height_m": 45.0,
                "lighting_lux": 4800.0,
                "distance_km": 95.0,
                "hourly_price_cny": 1800.0,
                "vacant_court_count": 5,
                "total_court_count": 10,
                "cancel_rate": 0.02,
            },
        ]
        f_batch = self.feature_svc.build_from_dicts("REQ-OOD", candidates)
        s_batch = self.scorer_svc.score_batch(f_batch)
        by_id = {item.court_id: item for item in s_batch.items}
        self.assertFalse(by_id["CT-IN-DIST"].is_ood)
        self.assertTrue(by_id["CT-EXTREME-OOD"].is_ood)
        self.assertEqual(s_batch.ood_rejected_count, 1)
        self.assertAlmostEqual(by_id["CT-EXTREME-OOD"].debiased_score, 0.32, places=6)
        self.assertGreater(by_id["CT-IN-DIST"].debiased_score, by_id["CT-EXTREME-OOD"].debiased_score)

    def test_sold_out_court_suppressed_below_available_court(self) -> None:
        """Courts with 0 vacant courts are suppressed below available alternatives."""
        candidates = [
            {"court_id": "CT-SOLDOUT", "vacant_court_count": 0, "total_court_count": 10},
            {"court_id": "CT-OPEN", "vacant_court_count": 3, "total_court_count": 10},
        ]
        f_batch = self.feature_svc.build_from_dicts("REQ-SOLD", candidates)
        s_batch = self.scorer_svc.score_batch(f_batch)
        self.assertEqual(s_batch.items[0].court_id, "CT-OPEN")
        self.assertLess(s_batch.items[1].debiased_score, 0.2)

    def test_empty_feature_batch_propagates_degraded_mode(self) -> None:
        """Empty guarded batch from M1 yields empty degraded MtlScoreBatch."""
        f_batch = self.feature_svc.build_from_dicts("REQ-EMPTY", [])
        s_batch = self.scorer_svc.score_batch(f_batch)
        self.assertTrue(s_batch.degraded_mode)
        self.assertEqual(len(s_batch.items), 0)
        summary = self.scorer_svc.summarize_batch(s_batch)
        self.assertEqual(summary["candidate_count"], 0)

    def test_dual_objective_probabilities_and_summary_metrics(self) -> None:
        """Verify p_book, p_rebook, softmax probabilities, and batch summary statistics."""
        f_batch = self.feature_svc.build_from_dicts(
            "REQ-SUM",
            [
                {"court_id": "CT-A", "surface_type": "wooden_maple", "vacant_court_count": 4, "total_court_count": 8},
                {"court_id": "CT-B", "surface_type": "pvc_mat", "vacant_court_count": 2, "total_court_count": 8},
            ],
        )
        s_batch = self.scorer_svc.score_batch(f_batch)
        self.assertAlmostEqual(sum(i.softmax_prob for i in s_batch.items), 1.0, places=5)
        summary = self.scorer_svc.summarize_batch(s_batch)
        self.assertEqual(summary["candidate_count"], 2)
        self.assertGreater(summary["mean_p_book"], 0.0)
        self.assertGreater(summary["mean_p_rebook"], 0.0)


if __name__ == "__main__":
    unittest.main()

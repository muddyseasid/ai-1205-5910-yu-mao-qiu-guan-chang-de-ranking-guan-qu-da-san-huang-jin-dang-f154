"""Unit tests for M1 court_feature_builder including  empty-candidate guard."""

import math
import unittest

from badminton_court_rank.court_feature_builder import (
    CourtCandidateInput,
    CourtFeatureBuilderService,
    FeatureReferenceStats,
)


class TestCourtFeatureBuilder(unittest.TestCase):
    """Independent tests for badminton court feature extraction and sanitization."""

    def setUp(self) -> None:
        self.stats = {
            "ceiling_height_m": FeatureReferenceStats(mean=9.8, std=1.6, min_val=5.5, max_val=18.0),
            "lighting_lux": FeatureReferenceStats(mean=520.0, std=140.0, min_val=150.0, max_val=1200.0),
            "distance_km": FeatureReferenceStats(mean=3.4, std=2.2, min_val=0.1, max_val=25.0),
            "hourly_price_cny": FeatureReferenceStats(mean=115.0, std=32.0, min_val=35.0, max_val=260.0),
        }
        self.service = CourtFeatureBuilderService(reference_stats=self.stats)

    def test_empty_candidate_list_returns_guarded_batch(self) -> None:
        """Empty candidates must return guarded batch without division-by-zero."""
        batch = self.service.build_from_dicts(request_id="REQ-EMPTY-43", raw_candidates=[])
        self.assertTrue(batch.empty_guard_triggered)
        self.assertEqual(batch.degraded_reason, "empty_candidates")
        self.assertEqual(len(batch.items), 0)
        self.assertEqual(batch.feature_summary["candidate_count"], 0.0)

    def test_wooden_maple_outranks_synthetic_surface_quality(self) -> None:
        """Maple wood court surfaces receive higher quality encoding than synthetic acrylic."""
        maple = CourtCandidateInput.from_dict(
            {
                "court_id": "CT-1",
                "venue_id": "VN-1",
                "venue_name": "Maple Arena",
                "district_code": "chaoyang",
                "brand_code": "b1",
                "surface_type": "wooden_maple",
                "ceiling_height_m": 12.0,
                "lighting_lux": 650.0,
                "distance_km": 2.0,
                "hourly_price_cny": 120.0,
                "vacant_court_count": 3,
                "total_court_count": 10,
                "cancel_rate": 0.02,
            }
        )
        acrylic = CourtCandidateInput.from_dict(
            {
                "court_id": "CT-2",
                "venue_id": "VN-2",
                "venue_name": "Acrylic Hall",
                "district_code": "chaoyang",
                "brand_code": "b2",
                "surface_type": "synthetic_acrylic",
                "ceiling_height_m": 12.0,
                "lighting_lux": 650.0,
                "distance_km": 2.0,
                "hourly_price_cny": 120.0,
                "vacant_court_count": 3,
                "total_court_count": 10,
                "cancel_rate": 0.02,
            }
        )
        batch = self.service.build("REQ-SURF", [maple, acrylic], preferred_surface="wooden_maple")
        self.assertFalse(batch.empty_guard_triggered)
        self.assertGreater(batch.items[0].surface_quality, batch.items[1].surface_quality)
        self.assertEqual(batch.items[0].preferred_surface_match, 1.0)
        self.assertEqual(batch.items[1].preferred_surface_match, 0.0)

    def test_nan_and_negative_dirty_fields_are_sanitized(self) -> None:
        """Corrupted NaN, None, and negative distances fall back to finite bounded values."""
        dirty = [
            {
                "court_id": "CT-DIRTY",
                "venue_id": "VN-DIRTY",
                "surface_type": "mystery_floor",
                "ceiling_height_m": None,
                "lighting_lux": "NaN",
                "distance_km": -5.0,
                "hourly_price_cny": float("inf"),
                "vacant_court_count": 99,
                "total_court_count": 6,
                "cancel_rate": None,
            }
        ]
        batch = self.service.build_from_dicts("REQ-DIRTY", dirty)
        item = batch.items[0]
        self.assertGreater(batch.sanitized_field_count, 0)
        self.assertEqual(batch.degraded_reason, "sanitized_dirty_fields")
        self.assertTrue(math.isfinite(item.ceiling_height_m))
        self.assertTrue(math.isfinite(item.lighting_lux))
        self.assertGreater(item.distance_km, 0.0)
        self.assertLessEqual(item.vacant_court_count, item.total_court_count)

    def test_vacancy_ratio_and_total_courts_clamping(self) -> None:
        """Zero total_court_count is clamped to >=1 so vacancy_ratio never divides by zero."""
        batch = self.service.build_from_dicts(
            "REQ-VAC",
            [{"court_id": "CT-Z", "vacant_court_count": 2, "total_court_count": 0}],
        )
        item = batch.items[0]
        self.assertEqual(item.total_court_count, 1)
        self.assertEqual(item.vacant_court_count, 1)
        self.assertEqual(item.normalized_features["vacancy_ratio"], 1.0)

    def test_from_defaults_config_loads_reference_stats(self) -> None:
        """Factory builds reference stats and custom surface weights cleanly."""
        svc = CourtFeatureBuilderService.from_defaults_config(
            {
                "surface_scores": {"wooden_maple": 0.99},
                "feature_reference_stats": {
                    "ceiling_height_m": {"mean": 10.0, "std": 1.5, "min": 6.0, "max": 16.0}
                },
            }
        )
        stats = svc.get_reference_stats()
        self.assertIn("ceiling_height_m", stats)
        self.assertEqual(stats["ceiling_height_m"].mean, 10.0)

    def test_auto_court_id_assigned_when_missing(self) -> None:
        """Missing court_id receives deterministic fallback identifier and sanitization tag."""
        batch = self.service.build_from_dicts("REQ-NOID", [{"venue_name": "No ID Court"}])
        self.assertEqual(batch.items[0].court_id, "CT-AUTO-001")
        self.assertIn("court_id", batch.items[0].sanitized_fields)


if __name__ == "__main__":
    unittest.main()

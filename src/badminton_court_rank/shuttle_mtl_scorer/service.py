"""Service facade for M2 dual-objective MTL scoring, IPS debiasing, and OOD checks."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..court_feature_builder.contracts import CourtFeatureBatch, FeatureReferenceStats
from .contracts import MtlScoreBatch, MtlScorerConfig
from .mtl_ranker import score_feature_batch, stable_softmax


class ShuttleMtlScorerService:
    """Stateless-per-request scorer holding calibrated MTL weights and OOD thresholds."""

    def __init__(
        self,
        config: MtlScorerConfig | None = None,
        reference_stats: Mapping[str, FeatureReferenceStats] | None = None,
    ) -> None:
        self._config = config or MtlScorerConfig()
        self._reference_stats = dict(reference_stats or {})

    @classmethod
    def from_defaults_config(
        cls,
        defaults_config: Mapping[str, Any],
        reference_stats: Mapping[str, FeatureReferenceStats] | None = None,
    ) -> "ShuttleMtlScorerService":
        """Construct scorer service from court_rank_defaults.json."""
        mtl_cfg = MtlScorerConfig.from_mapping(defaults_config.get("mtl_weights", {}))
        stats = dict(reference_stats or {})
        if not stats:
            raw_stats = defaults_config.get("feature_reference_stats", {})
            stats = {
                name: FeatureReferenceStats.from_mapping(payload)
                for name, payload in raw_stats.items()
            }
        return cls(config=mtl_cfg, reference_stats=stats)

    @property
    def config(self) -> MtlScorerConfig:
        """Return active MTL scorer configuration."""
        return self._config

    def score_batch(self, feature_batch: CourtFeatureBatch) -> MtlScoreBatch:
        """Run dual-objective scoring, IPS position debiasing, and OOD fallback."""
        return score_feature_batch(
            feature_batch=feature_batch,
            config=self._config,
            reference_stats=self._reference_stats,
        )

    def calibrate_logits(self, logits: Sequence[float], temperature: float | None = None) -> list[float]:
        """Expose max-shift Softmax calibration for diagnostics and verification."""
        temp = self._config.temperature if temperature is None else temperature
        return stable_softmax(logits, temperature=temp)

    def summarize_batch(self, batch: MtlScoreBatch) -> dict[str, float | int | bool]:
        """Compute aggregate calibration and OOD diagnostics for an MTL score batch."""
        if not batch.items:
            return {
                "candidate_count": 0,
                "ood_rejected_count": 0,
                "mean_p_book": 0.0,
                "mean_p_rebook": 0.0,
                "max_ips_weight": 1.0,
                "softmax_entropy": 0.0,
                "degraded_mode": batch.degraded_mode,
            }
        n_items = float(len(batch.items))
        mean_book = sum(item.p_book for item in batch.items) / n_items
        mean_rebook = sum(item.p_rebook for item in batch.items) / n_items
        return {
            "candidate_count": len(batch.items),
            "ood_rejected_count": batch.ood_rejected_count,
            "mean_p_book": round(mean_book, 6),
            "mean_p_rebook": round(mean_rebook, 6),
            "max_ips_weight": batch.max_ips_weight,
            "softmax_entropy": batch.softmax_entropy,
            "degraded_mode": batch.degraded_mode,
        }

"""Service facade for M1 badminton court feature construction."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .contracts import (
    CourtCandidateInput,
    CourtFeatureBatch,
    FeatureReferenceStats,
)
from .feature_extractor import DEFAULT_SURFACE_SCORES, build_feature_batch


class CourtFeatureBuilderService:
    """Stateful service holding surface scores and reference distribution stats."""

    def __init__(
        self,
        surface_scores: Mapping[str, float] | None = None,
        reference_stats: Mapping[str, FeatureReferenceStats] | None = None,
    ) -> None:
        self._surface_scores = dict(DEFAULT_SURFACE_SCORES)
        if surface_scores:
            self._surface_scores.update({k.lower(): float(v) for k, v in surface_scores.items()})
        self._reference_stats: dict[str, FeatureReferenceStats] = dict(reference_stats or {})

    @classmethod
    def from_defaults_config(cls, config: Mapping[str, Any]) -> "CourtFeatureBuilderService":
        """Build feature service from parsed court_rank_defaults.json dictionary."""
        raw_surfaces = config.get("surface_scores", {})
        raw_stats = config.get("feature_reference_stats", {})
        parsed_stats = {
            name: FeatureReferenceStats.from_mapping(payload)
            for name, payload in raw_stats.items()
        }
        return cls(surface_scores=raw_surfaces, reference_stats=parsed_stats)

    def get_reference_stats(self) -> dict[str, FeatureReferenceStats]:
        """Return reference distribution statistics used for OOD and sanitization checks."""
        return dict(self._reference_stats)

    def build_from_dicts(
        self,
        request_id: str,
        raw_candidates: Sequence[Mapping[str, Any]],
        preferred_surface: str = "",
    ) -> CourtFeatureBatch:
        """Convert raw JSON dictionaries into a sanitized CourtFeatureBatch."""
        if not raw_candidates:
            return build_feature_batch(
                request_id=request_id,
                candidates=(),
                surface_scores=self._surface_scores,
                reference_stats=self._reference_stats,
                preferred_surface=preferred_surface,
            )
        typed_candidates = [CourtCandidateInput.from_dict(item) for item in raw_candidates]
        return self.build(
            request_id=request_id,
            candidates=typed_candidates,
            preferred_surface=preferred_surface,
        )

    def build(
        self,
        request_id: str,
        candidates: Sequence[CourtCandidateInput],
        preferred_surface: str = "",
    ) -> CourtFeatureBatch:
        """Construct feature vectors with empty-candidate and dirty-value guards."""
        return build_feature_batch(
            request_id=request_id,
            candidates=candidates,
            surface_scores=self._surface_scores,
            reference_stats=self._reference_stats,
            preferred_surface=preferred_surface,
        )

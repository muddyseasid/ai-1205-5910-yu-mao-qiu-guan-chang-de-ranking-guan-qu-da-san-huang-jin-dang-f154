"""Public data contracts for badminton court feature extraction (M1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class FeatureReferenceStats:
    """Reference distribution statistics for z-score checks and bounding."""

    mean: float
    std: float
    min_val: float
    max_val: float

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "FeatureReferenceStats":
        return cls(
            mean=float(raw["mean"]),
            std=max(1e-6, float(raw["std"])),
            min_val=float(raw["min"]),
            max_val=float(raw["max"]),
        )


@dataclass(frozen=True)
class CourtCandidateInput:
    """Raw badminton court candidate payload entering the ranking pipeline."""

    court_id: str
    venue_id: str
    venue_name: str
    district_code: str
    brand_code: str
    surface_type: str
    ceiling_height_m: Any
    lighting_lux: Any
    distance_km: Any
    hourly_price_cny: Any
    vacant_court_count: Any
    total_court_count: Any
    cancel_rate: Any
    historical_pos: Any
    exposure_propensity: Any
    slot_start_hhmm: str
    minutes_to_kickoff: Any
    historical_ctr: Any = 0.22
    historical_rebook: Any = 0.40
    # M0-refreshed countdown and bookability flag. When provided, the refreshed
    # countdown supersedes the stale source minutes_to_kickoff for the whole pipeline.
    refreshed_minutes_to_kickoff: Any = None
    is_query_bookable: Any = None
    reach_tier: str = ""
    distance_over_limit_km: Any = 0.0
    commute_minutes: Any = 0.0

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "CourtCandidateInput":
        return cls(
            court_id=str(raw.get("court_id", "")).strip(),
            venue_id=str(raw.get("venue_id", "")).strip(),
            venue_name=str(raw.get("venue_name", "")).strip() or "Unnamed Venue",
            district_code=str(raw.get("district_code", "unknown")).strip().lower() or "unknown",
            brand_code=str(raw.get("brand_code", "independent")).strip().lower() or "independent",
            surface_type=str(raw.get("surface_type", "pvc_mat")).strip().lower() or "pvc_mat",
            ceiling_height_m=raw.get("ceiling_height_m"),
            lighting_lux=raw.get("lighting_lux"),
            distance_km=raw.get("distance_km"),
            hourly_price_cny=raw.get("hourly_price_cny"),
            vacant_court_count=raw.get("vacant_court_count", 0),
            total_court_count=raw.get("total_court_count", 1),
            cancel_rate=raw.get("cancel_rate"),
            historical_pos=raw.get("historical_pos", 1),
            exposure_propensity=raw.get("exposure_propensity", 0.5),
            slot_start_hhmm=str(raw.get("slot_start_hhmm", "19:00")).strip(),
            minutes_to_kickoff=raw.get("minutes_to_kickoff", 60),
            historical_ctr=raw.get("historical_ctr", 0.22),
            historical_rebook=raw.get("historical_rebook", 0.40),
            refreshed_minutes_to_kickoff=raw.get("refreshed_minutes_to_kickoff"),
            is_query_bookable=raw.get("is_query_bookable"),
            reach_tier=str(raw.get("reach_tier", "")).strip(),
            distance_over_limit_km=raw.get("distance_over_limit_km", 0.0),
            commute_minutes=raw.get("commute_minutes", 0.0),
        )


@dataclass(frozen=True)
class CourtFeatureVector:
    """Normalized and sanitized feature vector for downstream MTL scoring."""

    court_id: str
    venue_id: str
    venue_name: str
    district_code: str
    brand_code: str
    surface_type: str
    surface_quality: float
    ceiling_height_m: float
    lighting_lux: float
    distance_km: float
    hourly_price_cny: float
    vacant_court_count: int
    total_court_count: int
    cancel_rate: float
    historical_pos: int
    exposure_propensity: float
    slot_start_hhmm: str
    minutes_to_kickoff: int
    historical_ctr: float
    historical_rebook: float
    normalized_features: dict[str, float]
    sanitized_fields: tuple[str, ...] = ()
    preferred_surface_match: float = 0.0
    # M0 query-time horizon annotations carried downstream for ranking/selection.
    countdown_refreshed: bool = False
    is_query_bookable: bool = True
    reach_tier: str = ""
    distance_over_limit_km: float = 0.0
    commute_minutes: float = 0.0


@dataclass(frozen=True)
class CourtFeatureBatch:
    """Output batch produced by M1 feature builder with empty-candidate guard flags."""

    request_id: str
    items: tuple[CourtFeatureVector, ...]
    empty_guard_triggered: bool
    degraded_reason: str
    sanitized_field_count: int
    feature_summary: dict[str, float] = field(default_factory=dict)

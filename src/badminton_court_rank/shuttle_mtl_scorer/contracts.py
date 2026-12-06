"""Public contracts for M2 dual-objective MTL scoring and calibration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class MtlScorerConfig:
    """Configuration parameters for dual-objective scoring, IPS, softmax, and OOD guard."""

    booking_weight: float = 0.64
    rebook_weight: float = 0.36
    temperature: float = 1.15
    propensity_floor: float = 0.12
    ips_cap: float = 4.5
    ood_z_threshold: float = 3.8
    ood_fallback_prior: float = 0.32

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "MtlScorerConfig":
        b_w = float(raw.get("booking_weight", 0.64))
        r_w = float(raw.get("rebook_weight", 0.36))
        weight_sum = b_w + r_w
        if weight_sum <= 0.0:
            b_w, r_w = 0.64, 0.36
        else:
            b_w, r_w = b_w / weight_sum, r_w / weight_sum
        return cls(
            booking_weight=b_w,
            rebook_weight=r_w,
            temperature=max(0.05, float(raw.get("temperature", 1.15))),
            propensity_floor=max(0.01, min(1.0, float(raw.get("propensity_floor", 0.12)))),
            ips_cap=max(1.0, float(raw.get("ips_cap", 4.5))),
            ood_z_threshold=max(1.0, float(raw.get("ood_z_threshold", 3.8))),
            ood_fallback_prior=max(0.0, min(1.0, float(raw.get("ood_fallback_prior", 0.32)))),
        )


@dataclass(frozen=True)
class ScoredCourtCandidate:
    """Candidate court enriched with dual-objective scores, IPS weight, and OOD status."""

    court_id: str
    venue_id: str
    venue_name: str
    district_code: str
    brand_code: str
    surface_type: str
    vacant_court_count: int
    slot_start_hhmm: str
    minutes_to_kickoff: int
    raw_logit: float
    p_book: float
    p_rebook: float
    ips_weight: float
    debiased_score: float
    softmax_prob: float
    is_ood: bool
    ood_max_z: float
    ood_reason: str = ""
    score_breakdown: dict[str, float] = field(default_factory=dict)
    # M0 query-time horizon annotations propagated toward M5 selection.
    countdown_refreshed: bool = False
    is_query_bookable: bool = True
    reach_tier: str = ""
    distance_over_limit_km: float = 0.0
    commute_minutes: float = 0.0


@dataclass(frozen=True)
class MtlScoreBatch:
    """Batch output from M2 scorer sorted descending by debiased_score."""

    request_id: str
    items: tuple[ScoredCourtCandidate, ...]
    ood_rejected_count: int
    max_ips_weight: float
    softmax_entropy: float
    degraded_mode: bool = False
    degraded_reason: str = ""

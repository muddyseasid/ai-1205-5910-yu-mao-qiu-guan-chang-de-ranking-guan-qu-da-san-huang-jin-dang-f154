"""Public contracts for M7 causal ranking evidence records and exports."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class StageAttributionSummary:
    """Compact causal summary across M1-M5 ranking stages."""

    candidate_count: int
    sanitized_field_count: int
    ood_rejected_count: int
    max_ips_weight: float
    softmax_entropy: float
    diversity_swap_count: int
    distinct_districts: int
    distinct_brands: int
    prime_slot_count: int
    expired_slot_count: int
    total_allocated_slots: int
    conservation_verified: bool
    circuit_breaker_bypass: bool
    # M0 query-time horizon diagnostics (defaulted for backward compatibility).
    refreshed_countdown_count: int = 0
    bookable_candidate_count: int = 0
    within_commute_selected: int = 0
    reachable_overflow_selected: int = 0
    quota_weights_rebased: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CourtEvidenceRecord:
    """Immutable causal evidence entry linking request, policy hash, and ranked results."""

    evidence_id: str
    request_id: str
    player_id: str
    policy_version: str
    config_hash: str
    degraded_mode: bool
    degraded_reason: str
    attribution: StageAttributionSummary
    top_courts: tuple[dict[str, Any], ...] = ()
    district_quotas: dict[str, int] = field(default_factory=dict)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "request_id": self.request_id,
            "player_id": self.player_id,
            "policy_version": self.policy_version,
            "config_hash": self.config_hash,
            "degraded_mode": self.degraded_mode,
            "degraded_reason": self.degraded_reason,
            "attribution": self.attribution.to_dict(),
            "top_courts": list(self.top_courts),
            "district_quotas": dict(self.district_quotas),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class EvidenceExportResult:
    """Metadata returned after atomic JSON snapshot export."""

    export_path: str
    record_count: int
    active_policy_version: str
    active_config_hash: str
    exported_at: str

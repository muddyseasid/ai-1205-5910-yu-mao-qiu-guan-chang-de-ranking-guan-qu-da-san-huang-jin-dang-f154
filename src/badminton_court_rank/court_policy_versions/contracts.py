"""Public contracts and deterministic hashing for court ranking policies (M6)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Protocol


class PolicyRevisionConflictError(RuntimeError):
    """Raised when optimistic-lock expected_revision does not match active WAL revision."""


class PolicyValidationError(ValueError):
    """Raised when policy parameters violate domain bounds or cannot be found."""


def compute_policy_hash(params: Mapping[str, Any]) -> str:
    """Compute a deterministic SHA-256 config_hash over canonical policy parameters."""
    canonical_keys = (
        "policy_version",
        "district_window_size",
        "brand_window_size",
        "district_repeat_penalty",
        "brand_repeat_penalty",
        "prime_start_minute",
        "prime_end_minute",
        "prime_urgency_boost",
        "urgency_half_life_minutes",
        "max_kickoff_horizon_minutes",
        "circuit_breaker_open",
        "min_floor_per_district",
        "max_cap_per_district",
    )
    canonical = {key: params[key] for key in canonical_keys if key in params}
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


@dataclass(frozen=True)
class PolicySnapshot:
    """Immutable snapshot of active diversity, urgency, and quota policy parameters."""

    policy_version: str
    revision: int
    config_hash: str
    district_window_size: int = 3
    brand_window_size: int = 2
    district_repeat_penalty: float = 0.18
    brand_repeat_penalty: float = 0.12
    prime_start_minute: int = 1080
    prime_end_minute: int = 1320
    prime_urgency_boost: float = 0.16
    urgency_half_life_minutes: float = 45.0
    max_kickoff_horizon_minutes: int = 180
    circuit_breaker_open: bool = False
    min_floor_per_district: int = 1
    max_cap_per_district: int = 5
    updated_at: str = ""

    def to_payload_dict(self) -> dict[str, Any]:
        """Serialize policy parameters excluding runtime revision metadata."""
        data = asdict(self)
        data.pop("revision", None)
        data.pop("config_hash", None)
        data.pop("updated_at", None)
        return data

    @classmethod
    def from_mapping(
        cls,
        raw: Mapping[str, Any],
        revision: int | None = None,
        config_hash: str | None = None,
        updated_at: str = "",
    ) -> "PolicySnapshot":
        rev = int(revision if revision is not None else raw.get("revision", 1))
        version = str(raw.get("policy_version", f"v1.0.{rev}")).strip()
        if not version:
            raise PolicyValidationError("policy_version must be non-empty")

        d_win = int(raw.get("district_window_size", 3))
        b_win = int(raw.get("brand_window_size", 2))
        d_pen = float(raw.get("district_repeat_penalty", 0.18))
        b_pen = float(raw.get("brand_repeat_penalty", 0.12))
        p_start = int(raw.get("prime_start_minute", 1080))
        p_end = int(raw.get("prime_end_minute", 1320))
        p_boost = float(raw.get("prime_urgency_boost", 0.16))
        half_life = float(raw.get("urgency_half_life_minutes", 45.0))
        horizon = int(raw.get("max_kickoff_horizon_minutes", 180))
        cb_open = bool(raw.get("circuit_breaker_open", False))
        min_floor = int(raw.get("min_floor_per_district", 1))
        max_cap = int(raw.get("max_cap_per_district", 5))

        if d_win < 1 or b_win < 1:
            raise PolicyValidationError("window sizes must be >= 1")
        if p_start >= p_end or p_start < 0 or p_end > 1440:
            raise PolicyValidationError("prime slot window [start, end) must satisfy 0 <= start < end <= 1440")
        if half_life <= 0.0:
            raise PolicyValidationError("urgency_half_life_minutes must be > 0")
        if min_floor < 0 or max_cap < min_floor:
            raise PolicyValidationError("quota bounds must satisfy 0 <= min_floor <= max_cap")

        payload = {
            "policy_version": version,
            "district_window_size": d_win,
            "brand_window_size": b_win,
            "district_repeat_penalty": round(max(0.0, d_pen), 6),
            "brand_repeat_penalty": round(max(0.0, b_pen), 6),
            "prime_start_minute": p_start,
            "prime_end_minute": p_end,
            "prime_urgency_boost": round(max(0.0, p_boost), 6),
            "urgency_half_life_minutes": round(half_life, 4),
            "max_kickoff_horizon_minutes": max(15, horizon),
            "circuit_breaker_open": cb_open,
            "min_floor_per_district": min_floor,
            "max_cap_per_district": max_cap,
        }
        computed_hash = config_hash or compute_policy_hash(payload)
        return cls(
            revision=rev,
            config_hash=computed_hash,
            updated_at=updated_at,
            **payload,
        )


class PolicyBroadcastListener(Protocol):
    """Protocol implemented by downstream modules reacting to policy hash updates."""

    def on_policy_updated(self, snapshot: PolicySnapshot) -> None:
        """Invalidate caches and reload rules for the newly activated PolicySnapshot."""

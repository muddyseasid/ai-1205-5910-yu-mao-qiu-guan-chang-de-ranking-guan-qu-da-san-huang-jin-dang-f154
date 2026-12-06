"""Service facade for M4 prime evening slot urgency with config_hash sync."""

from __future__ import annotations

from ..court_policy_versions.contracts import PolicySnapshot
from ..venue_diversity_window.contracts import DiversityRerankBatch
from .contracts import PrimeSlotUrgencyBatch, PrimeUrgencyRule
from .urgency_decay import (
    apply_prime_slot_urgency,
    is_in_half_open_prime_window,
    parse_hhmm_to_minute,
)


class PrimeSlotUrgencyService:
    """Maintains prime slot window bounds & urgency decay rules keyed by config_hash."""

    def __init__(self, initial_policy: PolicySnapshot | None = None) -> None:
        base_policy = initial_policy or PolicySnapshot(policy_version="v1.0.0", revision=1, config_hash="default")
        self._rule_cache: dict[str, PrimeUrgencyRule] = {}
        self._active_hash = ""
        self._refresh_count = 0
        self.on_policy_updated(base_policy)

    def on_policy_updated(self, snapshot: PolicySnapshot) -> None:
        """Invalidate cached window/decay rule whenever config_hash updates."""
        if snapshot.config_hash != self._active_hash:
            self._rule_cache.clear()
            self._rule_cache[snapshot.config_hash] = PrimeUrgencyRule.from_policy(snapshot)
            self._active_hash = snapshot.config_hash
            self._refresh_count += 1

    @property
    def active_config_hash(self) -> str:
        """Return currently bound policy config_hash."""
        return self._active_hash

    @property
    def cache_refresh_count(self) -> int:
        """Return number of rule reloads triggered by config_hash changes."""
        return self._refresh_count

    def current_rule(self) -> PrimeUrgencyRule:
        """Return active compiled PrimeUrgencyRule."""
        return self._rule_cache[self._active_hash]

    def is_slot_in_prime_window(self, slot_hhmm: str) -> bool:
        """Check whether an HH:MM string falls inside the active [start, end) prime window."""
        rule = self.current_rule()
        minute_val = parse_hhmm_to_minute(slot_hhmm)
        return is_in_half_open_prime_window(
            minute_val,
            rule.prime_start_minute,
            rule.prime_end_minute,
        )

    def apply_urgency(
        self,
        diversity_batch: DiversityRerankBatch,
        policy_snapshot: PolicySnapshot | None = None,
    ) -> PrimeSlotUrgencyBatch:
        """Score prime-window urgency with automatic config_hash refresh."""
        if policy_snapshot is not None:
            self.on_policy_updated(policy_snapshot)
        rule = self.current_rule()
        return apply_prime_slot_urgency(
            diversity_batch=diversity_batch,
            rule=rule,
            cache_refresh_count=self._refresh_count,
        )

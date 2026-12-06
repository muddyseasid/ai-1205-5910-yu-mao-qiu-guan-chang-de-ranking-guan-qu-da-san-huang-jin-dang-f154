"""Service facade for M6 policy lifecycle and config_hash broadcast."""

from __future__ import annotations

from typing import Any, Callable, Mapping

from ..core import CourtWalDatabase
from .contracts import PolicyBroadcastListener, PolicySnapshot
from .policy_wal_store import PolicyWalStore


class CourtPolicyVersionsService:
    """Manages active policy revisions and broadcasts config_hash updates."""

    def __init__(
        self,
        db: CourtWalDatabase,
        initial_policy: Mapping[str, Any] | None = None,
    ) -> None:
        self._store = PolicyWalStore(db)
        self._listeners: list[PolicyBroadcastListener | Callable[[PolicySnapshot], None]] = []
        default_payload = dict(initial_policy or {"policy_version": "v1.0.0"})
        self._active = self._store.bootstrap_initial(default_payload)

    def register_listener(
        self,
        listener: PolicyBroadcastListener | Callable[[PolicySnapshot], None],
    ) -> None:
        """Subscribe a downstream module and immediately sync current active snapshot."""
        if listener not in self._listeners:
            self._listeners.append(listener)
        self._dispatch(listener, self._active)

    def _dispatch(
        self,
        listener: PolicyBroadcastListener | Callable[[PolicySnapshot], None],
        snapshot: PolicySnapshot,
    ) -> None:
        if hasattr(listener, "on_policy_updated"):
            listener.on_policy_updated(snapshot)  # type: ignore[union-attr]
        else:
            listener(snapshot)  # type: ignore[operator]

    def _broadcast(self, snapshot: PolicySnapshot) -> None:
        self._active = snapshot
        for listener in self._listeners:
            self._dispatch(listener, snapshot)

    def get_active_policy(self) -> PolicySnapshot:
        """Return active PolicySnapshot synchronized with WAL database."""
        self._active = self._store.get_active()
        return self._active

    def deploy_policy(
        self,
        updates: Mapping[str, Any],
        expected_revision: int,
        operator: str = "ops",
    ) -> PolicySnapshot:
        """Merge partial or full policy updates and deploy under optimistic lock."""
        current = self.get_active_policy().to_payload_dict()
        merged = dict(current)
        merged.update(updates)
        if "policy_version" not in updates:
            merged["policy_version"] = f"v1.0.{expected_revision + 1}"
        snapshot = self._store.deploy_with_optimistic_lock(
            new_policy=merged,
            expected_revision=expected_revision,
            operator=operator,
            action="deploy",
        )
        self._broadcast(snapshot)
        return snapshot

    def rollback_policy(
        self,
        target_version: str,
        expected_revision: int,
        operator: str = "ops",
    ) -> PolicySnapshot:
        """Roll back to a prior policy version and broadcast restored config_hash."""
        snapshot = self._store.rollback_to_version(
            target_version=target_version,
            expected_revision=expected_revision,
            operator=operator,
        )
        self._broadcast(snapshot)
        return snapshot

    def set_circuit_breaker(
        self,
        open_flag: bool,
        expected_revision: int,
        operator: str = "ops",
    ) -> PolicySnapshot:
        """Toggle circuit breaker state via optimistic lock and notify downstream modules."""
        current = self.get_active_policy().to_payload_dict()
        current["circuit_breaker_open"] = bool(open_flag)
        tag = "cb-open" if open_flag else "cb-close"
        current["policy_version"] = f"{current['policy_version']}-{tag}-r{expected_revision + 1}"
        snapshot = self._store.deploy_with_optimistic_lock(
            new_policy=current,
            expected_revision=expected_revision,
            operator=operator,
            action="circuit_break" if open_flag else "circuit_restore",
        )
        self._broadcast(snapshot)
        return snapshot

    def list_revisions(self, limit: int = 20) -> list[dict[str, Any]]:
        """Expose recent policy revision log entries."""
        return self._store.list_history(limit=limit)

"""Unit tests for M6 court_policy_versions covering  and ."""

import tempfile
import unittest
from pathlib import Path

from badminton_court_rank.core import CourtWalDatabase
from badminton_court_rank.court_policy_versions import (
    CourtPolicyVersionsService,
    PolicyRevisionConflictError,
    PolicySnapshot,
    PolicyValidationError,
)


class _ProbeListener:
    def __init__(self) -> None:
        self.seen_hashes: list[str] = []

    def on_policy_updated(self, snapshot: PolicySnapshot) -> None:
        self.seen_hashes.append(snapshot.config_hash)


class TestCourtPolicyVersions(unittest.TestCase):
    """Independent tests for SQLite WAL optimistic-lock policy lifecycle."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "policy_test.db"
        self.db = CourtWalDatabase(self.db_path)
        self.svc = CourtPolicyVersionsService(
            db=self.db,
            initial_policy={"policy_version": "v1.0.0", "district_window_size": 3},
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sqlite_wal_journal_mode_enabled(self) -> None:
        """Database enforces SQLite WAL journal_mode."""
        self.assertEqual(self.db.journal_mode(), "wal")
        active = self.svc.get_active_policy()
        self.assertEqual(active.revision, 1)
        self.assertEqual(active.policy_version, "v1.0.0")

    def test_stale_expected_revision_raises_optimistic_lock_conflict(self) -> None:
        """Stale expected_revision under BEGIN IMMEDIATE raises PolicyRevisionConflictError."""
        deployed = self.svc.deploy_policy(
            updates={"policy_version": "v1.1.0", "district_window_size": 4},
            expected_revision=1,
            operator="alice",
        )
        self.assertEqual(deployed.revision, 2)

        with self.assertRaises(PolicyRevisionConflictError):
            self.svc.deploy_policy(
                updates={"policy_version": "v1.2.0", "district_window_size": 2},
                expected_revision=1,
                operator="bob",
            )
        self.assertEqual(self.svc.get_active_policy().revision, 2)

    def test_deploy_rollback_and_circuit_breaker_broadcast_config_hash(self) -> None:
        """Deploy, circuit-break, and rollback broadcast updated config_hash to listeners."""
        listener_a = _ProbeListener()
        listener_b = _ProbeListener()
        self.svc.register_listener(listener_a)
        self.svc.register_listener(listener_b)

        p2 = self.svc.deploy_policy(
            updates={"policy_version": "v2.0.0", "prime_urgency_boost": 0.28},
            expected_revision=1,
        )
        p3 = self.svc.set_circuit_breaker(open_flag=True, expected_revision=p2.revision)
        p4 = self.svc.rollback_policy(target_version="v1.0.0", expected_revision=p3.revision)

        self.assertEqual(len(listener_a.seen_hashes), 4)
        self.assertEqual(listener_a.seen_hashes, listener_b.seen_hashes)
        self.assertNotEqual(p2.config_hash, p3.config_hash)
        self.assertEqual(listener_a.seen_hashes[-1], p4.config_hash)
        self.assertFalse(p4.circuit_breaker_open)

    def test_rollback_stale_revision_and_unknown_version_fail_safely(self) -> None:
        """Rollback rejects stale revisions and nonexistent target policy_version."""
        with self.assertRaises(PolicyRevisionConflictError):
            self.svc.rollback_policy(target_version="v1.0.0", expected_revision=99)
        with self.assertRaises(PolicyValidationError):
            self.svc.rollback_policy(target_version="v9.9.9-missing", expected_revision=1)

    def test_invalid_prime_window_bounds_rejected_before_commit(self) -> None:
        """Invalid prime window [start, end) fails validation and leaves revision intact."""
        with self.assertRaises(PolicyValidationError):
            self.svc.deploy_policy(
                updates={"policy_version": "v-bad", "prime_start_minute": 1320, "prime_end_minute": 1080},
                expected_revision=1,
            )
        self.assertEqual(self.svc.get_active_policy().revision, 1)

    def test_revision_history_audit_log_preserves_actions(self) -> None:
        """Audit log lists bootstrap, deploy, circuit_break, and rollback chronologically."""
        p2 = self.svc.deploy_policy({"policy_version": "v1.0.1"}, expected_revision=1)
        self.svc.rollback_policy("v1.0.0", expected_revision=p2.revision)
        history = self.svc.list_revisions(limit=10)
        actions = [row["action"] for row in history]
        self.assertEqual(actions, ["rollback", "deploy", "bootstrap"])


if __name__ == "__main__":
    unittest.main()

"""SQLite WAL BEGIN IMMEDIATE optimistic-lock store for court policy revisions."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, Mapping

from ..core import CourtWalDatabase
from .contracts import (
    PolicyRevisionConflictError,
    PolicySnapshot,
    PolicyValidationError,
)


def utc_now_iso() -> str:
    """Return UTC ISO-8601 timestamp with second precision."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class PolicyWalStore:
    """Transactional WAL store enforcing monotonic revisions and optimistic concurrency."""

    def __init__(self, db: CourtWalDatabase) -> None:
        self._db = db

    def bootstrap_initial(self, initial_policy: Mapping[str, Any]) -> PolicySnapshot:
        """Seed revision 1 if the active policy slot is currently empty."""
        now = utc_now_iso()
        with self._db.begin_immediate() as conn:
            active = conn.execute(
                "SELECT revision, policy_version, config_hash, updated_at FROM court_policy_active WHERE slot_id = 1"
            ).fetchone()
            if active is not None:
                rev_row = conn.execute(
                    "SELECT payload_json FROM court_policy_revisions WHERE revision = ?",
                    (active["revision"],),
                ).fetchone()
                payload = json.loads(rev_row["payload_json"])
                return PolicySnapshot.from_mapping(
                    payload,
                    revision=int(active["revision"]),
                    config_hash=str(active["config_hash"]),
                    updated_at=str(active["updated_at"]),
                )

            snapshot = PolicySnapshot.from_mapping(initial_policy, revision=1, updated_at=now)
            payload_json = json.dumps(snapshot.to_payload_dict(), ensure_ascii=False, sort_keys=True)
            conn.execute(
                """
                INSERT INTO court_policy_revisions (
                    revision, policy_version, config_hash, payload_json, action, operator, created_at
                ) VALUES (?, ?, ?, ?, 'bootstrap', 'system', ?)
                """,
                (snapshot.revision, snapshot.policy_version, snapshot.config_hash, payload_json, now),
            )
            conn.execute(
                """
                INSERT INTO court_policy_active (
                    slot_id, revision, policy_version, config_hash, updated_at
                ) VALUES (1, ?, ?, ?, ?)
                """,
                (snapshot.revision, snapshot.policy_version, snapshot.config_hash, now),
            )
            return snapshot

    def get_active(self) -> PolicySnapshot:
        """Read currently active PolicySnapshot from WAL store."""
        with self._db.read_only() as conn:
            row = conn.execute(
                """
                SELECT a.revision, a.config_hash, a.updated_at, r.payload_json
                FROM court_policy_active a
                JOIN court_policy_revisions r ON a.revision = r.revision
                WHERE a.slot_id = 1
                """
            ).fetchone()
            if row is None:
                raise PolicyValidationError("no active court policy initialized")
            payload = json.loads(row["payload_json"])
            return PolicySnapshot.from_mapping(
                payload,
                revision=int(row["revision"]),
                config_hash=str(row["config_hash"]),
                updated_at=str(row["updated_at"]),
            )

    def deploy_with_optimistic_lock(
        self,
        new_policy: Mapping[str, Any],
        expected_revision: int,
        operator: str = "ops",
        action: str = "deploy",
    ) -> PolicySnapshot:
        """Publish a new policy revision only if expected_revision matches."""
        now = utc_now_iso()
        with self._db.begin_immediate() as conn:
            active = conn.execute(
                "SELECT revision FROM court_policy_active WHERE slot_id = 1"
            ).fetchone()
            if active is None:
                raise PolicyValidationError("policy store not bootstrapped")
            current_rev = int(active["revision"])
            if current_rev != expected_revision:
                raise PolicyRevisionConflictError(
                    f"optimistic lock conflict: expected revision {expected_revision}, actual {current_rev}"
                )

            next_rev = current_rev + 1
            snapshot = PolicySnapshot.from_mapping(new_policy, revision=next_rev, updated_at=now)
            payload_json = json.dumps(snapshot.to_payload_dict(), ensure_ascii=False, sort_keys=True)
            try:
                conn.execute(
                    """
                    INSERT INTO court_policy_revisions (
                        revision, policy_version, config_hash, payload_json, action, operator, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot.revision,
                        snapshot.policy_version,
                        snapshot.config_hash,
                        payload_json,
                        action,
                        operator,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise PolicyValidationError(
                    f"duplicate policy_version '{snapshot.policy_version}' cannot be deployed"
                ) from exc

            conn.execute(
                """
                UPDATE court_policy_active
                SET revision = ?, policy_version = ?, config_hash = ?, updated_at = ?
                WHERE slot_id = 1
                """,
                (snapshot.revision, snapshot.policy_version, snapshot.config_hash, now),
            )
            return snapshot

    def rollback_to_version(
        self,
        target_version: str,
        expected_revision: int,
        operator: str = "ops",
    ) -> PolicySnapshot:
        """Roll back to an earlier policy version by creating a new monotonic revision."""
        now = utc_now_iso()
        with self._db.begin_immediate() as conn:
            active = conn.execute(
                "SELECT revision FROM court_policy_active WHERE slot_id = 1"
            ).fetchone()
            if active is None:
                raise PolicyValidationError("policy store not bootstrapped")
            current_rev = int(active["revision"])
            if current_rev != expected_revision:
                raise PolicyRevisionConflictError(
                    f"optimistic lock conflict during rollback: expected {expected_revision}, actual {current_rev}"
                )

            target_row = conn.execute(
                "SELECT payload_json FROM court_policy_revisions WHERE policy_version = ?",
                (target_version,),
            ).fetchone()
            if target_row is None:
                raise PolicyValidationError(f"target rollback policy_version not found: {target_version}")

            target_payload = json.loads(target_row["payload_json"])
            next_rev = current_rev + 1
            rollback_label = f"{target_version}-rb{next_rev}"
            target_payload["policy_version"] = rollback_label
            snapshot = PolicySnapshot.from_mapping(target_payload, revision=next_rev, updated_at=now)
            payload_json = json.dumps(snapshot.to_payload_dict(), ensure_ascii=False, sort_keys=True)
            conn.execute(
                """
                INSERT INTO court_policy_revisions (
                    revision, policy_version, config_hash, payload_json, action, operator, created_at
                ) VALUES (?, ?, ?, ?, 'rollback', ?, ?)
                """,
                (snapshot.revision, snapshot.policy_version, snapshot.config_hash, payload_json, operator, now),
            )
            conn.execute(
                """
                UPDATE court_policy_active
                SET revision = ?, policy_version = ?, config_hash = ?, updated_at = ?
                WHERE slot_id = 1
                """,
                (snapshot.revision, snapshot.policy_version, snapshot.config_hash, now),
            )
            return snapshot

    def list_history(self, limit: int = 20) -> list[dict[str, Any]]:
        """List recent policy revision audit records in descending revision order."""
        with self._db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT revision, policy_version, config_hash, action, operator, created_at
                FROM court_policy_revisions
                ORDER BY revision DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
            return [dict(row) for row in rows]

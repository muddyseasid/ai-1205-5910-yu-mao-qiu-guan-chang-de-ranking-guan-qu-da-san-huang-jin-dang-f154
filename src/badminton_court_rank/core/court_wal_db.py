"""SQLite WAL connection manager, schema bootstrap, and atomic JSON snapshot IO."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path("var/badminton_rank.db")


def resolve_db_path(explicit_path: str | Path | None = None) -> Path:
    """Resolve SQLite database path from argument or COURT_DB_PATH env var."""
    if explicit_path is not None:
        return Path(explicit_path)
    env_path = os.environ.get("COURT_DB_PATH", "").strip()
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


def resolve_config_dir(explicit_dir: str | Path | None = None) -> Path:
    """Resolve configuration directory from argument, env var, or repo default."""
    if explicit_dir is not None:
        return Path(explicit_dir)
    env_dir = os.environ.get("COURT_CONFIG_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    package_root = Path(__file__).resolve().parents[3]
    candidate = package_root / "configs"
    if candidate.is_dir():
        return candidate
    return Path("configs")


def load_json_file(path: str | Path) -> Any:
    """Load UTF-8 JSON content from disk with explicit path validation."""
    resolved = Path(path)
    if not resolved.is_file():
        raise FileNotFoundError(f"JSON file not found: {resolved}")
    with resolved.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def atomic_write_json(target_path: str | Path, payload: Any) -> Path:
    """Atomically write JSON payload using NamedTemporaryFile + fsync + os.replace."""
    dest = Path(target_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return dest


class CourtWalDatabase:
    """SQLite database wrapper configured for WAL mode and BEGIN IMMEDIATE locking."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = resolve_db_path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.ensure_schema()

    def connect(self) -> sqlite3.Connection:
        """Open a SQLite connection configured with WAL mode and busy timeout."""
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def begin_immediate(self) -> Iterator[sqlite3.Connection]:
        """Acquire a SQLite write lock up front via BEGIN IMMEDIATE."""
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    @contextmanager
    def read_only(self) -> Iterator[sqlite3.Connection]:
        """Provide a short-lived read connection in WAL snapshot isolation."""
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    def ensure_schema(self) -> None:
        """Create policy versioning and ranking evidence tables if absent."""
        conn = self.connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS court_policy_revisions (
                    revision INTEGER PRIMARY KEY,
                    policy_version TEXT NOT NULL UNIQUE,
                    config_hash TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    action TEXT NOT NULL,
                    operator TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS court_policy_active (
                    slot_id INTEGER PRIMARY KEY CHECK (slot_id = 1),
                    revision INTEGER NOT NULL,
                    policy_version TEXT NOT NULL,
                    config_hash TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (revision) REFERENCES court_policy_revisions(revision)
                );

                CREATE TABLE IF NOT EXISTS court_rank_evidence_log (
                    evidence_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    player_id TEXT NOT NULL,
                    policy_version TEXT NOT NULL,
                    config_hash TEXT NOT NULL,
                    degraded_mode INTEGER NOT NULL DEFAULT 0,
                    degraded_reason TEXT NOT NULL DEFAULT '',
                    summary_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_evidence_created_at
                    ON court_rank_evidence_log (created_at DESC);
                """
            )
        finally:
            conn.close()

    def journal_mode(self) -> str:
        """Inspect active SQLite journal mode."""
        with self.read_only() as conn:
            row = conn.execute("PRAGMA journal_mode").fetchone()
            return str(row[0]).lower() if row else ""

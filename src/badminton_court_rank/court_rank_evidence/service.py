"""Service facade for M7 causal evidence ledger and policy hash tracking."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..booking_quota_allocator.contracts import QuotaAllocationResult
from ..core import CourtWalDatabase
from ..court_feature_builder.contracts import CourtFeatureBatch
from ..court_policy_versions.contracts import PolicySnapshot
from ..prime_slot_urgency.contracts import PrimeSlotUrgencyBatch
from ..shuttle_mtl_scorer.contracts import MtlScoreBatch
from ..venue_diversity_window.contracts import DiversityRerankBatch
from .contracts import CourtEvidenceRecord, EvidenceExportResult
from .evidence_ledger import EvidenceLedgerStore, assemble_evidence_record


class CourtRankEvidenceService:
    """Records causal ranking evidence and keeps active policy hash synchronized."""

    def __init__(
        self,
        db: CourtWalDatabase,
        initial_policy: PolicySnapshot | None = None,
    ) -> None:
        self._store = EvidenceLedgerStore(db)
        base = initial_policy or PolicySnapshot(policy_version="v1.0.0", revision=1, config_hash="default")
        self._active_policy_version = base.policy_version
        self._active_config_hash = base.config_hash
        self._sync_count = 0

    def on_policy_updated(self, snapshot: PolicySnapshot) -> None:
        """Update tracked active policy_version and config_hash on broadcast."""
        if snapshot.config_hash != self._active_config_hash or snapshot.policy_version != self._active_policy_version:
            self._active_policy_version = snapshot.policy_version
            self._active_config_hash = snapshot.config_hash
            self._sync_count += 1

    @property
    def active_policy_version(self) -> str:
        return self._active_policy_version

    @property
    def active_config_hash(self) -> str:
        return self._active_config_hash

    @property
    def sync_count(self) -> int:
        return self._sync_count

    def record_pipeline_run(
        self,
        request_id: str,
        player_id: str,
        feature_batch: CourtFeatureBatch,
        score_batch: MtlScoreBatch,
        diversity_batch: DiversityRerankBatch,
        urgency_batch: PrimeSlotUrgencyBatch,
        quota_result: QuotaAllocationResult,
    ) -> CourtEvidenceRecord:
        """Assemble and persist an immutable causal evidence record in WAL storage."""
        record = assemble_evidence_record(
            request_id=request_id,
            player_id=player_id,
            feature_batch=feature_batch,
            score_batch=score_batch,
            diversity_batch=diversity_batch,
            urgency_batch=urgency_batch,
            quota_result=quota_result,
        )
        self._store.append_record(record)
        return record

    def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return recent causal evidence entries from SQLite WAL store."""
        return self._store.fetch_recent(limit=limit)

    def export_snapshot(self, output_path: str | Path, limit: int = 100) -> EvidenceExportResult:
        """Write an atomic JSON evidence snapshot reflecting the active policy hash."""
        return self._store.export_atomic_snapshot(
            output_path=output_path,
            active_policy_version=self._active_policy_version,
            active_config_hash=self._active_config_hash,
            limit=limit,
        )

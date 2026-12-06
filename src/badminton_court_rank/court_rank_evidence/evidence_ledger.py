"""SQLite WAL ledger persistence and atomic JSON snapshot export for M7."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..booking_quota_allocator.contracts import QuotaAllocationResult
from ..core import CourtWalDatabase, atomic_write_json
from ..court_feature_builder.contracts import CourtFeatureBatch
from ..prime_slot_urgency.contracts import PrimeSlotUrgencyBatch
from ..shuttle_mtl_scorer.contracts import MtlScoreBatch
from ..venue_diversity_window.contracts import DiversityRerankBatch
from .contracts import (
    CourtEvidenceRecord,
    EvidenceExportResult,
    StageAttributionSummary,
)


def utc_now_iso() -> str:
    """Return UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def assemble_evidence_record(
    request_id: str,
    player_id: str,
    feature_batch: CourtFeatureBatch,
    score_batch: MtlScoreBatch,
    diversity_batch: DiversityRerankBatch,
    urgency_batch: PrimeSlotUrgencyBatch,
    quota_result: QuotaAllocationResult,
) -> CourtEvidenceRecord:
    """Assemble causal evidence record from M1-M5 stage outputs."""
    degraded_reasons = [
        reason
        for reason in (feature_batch.degraded_reason, score_batch.degraded_reason)
        if reason
    ]
    degraded_mode = (
        feature_batch.empty_guard_triggered
        or score_batch.degraded_mode
        or diversity_batch.circuit_breaker_bypass
    )
    if diversity_batch.circuit_breaker_bypass:
        degraded_reasons.append("circuit_breaker_open")

    unique_reason = ";".join(dict.fromkeys(degraded_reasons))
    attribution = StageAttributionSummary(
        candidate_count=len(feature_batch.items),
        sanitized_field_count=feature_batch.sanitized_field_count,
        ood_rejected_count=score_batch.ood_rejected_count,
        max_ips_weight=score_batch.max_ips_weight,
        softmax_entropy=score_batch.softmax_entropy,
        diversity_swap_count=diversity_batch.swap_count,
        distinct_districts=diversity_batch.distinct_districts,
        distinct_brands=diversity_batch.distinct_brands,
        prime_slot_count=urgency_batch.prime_slot_count,
        expired_slot_count=urgency_batch.expired_slot_count,
        total_allocated_slots=quota_result.total_allocated_slots,
        conservation_verified=quota_result.conservation_verified,
        circuit_breaker_bypass=diversity_batch.circuit_breaker_bypass,
        refreshed_countdown_count=sum(1 for item in urgency_batch.items if item.countdown_refreshed),
        bookable_candidate_count=sum(1 for item in urgency_batch.items if item.is_query_bookable),
        within_commute_selected=quota_result.within_commute_selected,
        reachable_overflow_selected=quota_result.reachable_overflow_selected,
        quota_weights_rebased=quota_result.quota_weights_rebased,
    )

    top_courts = tuple(
        {
            "final_position": c.final_position,
            "court_id": c.court_id,
            "venue_name": c.venue_name,
            "district_code": c.district_code,
            "brand_code": c.brand_code,
            "slot_start_hhmm": c.slot_start_hhmm,
            "minutes_to_kickoff": c.minutes_to_kickoff,
            "is_prime_window": c.is_prime_window,
            "is_ood": c.is_ood,
            "is_query_bookable": c.is_query_bookable,
            "reach_tier": c.reach_tier,
            "within_commute_limit": c.within_commute_limit,
            "distance_over_limit_km": c.distance_over_limit_km,
            "commute_minutes": c.commute_minutes,
            "countdown_refreshed": c.countdown_refreshed,
            "urgency_boost": c.urgency_boost,
            "final_rank_score": c.final_rank_score,
            "quota_bucket_source": c.quota_bucket_source,
        }
        for c in quota_result.selected_courts
    )
    quotas = {d.district_code: d.allocated_slots for d in quota_result.district_allocations}

    return CourtEvidenceRecord(
        evidence_id=f"EV-{uuid.uuid4().hex[:12]}",
        request_id=request_id,
        player_id=player_id,
        policy_version=quota_result.policy_version,
        config_hash=quota_result.config_hash,
        degraded_mode=degraded_mode,
        degraded_reason=unique_reason,
        attribution=attribution,
        top_courts=top_courts,
        district_quotas=quotas,
        created_at=utc_now_iso(),
    )


class EvidenceLedgerStore:
    """SQLite WAL backing store and atomic JSON snapshot exporter for ranking evidence."""

    def __init__(self, db: CourtWalDatabase) -> None:
        self._db = db

    def append_record(self, record: CourtEvidenceRecord) -> None:
        """Persist evidence record inside a BEGIN IMMEDIATE WAL transaction."""
        payload = json.dumps(record.to_dict(), ensure_ascii=False, sort_keys=True)
        with self._db.begin_immediate() as conn:
            conn.execute(
                """
                INSERT INTO court_rank_evidence_log (
                    evidence_id, request_id, player_id, policy_version, config_hash,
                    degraded_mode, degraded_reason, summary_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.evidence_id,
                    record.request_id,
                    record.player_id,
                    record.policy_version,
                    record.config_hash,
                    1 if record.degraded_mode else 0,
                    record.degraded_reason,
                    payload,
                    record.created_at,
                ),
            )

    def fetch_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        """Query recent ranking evidence rows ordered newest first."""
        with self._db.read_only() as conn:
            rows = conn.execute(
                """
                SELECT summary_json
                FROM court_rank_evidence_log
                ORDER BY rowid DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            return [json.loads(row["summary_json"]) for row in rows]

    def export_atomic_snapshot(
        self,
        output_path: str | Path,
        active_policy_version: str,
        active_config_hash: str,
        limit: int = 100,
    ) -> EvidenceExportResult:
        """Atomically export recent evidence records to a JSON snapshot file."""
        records = self.fetch_recent(limit=limit)
        exported_at = utc_now_iso()
        bundle = {
            "exported_at": exported_at,
            "active_policy_version": active_policy_version,
            "active_config_hash": active_config_hash,
            "record_count": len(records),
            "records": records,
        }
        written_path = atomic_write_json(output_path, bundle)
        return EvidenceExportResult(
            export_path=str(written_path),
            record_count=len(records),
            active_policy_version=active_policy_version,
            active_config_hash=active_config_hash,
            exported_at=exported_at,
        )

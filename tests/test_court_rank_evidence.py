"""Unit tests for M7 court_rank_evidence ledger persistence and atomic JSON export."""

import json
import tempfile
import unittest
from pathlib import Path

from badminton_court_rank.booking_quota_allocator import (
    DistrictQuotaAllocation,
    QuotaAllocationResult,
    RankedBookingCourt,
)
from badminton_court_rank.core import CourtWalDatabase
from badminton_court_rank.court_feature_builder import CourtFeatureBatch
from badminton_court_rank.court_policy_versions import PolicySnapshot
from badminton_court_rank.court_rank_evidence import CourtRankEvidenceService
from badminton_court_rank.prime_slot_urgency import PrimeSlotUrgencyBatch
from badminton_court_rank.shuttle_mtl_scorer import MtlScoreBatch
from badminton_court_rank.venue_diversity_window import DiversityRerankBatch


class TestCourtRankEvidence(unittest.TestCase):
    """Independent tests for causal ranking evidence ledger and atomic snapshots."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.db = CourtWalDatabase(self.tmp_dir / "evidence.db")
        self.initial_policy = PolicySnapshot(
            policy_version="v1.0.0",
            revision=1,
            config_hash="ev-hash-001",
        )
        self.svc = CourtRankEvidenceService(db=self.db, initial_policy=self.initial_policy)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _record_sample(self, req_id: str, degraded: bool = False) -> object:
        f_batch = CourtFeatureBatch(
            request_id=req_id,
            items=(),
            empty_guard_triggered=degraded,
            degraded_reason="empty_candidates" if degraded else "",
            sanitized_field_count=2 if degraded else 0,
        )
        s_batch = MtlScoreBatch(
            request_id=req_id,
            items=(),
            ood_rejected_count=1 if degraded else 0,
            max_ips_weight=1.45,
            softmax_entropy=0.88,
            degraded_mode=degraded,
            degraded_reason="ood_rejected" if degraded else "",
        )
        d_batch = DiversityRerankBatch(
            request_id=req_id,
            policy_version=self.svc.active_policy_version,
            config_hash=self.svc.active_config_hash,
            items=(),
            swap_count=2,
            distinct_districts=3,
            distinct_brands=3,
        )
        u_batch = PrimeSlotUrgencyBatch(
            request_id=req_id,
            policy_version=self.svc.active_policy_version,
            config_hash=self.svc.active_config_hash,
            items=(),
            prime_slot_count=4,
            expired_slot_count=0,
        )
        q_res = QuotaAllocationResult(
            request_id=req_id,
            policy_version=self.svc.active_policy_version,
            config_hash=self.svc.active_config_hash,
            requested_top_k=2,
            effective_total_slots=1,
            total_allocated_slots=1,
            conservation_verified=True,
            district_allocations=(
                DistrictQuotaAllocation("chaoyang", 1.0, 1.0, 1, 0.0, 1, 1),
            ),
            selected_courts=(
                RankedBookingCourt(
                    final_position=1,
                    court_id="CT-CY-001",
                    venue_id="VN-1",
                    venue_name="Feiyang",
                    district_code="chaoyang",
                    brand_code="feiyang",
                    surface_type="wooden_maple",
                    vacant_court_count=3,
                    slot_start_hhmm="19:00",
                    minutes_to_kickoff=30,
                    is_prime_window=True,
                    is_expired_slot=False,
                    is_ood=False,
                    urgency_boost=0.10,
                    final_rank_score=0.88,
                    quota_bucket_source="primary_quota",
                ),
            ),
        )
        return self.svc.record_pipeline_run(
            request_id=req_id,
            player_id="PLY-100",
            feature_batch=f_batch,
            score_batch=s_batch,
            diversity_batch=d_batch,
            urgency_batch=u_batch,
            quota_result=q_res,
        )

    def test_record_and_list_recent_persists_to_sqlite_wal(self) -> None:
        """Recorded causal evidence is persisted in SQLite WAL and returned newest-first."""
        self._record_sample("REQ-1")
        self._record_sample("REQ-2")
        recent = self.svc.list_recent(limit=5)
        self.assertEqual(len(recent), 2)
        self.assertEqual(recent[0]["request_id"], "REQ-2")
        self.assertEqual(recent[1]["request_id"], "REQ-1")

    def test_degraded_reasons_deduplicated_and_recorded(self) -> None:
        """Degraded flags and deduplicated reasons are preserved on evidence attribution."""
        rec = self._record_sample("REQ-DEG", degraded=True)
        self.assertTrue(rec.degraded_mode)  # type: ignore[attr-defined]
        self.assertIn("empty_candidates", rec.degraded_reason)  # type: ignore[attr-defined]
        self.assertIn("ood_rejected", rec.degraded_reason)  # type: ignore[attr-defined]

    def test_policy_hash_sync_updates_tracked_metadata(self) -> None:
        """Evidence service syncs policy_version and config_hash on broadcast."""
        updated = PolicySnapshot(policy_version="v2.1.0", revision=2, config_hash="ev-hash-002")
        self.svc.on_policy_updated(updated)
        self.assertEqual(self.svc.active_policy_version, "v2.1.0")
        self.assertEqual(self.svc.active_config_hash, "ev-hash-002")
        self.assertEqual(self.svc.sync_count, 1)

    def test_atomic_json_snapshot_export_writes_valid_bundle(self) -> None:
        """Atomic JSON snapshot export leaves no temp files and matches ledger contents."""
        self._record_sample("REQ-EXP-1")
        out_path = self.tmp_dir / "snapshots" / "ledger.json"
        export_res = self.svc.export_snapshot(out_path, limit=10)
        self.assertTrue(out_path.is_file())
        self.assertEqual(export_res.record_count, 1)
        leftover_temps = [p for p in out_path.parent.iterdir() if p.name.startswith(".tmp_")]
        self.assertEqual(leftover_temps, [])

        loaded = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(loaded["active_config_hash"], "ev-hash-001")
        self.assertEqual(loaded["records"][0]["request_id"], "REQ-EXP-1")

    def test_atomic_export_overwrites_existing_snapshot_cleanly(self) -> None:
        """Repeated atomic exports update record count and active_config_hash cleanly."""
        out_path = self.tmp_dir / "ledger_overwrite.json"
        self._record_sample("REQ-A")
        self.svc.export_snapshot(out_path)

        self.svc.on_policy_updated(PolicySnapshot(policy_version="v3.0.0", revision=3, config_hash="ev-hash-003"))
        self._record_sample("REQ-B")
        res = self.svc.export_snapshot(out_path)
        self.assertEqual(res.record_count, 2)
        self.assertEqual(res.active_config_hash, "ev-hash-003")

    def test_list_recent_respects_limit_parameter(self) -> None:
        """Query limit bounds returned evidence entries without error."""
        for idx in range(5):
            self._record_sample(f"REQ-LIM-{idx}")
        subset = self.svc.list_recent(limit=2)
        self.assertEqual(len(subset), 2)
        self.assertEqual(subset[0]["request_id"], "REQ-LIM-4")


if __name__ == "__main__":
    unittest.main()

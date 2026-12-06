"""Stdlib ThreadingHTTPServer and 7-module ranking coordinator for badminton courts."""

from __future__ import annotations

import argparse
import json
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, urlparse

from .booking_quota_allocator import BookingQuotaAllocatorService
from .core import (
    CourtWalDatabase,
    load_json_file,
    resolve_config_dir,
    resolve_db_path,
)
from .court_feature_builder import CourtFeatureBuilderService
from .court_policy_versions import (
    CourtPolicyVersionsService,
    PolicyRevisionConflictError,
    PolicySnapshot,
    PolicyValidationError,
)
from .court_rank_evidence import CourtRankEvidenceService
from .prime_slot_urgency import PrimeSlotUrgencyService
from .query_time_horizon import QueryTimeHorizonService
from .shuttle_mtl_scorer import ShuttleMtlScorerService
from .venue_diversity_window import VenueDiversityWindowService

REGISTERED_ROUTES: tuple[dict[str, str], ...] = (
    {"method": "GET", "path": "/healthz", "summary": "Service health and active policy hash"},
    {"method": "GET", "path": "/routes", "summary": "List registered HTTP endpoints"},
    {"method": "POST", "path": "/api/v1/court/rerank", "summary": "Run M1-M7 court ranking pipeline"},
    {"method": "POST", "path": "/api/v1/court/policy/deploy", "summary": "Deploy policy with optimistic lock"},
    {"method": "POST", "path": "/api/v1/court/policy/rollback", "summary": "Rollback policy revision"},
    {"method": "GET", "path": "/api/v1/court/evidence/recent", "summary": "Query recent ranking evidence"},
)


class CourtRankingEngine:
    """Coordinates M1-M7 services and propagates policy config_hash updates."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        config_dir: str | Path | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.db = CourtWalDatabase(resolve_db_path(db_path))
        cfg_dir = resolve_config_dir(config_dir)
        defaults_cfg = load_json_file(cfg_dir / "court_rank_defaults.json")
        policies_cfg = load_json_file(cfg_dir / "court_rank_policies.json")

        self.feature_service = CourtFeatureBuilderService.from_defaults_config(defaults_cfg)
        self.mtl_service = ShuttleMtlScorerService.from_defaults_config(
            defaults_cfg,
            reference_stats=self.feature_service.get_reference_stats(),
        )
        self.horizon_service = QueryTimeHorizonService.from_defaults_config(defaults_cfg)
        self.policy_service = CourtPolicyVersionsService(
            db=self.db,
            initial_policy=policies_cfg.get("initial_policy", {}),
        )
        active = self.policy_service.get_active_policy()
        self.diversity_service = VenueDiversityWindowService(initial_policy=active)
        self.urgency_service = PrimeSlotUrgencyService(initial_policy=active)
        self.quota_service = BookingQuotaAllocatorService.from_policies_config(policies_cfg)
        self.evidence_service = CourtRankEvidenceService(db=self.db, initial_policy=active)

        # Register M3, M4, M7 to receive config_hash broadcasts from M6
        self.policy_service.register_listener(self.diversity_service)
        self.policy_service.register_listener(self.urgency_service)
        self.policy_service.register_listener(self.evidence_service)

    def active_policy(self) -> PolicySnapshot:
        """Return currently active policy snapshot."""
        with self._lock:
            return self.policy_service.get_active_policy()

    def rerank(
        self,
        request_payload: Mapping[str, Any],
        export_path: str | Path | None = None,
    ) -> dict[str, Any]:
        """Execute end-to-end M0-M5 ranking pipeline and persist M7 evidence."""
        with self._lock:
            request_id = str(request_payload.get("request_id", "REQ-HTTP-001")).strip() or "REQ-HTTP-001"
            player_id = str(request_payload.get("player_id", "PLY-ANON")).strip() or "PLY-ANON"
            preferred_surface = str(request_payload.get("preferred_surface", "")).strip()
            top_k = int(request_payload.get("top_k", 8))
            raw_candidates = request_payload.get("candidates", [])
            district_weights = request_payload.get("district_quota_weights")

            policy = self.policy_service.get_active_policy()
            self.diversity_service.on_policy_updated(policy)
            self.urgency_service.on_policy_updated(policy)
            self.evidence_service.on_policy_updated(policy)

            # M0: refresh countdowns against this query's instant and tier reachability.
            horizon_context = self.horizon_service.build_context(request_payload)
            horizon_batch = self.horizon_service.evaluate(horizon_context, raw_candidates)
            annotated_candidates = [
                {
                    **item.raw_candidate,
                    "minutes_to_kickoff": item.minutes_to_kickoff,
                    "refreshed_minutes_to_kickoff": item.minutes_to_kickoff,
                    "is_query_bookable": item.is_bookable,
                    "reach_tier": item.reach_tier,
                    "distance_over_limit_km": item.distance_over_limit_km,
                    "commute_minutes": item.commute_minutes,
                }
                for item in horizon_batch.items
            ]

            feature_batch = self.feature_service.build_from_dicts(
                request_id=request_id,
                raw_candidates=annotated_candidates,
                preferred_surface=preferred_surface,
            )
            score_batch = self.mtl_service.score_batch(feature_batch)
            diversity_batch = self.diversity_service.rerank(score_batch, policy_snapshot=policy)
            urgency_batch = self.urgency_service.apply_urgency(diversity_batch, policy_snapshot=policy)
            quota_result = self.quota_service.select_top_courts(
                urgency_batch=urgency_batch,
                top_k=top_k,
                district_weights=district_weights,
                min_floor=policy.min_floor_per_district,
                max_cap=policy.max_cap_per_district,
                query_district=horizon_context.query_district,
            )
            evidence = self.evidence_service.record_pipeline_run(
                request_id=request_id,
                player_id=player_id,
                feature_batch=feature_batch,
                score_batch=score_batch,
                diversity_batch=diversity_batch,
                urgency_batch=urgency_batch,
                quota_result=quota_result,
            )

            export_meta = None
            if export_path is not None:
                export_res = self.evidence_service.export_snapshot(export_path)
                export_meta = {
                    "export_path": export_res.export_path,
                    "record_count": export_res.record_count,
                    "active_config_hash": export_res.active_config_hash,
                }

            return {
                "request_id": request_id,
                "player_id": player_id,
                "policy_version": policy.policy_version,
                "revision": policy.revision,
                "config_hash": policy.config_hash,
                "query_time_hhmm": horizon_batch.query_time_hhmm,
                "query_time_valid": horizon_batch.query_time_valid,
                "query_district": horizon_batch.query_district,
                "commute_limit_km": horizon_batch.max_distance_km,
                "commute_speed_kmh": horizon_batch.commute_speed_kmh,
                "commute_buffer_minutes": horizon_batch.buffer_minutes,
                "countdown_refreshed_count": horizon_batch.refreshed_countdown_count,
                "bookable_candidate_count": horizon_batch.bookable_count,
                "expired_candidate_count": horizon_batch.expired_count,
                "within_commute_candidate_count": horizon_batch.within_commute_count,
                "reachable_overflow_candidate_count": horizon_batch.reachable_overflow_count,
                "unreachable_candidate_count": horizon_batch.unreachable_count,
                "quota_weights_rebased": quota_result.quota_weights_rebased,
                "effective_district_weights": quota_result.effective_district_weights,
                "within_commute_selected": quota_result.within_commute_selected,
                "reachable_overflow_selected": quota_result.reachable_overflow_selected,
                "empty_guard_triggered": feature_batch.empty_guard_triggered,
                "degraded_mode": evidence.degraded_mode,
                "degraded_reason": evidence.degraded_reason,
                "effective_total_slots": quota_result.effective_total_slots,
                "total_allocated_slots": quota_result.total_allocated_slots,
                "conservation_verified": quota_result.conservation_verified,
                "district_allocations": [
                    {
                        "district_code": item.district_code,
                        "allocated_slots": item.allocated_slots,
                        "actual_selected_slots": item.actual_selected_slots,
                        "remainder": item.remainder,
                    }
                    for item in quota_result.district_allocations
                ],
                "selected_courts": list(evidence.top_courts),
                "evidence_id": evidence.evidence_id,
                "attribution": evidence.attribution.to_dict(),
                "propagated_hashes": {
                    "court_policy_versions": policy.config_hash,
                    "venue_diversity_window": self.diversity_service.active_config_hash,
                    "prime_slot_urgency": self.urgency_service.active_config_hash,
                    "court_rank_evidence": self.evidence_service.active_config_hash,
                },
                "export_snapshot": export_meta,
            }

    def deploy_policy(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Deploy a policy revision under optimistic lock and return propagated hashes."""
        with self._lock:
            expected_revision = int(payload["expected_revision"])
            operator = str(payload.get("operator", "ops"))
            updates = dict(payload.get("updates", payload))
            updates.pop("expected_revision", None)
            updates.pop("operator", None)
            snapshot = self.policy_service.deploy_policy(
                updates=updates,
                expected_revision=expected_revision,
                operator=operator,
            )
            return self._policy_response(snapshot)

    def rollback_policy(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Rollback policy to a previous version under optimistic lock."""
        with self._lock:
            target_version = str(payload["target_version"])
            expected_revision = int(payload["expected_revision"])
            operator = str(payload.get("operator", "ops"))
            snapshot = self.policy_service.rollback_policy(
                target_version=target_version,
                expected_revision=expected_revision,
                operator=operator,
            )
            return self._policy_response(snapshot)

    def _policy_response(self, snapshot: PolicySnapshot) -> dict[str, Any]:
        return {
            "policy_version": snapshot.policy_version,
            "revision": snapshot.revision,
            "config_hash": snapshot.config_hash,
            "circuit_breaker_open": snapshot.circuit_breaker_open,
            "propagated_hashes": {
                "court_policy_versions": snapshot.config_hash,
                "venue_diversity_window": self.diversity_service.active_config_hash,
                "prime_slot_urgency": self.urgency_service.active_config_hash,
                "court_rank_evidence": self.evidence_service.active_config_hash,
            },
        }


class CourtHttpRequestHandler(BaseHTTPRequestHandler):
    """HTTP JSON handler delegating requests to shared CourtRankingEngine."""

    engine: CourtRankingEngine

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, status_code: int, payload: Mapping[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON request body must be an object")
        return parsed

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/healthz":
            policy = self.engine.active_policy()
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "policy_version": policy.policy_version,
                    "revision": policy.revision,
                    "config_hash": policy.config_hash,
                    "journal_mode": self.engine.db.journal_mode(),
                },
            )
            return

        if parsed.path == "/routes":
            self._send_json(HTTPStatus.OK, {"routes": list(REGISTERED_ROUTES)})
            return

        if parsed.path == "/api/v1/court/evidence/recent":
            params = parse_qs(parsed.query)
            limit = int(params.get("limit", ["20"])[0])
            records = self.engine.evidence_service.list_recent(limit=limit)
            self._send_json(
                HTTPStatus.OK,
                {
                    "count": len(records),
                    "active_config_hash": self.engine.evidence_service.active_config_hash,
                    "records": records,
                },
            )
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"route not found: {parsed.path}"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"invalid json body: {exc}"})
            return

        try:
            if parsed.path == "/api/v1/court/rerank":
                result = self.engine.rerank(body)
                self._send_json(HTTPStatus.OK, result)
                return

            if parsed.path == "/api/v1/court/policy/deploy":
                if "expected_revision" not in body:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "expected_revision is required"})
                    return
                result = self.engine.deploy_policy(body)
                self._send_json(HTTPStatus.OK, result)
                return

            if parsed.path == "/api/v1/court/policy/rollback":
                if "expected_revision" not in body or "target_version" not in body:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "target_version and expected_revision are required"},
                    )
                    return
                result = self.engine.rollback_policy(body)
                self._send_json(HTTPStatus.OK, result)
                return
        except PolicyRevisionConflictError as exc:
            self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
            return
        except (PolicyValidationError, KeyError, TypeError, ValueError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"route not found: {parsed.path}"})


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: str | Path | None = None,
    config_dir: str | Path | None = None,
) -> ThreadingHTTPServer:
    """Build a ThreadingHTTPServer bound to the given host/port."""
    engine = CourtRankingEngine(db_path=db_path, config_dir=config_dir)

    class BoundHandler(CourtHttpRequestHandler):
        pass

    BoundHandler.engine = engine
    return ThreadingHTTPServer((host, port), BoundHandler)


def main(argv: list[str] | None = None) -> int:
    """Run HTTP API server from command line."""
    parser = argparse.ArgumentParser(description="Badminton court ranking HTTP server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db-path", default=None)
    parser.add_argument("--config-dir", default=None)
    args = parser.parse_args(argv)

    server = create_server(
        host=args.host,
        port=args.port,
        db_path=args.db_path,
        config_dir=args.config_dir,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

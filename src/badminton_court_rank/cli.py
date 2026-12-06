"""CLI entry point supporting demo, degraded, rerank, and deploy-policy subcommands."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any

from .core import load_json_file
from .server import CourtRankingEngine


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _default_sample_path(filename: str) -> Path:
    candidate = _repo_root() / "sample_data" / filename
    if candidate.is_file():
        return candidate
    return Path("sample_data") / filename


def run_demo(db_path: str | Path | None = None) -> dict[str, Any]:
    """Execute standard prime-evening court ranking demonstration on sample fixtures."""
    venues = load_json_file(_default_sample_path("badminton_venues.json"))
    requests = load_json_file(_default_sample_path("evening_slot_requests.json"))
    primary_req = dict(requests[0])
    primary_req["candidates"] = venues

    with tempfile.TemporaryDirectory() as tmp_dir:
        resolved_db = Path(db_path) if db_path else Path(tmp_dir) / "demo_rank.db"
        engine = CourtRankingEngine(db_path=resolved_db)
        result = engine.rerank(primary_req)
        return {
            "mode": "demo",
            "result": result,
        }


def run_degraded(db_path: str | Path | None = None) -> dict[str, Any]:
    """Execute degraded edge-case scenarios (empty candidates, dirty fields, OOD, 22:00 boundary)."""
    dirty_cases = load_json_file(_default_sample_path("dirty_court_edge_cases.json"))
    empty_req = dict(dirty_cases["empty_candidates_case"])
    ood_req = dict(dirty_cases["dirty_and_ood_candidates_case"])

    with tempfile.TemporaryDirectory() as tmp_dir:
        resolved_db = Path(db_path) if db_path else Path(tmp_dir) / "degraded_rank.db"
        engine = CourtRankingEngine(db_path=resolved_db)
        empty_res = engine.rerank(empty_req)
        ood_res = engine.rerank(ood_req)
        return {
            "mode": "degraded",
            "empty_candidates_result": empty_res,
            "dirty_ood_result": ood_res,
        }


def run_rerank(
    venues_path: str | Path,
    requests_path: str | Path,
    top_k: int | None = None,
    db_path: str | Path | None = None,
    export_evidence: str | Path | None = None,
    query_time_hhmm: str | None = None,
    query_district: str | None = None,
    max_distance_km: float | None = None,
) -> dict[str, Any]:
    """Run ranking over caller-specified venue & request JSON files."""
    venues = load_json_file(venues_path)
    requests = load_json_file(requests_path)
    req_obj = dict(requests[0] if isinstance(requests, list) else requests)
    req_obj["candidates"] = venues
    if top_k is not None:
        req_obj["top_k"] = top_k
    if query_time_hhmm is not None:
        req_obj["query_time_hhmm"] = query_time_hhmm
    if query_district is not None:
        req_obj["query_district"] = query_district
    if max_distance_km is not None:
        req_obj["max_distance_km"] = max_distance_km

    with tempfile.TemporaryDirectory() as tmp_dir:
        resolved_db = Path(db_path) if db_path else Path(tmp_dir) / "cli_rank.db"
        engine = CourtRankingEngine(db_path=resolved_db)
        return engine.rerank(req_obj, export_path=export_evidence)


def run_deploy_policy(
    version: str,
    expected_revision: int | None,
    district_window: int | None,
    brand_window: int | None,
    prime_boost: float | None,
    circuit_breaker: str | None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Publish a policy revision in SQLite WAL store and display propagated hashes."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        resolved_db = Path(db_path) if db_path else Path(tmp_dir) / "policy_cli.db"
        engine = CourtRankingEngine(db_path=resolved_db)
        active = engine.active_policy()
        rev = active.revision if expected_revision is None else expected_revision

        updates: dict[str, Any] = {"policy_version": version}
        if district_window is not None:
            updates["district_window_size"] = district_window
        if brand_window is not None:
            updates["brand_window_size"] = brand_window
        if prime_boost is not None:
            updates["prime_urgency_boost"] = prime_boost
        if circuit_breaker is not None:
            updates["circuit_breaker_open"] = circuit_breaker.lower() == "open"

        deployed = engine.deploy_policy(
            {
                "expected_revision": rev,
                "operator": "cli",
                "updates": updates,
            }
        )
        return {
            "mode": "deploy-policy",
            "previous_revision": active.revision,
            "deployed": deployed,
        }


def build_parser() -> argparse.ArgumentParser:
    """Construct CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="badminton_court_rank.cli",
        description="Badminton court fine ranking and diversity-urgency CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    demo_p = sub.add_parser("demo", help="Run standard prime-evening ranking demo")
    demo_p.add_argument("--db-path", default=None)

    deg_p = sub.add_parser("degraded", help="Run empty/dirty/OOD degraded edge cases")
    deg_p.add_argument("--db-path", default=None)

    rerank_p = sub.add_parser("rerank", help="Rerank courts from JSON fixtures")
    rerank_p.add_argument("--venues", default=str(_default_sample_path("badminton_venues.json")))
    rerank_p.add_argument("--requests", default=str(_default_sample_path("evening_slot_requests.json")))
    rerank_p.add_argument("--top-k", type=int, default=None)
    rerank_p.add_argument("--db-path", default=None)
    rerank_p.add_argument("--export-evidence", default=None)
    rerank_p.add_argument("--query-time", dest="query_time_hhmm", default=None,
                          help="Override request query instant, e.g. 19:10")
    rerank_p.add_argument("--query-district", dest="query_district", default=None,
                          help="Override player anchor district for quota rebasing")
    rerank_p.add_argument("--max-distance", dest="max_distance_km", type=float, default=None,
                          help="Override commuting distance limit in km")

    deploy_p = sub.add_parser("deploy-policy", help="Deploy new rerank policy revision")
    deploy_p.add_argument("--version", required=True)
    deploy_p.add_argument("--expected-revision", type=int, default=None)
    deploy_p.add_argument("--district-window", type=int, default=None)
    deploy_p.add_argument("--brand-window", type=int, default=None)
    deploy_p.add_argument("--prime-boost", type=float, default=None)
    deploy_p.add_argument("--circuit-breaker", choices=["open", "closed"], default=None)
    deploy_p.add_argument("--db-path", default=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning 0 on success."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "demo":
        output = run_demo(db_path=args.db_path)
    elif args.command == "degraded":
        output = run_degraded(db_path=args.db_path)
    elif args.command == "rerank":
        output = run_rerank(
            venues_path=args.venues,
            requests_path=args.requests,
            top_k=args.top_k,
            db_path=args.db_path,
            export_evidence=args.export_evidence,
            query_time_hhmm=args.query_time_hhmm,
            query_district=args.query_district,
            max_distance_km=args.max_distance_km,
        )
    elif args.command == "deploy-policy":
        output = run_deploy_policy(
            version=args.version,
            expected_revision=args.expected_revision,
            district_window=args.district_window,
            brand_window=args.brand_window,
            prime_boost=args.prime_boost,
            circuit_breaker=args.circuit_breaker,
            db_path=args.db_path,
        )
    else:
        parser.error(f"unknown command: {args.command}")
        return 2

    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

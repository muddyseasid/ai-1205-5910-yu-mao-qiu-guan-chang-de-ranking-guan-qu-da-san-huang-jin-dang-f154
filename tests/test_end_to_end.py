"""End-to-end integration tests for 7-module pipeline, CLI, and live HTTP server."""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from badminton_court_rank.cli import run_degraded, run_demo, run_deploy_policy, run_rerank
from badminton_court_rank.core import load_json_file
from badminton_court_rank.server import CourtRankingEngine, create_server

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestEndToEndCourtRanking(unittest.TestCase):
    """Integration tests covering full workflow, hash broadcast, CLI, and HTTP API."""

    def test_full_pipeline_and_config_hash_propagation_across_modules(self) -> None:
        """Deploying and rolling back policy propagates config_hash across M3, M4, and M7."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "e2e.db"
            engine = CourtRankingEngine(db_path=db_path)
            init_hash = engine.active_policy().config_hash

            venues = load_json_file(REPO_ROOT / "sample_data" / "badminton_venues.json")
            res1 = engine.rerank(
                {"request_id": "E2E-1", "player_id": "PLY-1", "top_k": 6, "candidates": venues},
                export_path=Path(tmp_dir) / "evidence_snap.json",
            )
            self.assertTrue(res1["conservation_verified"])
            self.assertEqual(res1["total_allocated_slots"], 6)
            self.assertEqual(set(res1["propagated_hashes"].values()), {init_hash})

            deployed = engine.deploy_policy(
                {
                    "expected_revision": 1,
                    "updates": {"policy_version": "v2.0.0", "district_window_size": 4, "prime_urgency_boost": 0.25},
                }
            )
            new_hash = deployed["config_hash"]
            self.assertNotEqual(new_hash, init_hash)
            self.assertEqual(deployed["propagated_hashes"]["venue_diversity_window"], new_hash)
            self.assertEqual(deployed["propagated_hashes"]["prime_slot_urgency"], new_hash)
            self.assertEqual(deployed["propagated_hashes"]["court_rank_evidence"], new_hash)

            rolled = engine.rollback_policy({"target_version": "v1.0.0", "expected_revision": 2})
            rb_hash = rolled["config_hash"]
            self.assertEqual(rolled["propagated_hashes"]["venue_diversity_window"], rb_hash)
            self.assertEqual(rolled["propagated_hashes"]["prime_slot_urgency"], rb_hash)
            self.assertEqual(rolled["propagated_hashes"]["court_rank_evidence"], rb_hash)

    def test_cli_demo_returns_valid_ranked_court_payload(self) -> None:
        """CLI demo executes cleanly and produces conserved top-k court rankings."""
        out = run_demo()
        self.assertEqual(out["mode"], "demo")
        res = out["result"]
        self.assertFalse(res["empty_guard_triggered"])
        self.assertTrue(res["conservation_verified"])
        self.assertEqual(len(res["selected_courts"]), res["effective_total_slots"])

    def test_cli_degraded_handles_empty_dirty_ood_and_boundary_slots(self) -> None:
        """CLI degraded validates  empty guard,  OOD rejection, and  [18:00, 22:00)."""
        out = run_degraded()
        self.assertEqual(out["mode"], "degraded")
        empty_res = out["empty_candidates_result"]
        self.assertTrue(empty_res["empty_guard_triggered"])
        self.assertEqual(empty_res["effective_total_slots"], 0)

        ood_res = out["dirty_ood_result"]
        self.assertTrue(ood_res["degraded_mode"])
        self.assertEqual(ood_res["attribution"]["ood_rejected_count"], 1)
        by_id = {c["court_id"]: c for c in ood_res["selected_courts"]}
        self.assertTrue(by_id["CT-OOD-901"]["is_ood"])
        self.assertTrue(by_id["CT-OOD-901"]["is_prime_window"])   # 18:00 inside [18:00, 22:00)
        self.assertFalse(by_id["CT-NAN-902"]["is_prime_window"])  # 22:00 outside [18:00, 22:00)

    def test_cli_rerank_and_deploy_policy_commands(self) -> None:
        """CLI rerank exports atomic evidence JSON and deploy-policy updates WAL revision."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            snap = Path(tmp_dir) / "cli_snap.json"
            db_path = Path(tmp_dir) / "cli.db"
            rerank_out = run_rerank(
                venues_path=REPO_ROOT / "sample_data" / "badminton_venues.json",
                requests_path=REPO_ROOT / "sample_data" / "evening_slot_requests.json",
                top_k=5,
                db_path=db_path,
                export_evidence=snap,
            )
            self.assertTrue(snap.is_file())
            self.assertEqual(rerank_out["effective_total_slots"], 5)

            deploy_out = run_deploy_policy(
                version="v3.1.0",
                expected_revision=1,
                district_window=4,
                brand_window=3,
                prime_boost=0.22,
                circuit_breaker="closed",
                db_path=db_path,
            )
            self.assertEqual(deploy_out["deployed"]["revision"], 2)

    def test_live_http_server_routes_rerank_policy_conflict_and_evidence(self) -> None:
        """Live ThreadingHTTPServer on port 0 serves /healthz, /routes, rerank, deploy 409, and evidence."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            server = create_server(host="127.0.0.1", port=0, db_path=Path(tmp_dir) / "http.db")
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base_url = f"http://127.0.0.1:{port}"
            try:
                with urllib.request.urlopen(f"{base_url}/healthz", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    health = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(health["journal_mode"], "wal")

                with urllib.request.urlopen(f"{base_url}/routes", timeout=5) as resp:
                    routes = json.loads(resp.read().decode("utf-8"))["routes"]
                    self.assertGreaterEqual(len(routes), 6)

                venues = load_json_file(REPO_ROOT / "sample_data" / "badminton_venues.json")
                req_body = json.dumps(
                    {"request_id": "HTTP-1", "player_id": "PLY-HTTP", "top_k": 5, "candidates": venues}
                ).encode("utf-8")
                http_req = urllib.request.Request(
                    f"{base_url}/api/v1/court/rerank",
                    data=req_body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(http_req, timeout=5) as resp:
                    reranked = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(reranked["effective_total_slots"], 5)

                deploy_body = json.dumps(
                    {"expected_revision": 1, "updates": {"policy_version": "v2.5.0", "district_window_size": 4}}
                ).encode("utf-8")
                deploy_req = urllib.request.Request(
                    f"{base_url}/api/v1/court/policy/deploy",
                    data=deploy_body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(deploy_req, timeout=5) as resp:
                    dep_json = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(dep_json["revision"], 2)

                # Stale revision -> HTTP 409 Conflict
                stale_req = urllib.request.Request(
                    f"{base_url}/api/v1/court/policy/deploy",
                    data=deploy_body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(stale_req, timeout=5)
                self.assertEqual(ctx.exception.code, 409)

                with urllib.request.urlopen(f"{base_url}/api/v1/court/evidence/recent?limit=5", timeout=5) as resp:
                    ev_json = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(ev_json["count"], 1)
                    self.assertEqual(ev_json["active_config_hash"], dep_json["config_hash"])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_live_http_server_rollback_endpoint_restores_policy(self) -> None:
        """HTTP rollback endpoint restores prior policy parameters and updates recent evidence hash."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            server = create_server(host="127.0.0.1", port=0, db_path=Path(tmp_dir) / "http_rb.db")
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base_url = f"http://127.0.0.1:{port}"
            try:
                dep_req = urllib.request.Request(
                    f"{base_url}/api/v1/court/policy/deploy",
                    data=json.dumps({"expected_revision": 1, "updates": {"policy_version": "v2.0.0"}}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(dep_req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)

                rb_req = urllib.request.Request(
                    f"{base_url}/api/v1/court/policy/rollback",
                    data=json.dumps({"target_version": "v1.0.0", "expected_revision": 2}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(rb_req, timeout=5) as resp:
                    rb_json = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(rb_json["revision"], 3)
                    self.assertEqual(
                        rb_json["propagated_hashes"]["court_rank_evidence"],
                        rb_json["config_hash"],
                    )
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()

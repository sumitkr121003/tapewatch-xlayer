from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import requests
import uvicorn

from tapewatch.engine import CPU, canonical_hash
from tapewatch.server import create_app
from tapewatch.storage import Store


class ServerApiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp_dir.name) / "test_server.sqlite3"
        cls.store = Store(cls.db_path)

        # Seed sample circuit
        ref = cls.store.register(196, CPU, 5)
        demo_path = Path(__file__).parent.parent / "evidence" / "demo_result.json"
        baseline = json.loads(demo_path.read_text(encoding="utf-8"))["baseline"]
        snap_id = cls.store.save_snapshot(ref, baseline)
        cls.store.save_check(ref, snap_id, "Baseline", {"test_results": baseline["test_results"]})

        # Start background uvicorn server on port 8009
        cls.port = 8009
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.app = create_app(cls.db_path)
        config = uvicorn.Config(cls.app, host="127.0.0.1", port=cls.port, log_level="error")
        cls.server = uvicorn.Server(config)
        cls.server_thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.server_thread.start()

        # Wait for server to be responsive
        max_wait = 5.0
        start = time.time()
        while time.time() - start < max_wait:
            try:
                r = requests.get(f"{cls.base_url}/api/stats", timeout=1)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.store.close()
        cls.tmp_dir.cleanup()

    def test_get_stats_accurate(self):
        res = requests.get(f"{self.base_url}/api/stats")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["total_circuits"], 1)
        self.assertEqual(data["total_snapshots"], 1)
        self.assertEqual(data["healthy_circuits"], 1)
        self.assertEqual(data["total_alerts"], 0)

    def test_list_and_get_circuits(self):
        res = requests.get(f"{self.base_url}/api/circuits")
        self.assertEqual(res.status_code, 200)
        circuits = res.json()
        self.assertEqual(len(circuits), 1)
        self.assertEqual(circuits[0]["circuit_id"], 5)
        self.assertEqual(circuits[0]["health"], "Healthy")

        # Get details
        res_detail = requests.get(f"{self.base_url}/api/circuits/1")
        self.assertEqual(res_detail.status_code, 200)
        detail = res_detail.json()
        self.assertEqual(detail["circuit_id"], 5)
        self.assertEqual(detail["health"], "Healthy")
        self.assertIn("latest_snapshot", detail)
        self.assertEqual(len(detail["latest_snapshot"]["dependencies"]), 3)

    def test_static_index_html_served(self):
        res = requests.get(f"{self.base_url}/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("TAPEWATCH", res.text)
        self.assertIn("Overview", res.text)
        self.assertIn("Dependency Explorer", res.text)

    def test_monitoring_api_validates_interval_and_persists_pause_resume(self):
        invalid = requests.patch(f"{self.base_url}/api/circuits/1/monitoring", json={"interval_minutes": 4})
        self.assertEqual(invalid.status_code, 422)
        valid = requests.patch(f"{self.base_url}/api/circuits/1/monitoring", json={"interval_minutes": 5})
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(valid.json()["interval_minutes"], 5)
        paused = requests.patch(f"{self.base_url}/api/circuits/1/monitoring", json={"enabled": False})
        self.assertEqual(paused.status_code, 200)
        self.assertFalse(paused.json()["enabled"])
        self.assertIsNone(paused.json()["next_check_at"])
        resumed = requests.patch(f"{self.base_url}/api/circuits/1/monitoring", json={"enabled": True})
        self.assertEqual(resumed.status_code, 200)
        self.assertTrue(resumed.json()["enabled"])
        self.assertIsNotNone(resumed.json()["next_check_at"])

    def test_checks_and_alerts_endpoints(self):
        res_checks = requests.get(f"{self.base_url}/api/checks")
        self.assertEqual(res_checks.status_code, 200)
        checks = res_checks.json()
        self.assertEqual(len(checks), 1)
        self.assertEqual(checks[0]["status"], "Baseline")

        res_alerts = requests.get(f"{self.base_url}/api/alerts")
        self.assertEqual(res_alerts.status_code, 200)
        alerts = res_alerts.json()
        self.assertEqual(len(alerts), 0)

    def test_rpc_failure_never_creates_change_alert_via_api(self):
        # Trigger recheck using an invalid/unreachable RPC endpoint to test error isolation
        res = requests.post(
            f"{self.base_url}/api/circuits/1/recheck",
            json={"rpc_url": "http://127.0.0.1:19999/nonexistent"},
        )
        self.assertEqual(res.status_code, 502)
        data = res.json()
        self.assertEqual(data["classification"], "Unable to verify")
        self.assertFalse(data["success"])

        # Crucial check: verify that alerts table count is STILL 0!
        res_alerts = requests.get(f"{self.base_url}/api/alerts")
        self.assertEqual(res_alerts.status_code, 200)
        self.assertEqual(len(res_alerts.json()), 0, "RPC failure must never create change alerts!")

    def test_manual_recheck_still_saves_a_successful_comparison(self):
        baseline = json.loads((Path(__file__).parent.parent / "evidence" / "demo_result.json").read_text(encoding="utf-8"))["baseline"]
        paused = requests.patch(f"{self.base_url}/api/circuits/1/monitoring", json={"enabled": False})
        self.assertEqual(paused.status_code, 200)
        try:
            with patch("tapewatch.server.make_snapshot", return_value=baseline):
                response = requests.post(f"{self.base_url}/api/circuits/1/recheck", json={})
        finally:
            requests.patch(f"{self.base_url}/api/circuits/1/monitoring", json={"enabled": True})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "No change")
        self.assertEqual(self.store.latest_check(1)["status"], "No change")

    def test_demo_endpoint_maps_comparison_health(self):
        baseline = json.loads((Path(__file__).parent.parent / "evidence" / "demo_result.json").read_text(encoding="utf-8"))["baseline"]
        class FakeRpc:
            raw = []
            def __init__(self, *_args, **_kwargs): pass
            def checked_chain(self): return 196
        with patch("tapewatch.server.RpcClient", FakeRpc), patch("tapewatch.server.make_snapshot", return_value=baseline):
            response = requests.post(f"{self.base_url}/api/demo/run-e2e")
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["comparison"]["status"], "No change")
        self.assertEqual(result["health"], "Healthy")
        snapshot_ids = (result["baseline_snapshot_id"], result["second_snapshot_id"])
        placeholders = ",".join("?" for _ in snapshot_ids)
        self.store.db.execute(f"DELETE FROM alerts WHERE check_ref IN (SELECT id FROM checks WHERE snapshot_ref IN ({placeholders}))", snapshot_ids)
        self.store.db.execute(f"DELETE FROM checks WHERE snapshot_ref IN ({placeholders})", snapshot_ids)
        self.store.db.execute(f"DELETE FROM snapshots WHERE id IN ({placeholders})", snapshot_ids)
        self.store.db.commit()


if __name__ == "__main__":
    unittest.main()

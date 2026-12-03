from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tapewatch.engine import (
    RpcError,
    compare_snapshots,
    dependency_closure_hash,
)
from tapewatch.storage import Store

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class PositiveChangeDetectionValidationTests(unittest.TestCase):
    def setUp(self):
        self.baseline_fixture = json.loads(
            (FIXTURES_DIR / "baseline_circuit5_snapshot.json").read_text(encoding="utf-8")
        )
        self.assertFalse(
            self.baseline_fixture.get("_fixture_info", {}).get("is_synthetic"),
            "Baseline fixture must reflect actual on-chain evidence",
        )

    def test_1_parent_netlist_changes(self):
        """Test 1: Parent netlist changes must be detected as direct circuit change with clear explanation."""
        fixture = json.loads(
            (FIXTURES_DIR / "parent_netlist_change.json").read_text(encoding="utf-8")
        )
        self.assertTrue(fixture["_fixture_info"]["is_synthetic"])

        result = compare_snapshots(self.baseline_fixture, fixture)
        self.assertEqual(result["status"], "Circuit changed")
        self.assertTrue(result["has_direct_circuit_change"])

        netlist_changes = [c for c in result["changes"] if c["field"] == "netlist_hash"]
        self.assertEqual(len(netlist_changes), 1)
        self.assertIn("Parent netlist hash changed from", netlist_changes[0]["explanation"])
        self.assertEqual(netlist_changes[0]["before"], self.baseline_fixture["netlist_hash"])
        self.assertEqual(netlist_changes[0]["after"], fixture["netlist_hash"])

    def test_2_child_ref_dependency_changes(self):
        """Test 2: Child REF dependency changes without parent netlist change must be detected as Dependency changed."""
        fixture = json.loads(
            (FIXTURES_DIR / "child_dependency_change.json").read_text(encoding="utf-8")
        )
        self.assertTrue(fixture["_fixture_info"]["is_synthetic"])

        result = compare_snapshots(self.baseline_fixture, fixture)
        self.assertEqual(result["status"], "Dependency changed")
        self.assertFalse(result["has_direct_circuit_change"])
        self.assertTrue(result["has_dep_change"])

        dep_changes = [c for c in result["changes"] if c["field"] == "dependencies"]
        self.assertEqual(len(dep_changes), 1)
        dep_change = dep_changes[0]
        self.assertIn("Child 0xb04eb79d1a5eecaabaaff7b77d7c27578ee693ff:2 modified", dep_change["explanation"])
        self.assertTrue(any(m["key"] == "0xb04eb79d1a5eecaabaaff7b77d7c27578ee693ff:2" for m in dep_change["details"]["modified"]))

    def test_3_dependency_addition_and_removal(self):
        """Test 3: Dependency addition and removal are explicitly detected and reported."""
        # Addition
        add_fixture = json.loads(
            (FIXTURES_DIR / "dependency_addition.json").read_text(encoding="utf-8")
        )
        add_res = compare_snapshots(self.baseline_fixture, add_fixture)
        self.assertEqual(add_res["status"], "Dependency changed")
        add_dep_change = [c for c in add_res["changes"] if c["field"] == "dependencies"][0]
        self.assertIn("Added dependencies: 0xb04eb79d1a5eecaabaaff7b77d7c27578ee693ff:4", add_dep_change["explanation"])
        self.assertIn("0xb04eb79d1a5eecaabaaff7b77d7c27578ee693ff:4", add_dep_change["details"]["added"])

        # Removal
        rem_fixture = json.loads(
            (FIXTURES_DIR / "dependency_removal.json").read_text(encoding="utf-8")
        )
        rem_res = compare_snapshots(self.baseline_fixture, rem_fixture)
        self.assertEqual(rem_res["status"], "Dependency changed")
        rem_dep_change = [c for c in rem_res["changes"] if c["field"] == "dependencies"][0]
        self.assertIn("Removed dependencies: 0xb04eb79d1a5eecaabaaff7b77d7c27578ee693ff:3", rem_dep_change["explanation"])
        self.assertIn("0xb04eb79d1a5eecaabaaff7b77d7c27578ee693ff:3", rem_dep_change["details"]["removed"])

    def test_4_circuit_metadata_changes(self):
        """Test 4: Circuit metadata changes are flagged as direct circuit change with field diffs."""
        fixture = json.loads(
            (FIXTURES_DIR / "circuit_metadata_change.json").read_text(encoding="utf-8")
        )
        result = compare_snapshots(self.baseline_fixture, fixture)
        self.assertEqual(result["status"], "Circuit changed")
        self.assertTrue(result["has_direct_circuit_change"])

        meta_changes = [c for c in result["changes"] if c["field"] == "metadata"]
        self.assertEqual(len(meta_changes), 1)
        self.assertIn("gateCount changed from 6 to 8", meta_changes[0]["explanation"])

    def test_5_rpc_failure_never_creates_change_alerts(self):
        """Test 5: RPC failures must record error in rpc_errors and NEVER create change alerts in alerts table."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "test.sqlite3"
            store = Store(db_path)
            ref = store.register(196, "0xb04eb79d1a5eecaabaaff7b77d7c27578ee693ff", 5)

            # Baseline check saved
            snap_id = store.save_snapshot(ref, self.baseline_fixture)
            store.save_check(ref, snap_id, "No change", {"status": "No change", "changes": []})

            # Simulate RPC network failure during subsequent recheck
            simulated_error = RpcError("Transport failure for eth_call: Connection reset by peer")
            raw_log = [{"endpoint": "https://rpc.xlayer.tech", "error": str(simulated_error)}]
            store.save_rpc_error(ref, simulated_error, raw_log)

            # Query database directly
            cur = store.db.cursor()
            cur.execute("SELECT COUNT(*) FROM alerts")
            alert_count = cur.fetchone()[0]
            self.assertEqual(alert_count, 0, "RPC failures must never create change alerts!")

            cur.execute("SELECT error FROM rpc_errors WHERE circuit_ref=?", (ref,))
            saved_error = cur.fetchone()[0]
            self.assertIn("Transport failure", saved_error)

            store.close()

    def test_6_block_changes_without_circuit_changes_produce_no_false_positives(self):
        """Test 6: Advancing block number and hash alone must NOT produce false positive alerts."""
        fixture = json.loads(
            (FIXTURES_DIR / "block_advance_no_change.json").read_text(encoding="utf-8")
        )
        self.assertNotEqual(fixture["block"]["number"], self.baseline_fixture["block"]["number"])
        self.assertNotEqual(fixture["block"]["hash"], self.baseline_fixture["block"]["hash"])

        result = compare_snapshots(self.baseline_fixture, fixture)
        self.assertEqual(result["status"], "No change")
        self.assertEqual(len(result["changes"]), 0)
        self.assertFalse(result["has_direct_circuit_change"])
        self.assertFalse(result["has_dep_change"])

        # Also verify database persistence does not create an alert
        with tempfile.TemporaryDirectory() as tmp_dir:
            store = Store(Path(tmp_dir) / "test.sqlite3")
            ref = store.register(196, "0xb04eb79d1a5eecaabaaff7b77d7c27578ee693ff", 5)
            snap_id = store.save_snapshot(ref, fixture)
            store.save_check(ref, snap_id, result["status"], result)

            cur = store.db.cursor()
            cur.execute("SELECT COUNT(*) FROM alerts")
            alert_count = cur.fetchone()[0]
            self.assertEqual(alert_count, 0, "Block advance alone must not trigger change alerts")
            store.close()


if __name__ == "__main__":
    unittest.main()

import json
import os
import unittest
from pathlib import Path

from tapewatch.engine import CPU, RPC_DEFAULT, RpcClient, compare_snapshots, make_snapshot
from tapewatch.cli import XOR_VECTORS


@unittest.skipUnless(os.environ.get("TAPEWATCH_LIVE") == "1", "set TAPEWATCH_LIVE=1 to run official RPC integration")
class LiveXLayerIntegrationTests(unittest.TestCase):
    def test_circuit5_baseline_dependency_closure_and_stable_recheck(self):
        first_rpc = RpcClient(os.environ.get("TAPEWATCH_RPC", RPC_DEFAULT))
        baseline = make_snapshot(first_rpc, CPU, 5, XOR_VECTORS)
        self.assertEqual(baseline["chain_id"], 196)
        self.assertEqual(baseline["metadata"], {"nIn": 2, "nOut": 1, "nState": 0, "gateCount": 6})
        self.assertEqual([edge["circuit_id"] for edge in baseline["dependencies"]], [2, 3, 1])
        self.assertEqual(len(baseline["dependency_graph"]), 4)
        self.assertEqual(baseline["expanded_gate_count"], 6)
        self.assertTrue(all(row["matches"] for row in baseline["test_results"]))

        second_rpc = RpcClient(os.environ.get("TAPEWATCH_RPC", RPC_DEFAULT))
        repeated = make_snapshot(second_rpc, CPU, 5, XOR_VECTORS, block=baseline["block"])
        self.assertEqual(compare_snapshots(baseline, repeated)["status"], "No change")
        evidence = Path("evidence")
        evidence.mkdir(exist_ok=True)
        (evidence / "live_integration_baseline_raw.json").write_text(json.dumps(first_rpc.raw, indent=2), encoding="utf-8")
        (evidence / "live_integration_recheck_raw.json").write_text(json.dumps(second_rpc.raw, indent=2), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()

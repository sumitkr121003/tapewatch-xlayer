import unittest

from tapewatch.engine import (DecodeError, RpcClient, RpcError, canonical_hash, compare_snapshots,
                              decode_bytes, decode_netlist, decode_uints, dependency_closure_hash, word)


class EngineTests(unittest.TestCase):
    def test_uint_word_encoder(self):
        self.assertEqual(len(word(5)), 32)
        self.assertEqual(word(5), b"\0" * 31 + b"\x05")
        self.assertEqual(word(0), b"\0" * 32)
        self.assertEqual(int.from_bytes(word(275), "big"), 275)
        self.assertEqual(word("0x05"), word(5))

    def test_decode_circuit_info_and_dynamic_bytes(self):
        encoded_uints = "0x" + (2).to_bytes(32, "big").hex() + (1).to_bytes(32, "big").hex() + (0).to_bytes(32, "big").hex() + (6).to_bytes(32, "big").hex()
        self.assertEqual(decode_uints(encoded_uints, 4), [2, 1, 0, 6])
        payload = b"xyz"
        encoded = (32).to_bytes(32, "big") + len(payload).to_bytes(32, "big") + payload + b"\0" * 29
        self.assertEqual(decode_bytes("0x" + encoded.hex()), payload)

    def test_reject_malformed_abi(self):
        with self.assertRaises(DecodeError):
            decode_uints("0x01", 1)
        with self.assertRaises(DecodeError):
            decode_bytes("0x" + (64).to_bytes(32, "big").hex() + "00" * 32)

    def test_decode_verified_ref_netlist(self):
        net = bytes.fromhex("02b04eb79d1a5eecaabaaff7b77d7c27578ee693ff0000000000000002020100000200000302b04eb79d1a5eecaabaaff7b77d7c27578ee693ff0000000000000003020100000200000302b04eb79d1a5eecaabaaff7b77d7c27578ee693ff00000000000000010201000004000005")
        records = decode_netlist(net, 2)
        self.assertEqual([(r["type"], r["circuit_id"], r["inputs"]) for r in records],
                         [("REF", 2, [2, 3]), ("REF", 3, [2, 3]), ("REF", 1, [4, 5])])

    def test_reject_truncated_and_unknown_records(self):
        with self.assertRaises(DecodeError):
            decode_netlist(b"\x00\x00", 2)
        with self.assertRaises(DecodeError):
            decode_netlist(b"\xff", 0)

    def test_hash_is_deterministic_and_comparison_no_change(self):
        self.assertEqual(canonical_hash({"a": 1, "b": 2}), canonical_hash({"b": 2, "a": 1}))
        snap = {"metadata": {}, "netlist_hash": "x", "dependency_hash": "y", "implementation": {},
                "expanded_gate_count": 6, "test_results": [{"matches": True}], "block": {"number": 1}}
        later = dict(snap, block={"number": 2})
        self.assertEqual(compare_snapshots(snap, later)["status"], "No change")

    def test_dependency_hash_ignores_block_provenance(self):
        edge = {"processor": "0xabc", "circuit_id": 2, "metadata": {"gateCount": 3},
                "netlist_hash": "0x123", "dependency_hash": "0x456", "expanded_gate_count": 3,
                "block": {"number": 100, "hash": "a"}}
        later = dict(edge, block={"number": 200, "hash": "b"})
        self.assertEqual(dependency_closure_hash([edge]), dependency_closure_hash([later]))

    def test_rpc_request_limit_is_checked_before_network(self):
        rpc = RpcClient(max_requests=1)
        rpc.counter = 1
        with self.assertRaises(RpcError):
            rpc.request("eth_chainId", [])


if __name__ == "__main__":
    unittest.main()

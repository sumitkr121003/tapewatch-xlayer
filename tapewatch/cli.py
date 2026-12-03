from __future__ import annotations

import argparse
import json
from pathlib import Path

from .engine import CPU, RPC_DEFAULT, RpcClient, compare_snapshots, make_snapshot, normalize_address
from .storage import Store

XOR_VECTORS = [{"input": f"0x{i:02x}", "expected": f"0x{(i & 1) ^ ((i >> 1) & 1):02x}"} for i in range(4)]


def save_raw(directory: Path, name: str, rpc: RpcClient) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps(rpc.raw, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tapewatch", description="Read-only circuit monitoring")
    parser.add_argument("--db", default="tapewatch.sqlite3")
    parser.add_argument("--rpc", default=RPC_DEFAULT)
    parser.add_argument("--evidence", default="evidence")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="Register and verify the proven Circuit 5 XOR")
    demo.add_argument("--processor", default=CPU)
    demo.add_argument("--circuit", type=int, default=5)
    reg = sub.add_parser("register", help="Capture and persist a baseline")
    reg.add_argument("processor")
    reg.add_argument("circuit", type=int)
    reg.add_argument("vectors", help="JSON file with [{input, expected}, ...]")
    check = sub.add_parser("recheck", help="Capture and compare a registered circuit")
    check.add_argument("id", type=int)
    check.add_argument("--vectors", help="JSON file with [{input, expected}, ...]")
    serve = sub.add_parser("dashboard", aliases=["serve"], help="Launch the TapeWatch web dashboard")
    serve.add_argument("--host", choices=("127.0.0.1", "localhost", "::1"), default="127.0.0.1", help="Loopback-only bind address")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    if args.command in {"dashboard", "serve"}:
        import uvicorn
        from .server import create_app
        app = create_app(db_path=args.db)
        print(f"Starting TapeWatch Dashboard at http://{args.host}:{args.port}")
        uvicorn.run(app, host=args.host, port=args.port)
        return 0

    store = Store(args.db)
    evidence = Path(args.evidence)
    rpc = RpcClient(args.rpc)
    ref: int | None = None
    try:
        if args.command == "demo":
            processor, circuit_id, vectors = normalize_address(args.processor), args.circuit, XOR_VECTORS
            chain_id = rpc.checked_chain()
            ref = store.register(chain_id, processor, circuit_id)
            baseline = make_snapshot(rpc, processor, circuit_id, vectors)
            save_raw(evidence, "demo_baseline_raw_rpc.json", rpc)
            baseline_id = store.save_snapshot(ref, baseline)
            if not all(result["matches"] for result in baseline["test_results"]):
                store.save_check(ref, baseline_id, "Test output mismatch", {"results": baseline["test_results"]})
                raise RuntimeError("One or more baseline test vectors mismatched")
            # Repeat all reads at the same explicit block to exercise stable comparisons.
            second_rpc = RpcClient(args.rpc)
            rpc = second_rpc
            second = make_snapshot(second_rpc, processor, circuit_id, vectors, block=baseline["block"])
            save_raw(evidence, "demo_recheck_raw_rpc.json", second_rpc)
            comparison = compare_snapshots(baseline, second)
            second_id = store.save_snapshot(ref, second)
            store.save_check(ref, second_id, comparison["status"], comparison)
            output = {"registered_id": ref, "baseline_snapshot_id": baseline_id, "second_snapshot_id": second_id,
                      "baseline": baseline, "comparison": comparison}
        elif args.command == "register":
            processor, circuit_id = normalize_address(args.processor), args.circuit
            vectors = json.loads(Path(args.vectors).read_text(encoding="utf-8"))
            chain_id = rpc.checked_chain()
            ref = store.register(chain_id, processor, circuit_id)
            snapshot = make_snapshot(rpc, processor, circuit_id, vectors)
            save_raw(evidence, f"register_{ref}_raw_rpc.json", rpc)
            snapshot_id = store.save_snapshot(ref, snapshot)
            store.save_check(ref, snapshot_id, "Baseline", {"test_results": snapshot["test_results"]})
            output = {"registered_id": ref, "snapshot_id": snapshot_id, "snapshot": snapshot}
        else:
            ref = args.id
            chain_id, processor, circuit_id = store.circuit(ref)
            old = store.latest_snapshot(ref)
            if old is None:
                raise RuntimeError("No baseline snapshot exists; register this circuit first")
            vectors = json.loads(Path(args.vectors).read_text(encoding="utf-8")) if args.vectors else old["test_vectors"]
            new = make_snapshot(rpc, processor, circuit_id, vectors)
            save_raw(evidence, f"recheck_{ref}_{new['block']['number']}_raw_rpc.json", rpc)
            comparison = compare_snapshots(old, new)
            snapshot_id = store.save_snapshot(ref, new)
            store.save_check(ref, snapshot_id, comparison["status"], comparison)
            output = {"registered_id": ref, "snapshot_id": snapshot_id, "snapshot": new, "comparison": comparison}
        print(json.dumps(output, indent=2))
        return 0
    except Exception as exc:
        store.save_rpc_error(ref, exc, rpc.raw)
        save_raw(evidence, "failed_run_raw_rpc.json", rpc)
        print(json.dumps({"error": str(exc), "classification": "Unable to verify", "raw_response_count": len(rpc.raw)}, indent=2))
        return 2
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())

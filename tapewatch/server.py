from __future__ import annotations

import json
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .engine import (
    CPU,
    RPC_DEFAULT,
    RpcClient,
    RpcError,
    VerificationError,
    compare_snapshots,
    make_snapshot,
    normalize_address,
)
from .storage import Store
from .scheduler import MonitoringScheduler

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "tapewatch.sqlite3"
WEB_DIR = Path(__file__).resolve().parent / "web"

XOR_VECTORS = [
    {"input": f"0x{i:02x}", "expected": f"0x{(i & 1) ^ ((i >> 1) & 1):02x}"}
    for i in range(4)
]


class RegisterRequest(BaseModel):
    processor: str = Field(default=CPU, description="Processor contract address")
    circuit_id: int = Field(default=5, description="Circuit ID to monitor")
    test_vectors: list[dict[str, str]] = Field(default_factory=lambda: XOR_VECTORS)
    rpc_url: str = Field(default=RPC_DEFAULT, description="JSON-RPC endpoint")


class RecheckRequest(BaseModel):
    rpc_url: Optional[str] = Field(default=None, description="Optional custom RPC endpoint")
    test_vectors: Optional[list[dict[str, str]]] = Field(
        default=None, description="Optional replacement test vectors"
    )


class MonitoringRequest(BaseModel):
    enabled: Optional[bool] = None
    interval_minutes: Optional[int] = Field(default=None, ge=5, le=10080)


def create_app(db_path: Path | str = DEFAULT_DB) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        scheduler = MonitoringScheduler(db_path)
        stop = asyncio.Event()
        task = asyncio.create_task(scheduler.run_forever(stop))
        app.state.monitoring_scheduler = scheduler
        yield
        stop.set()
        await task

    app = FastAPI(
        title="TapeWatch",
        description="Circuit Integrity & Dependency Monitoring Engine on OKX X Layer",
        version="2.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def get_store() -> Store:
        return Store(db_path)

    @app.get("/api/stats")
    def get_stats():
        store = get_store()
        try:
            return store.get_stats()
        finally:
            store.close()

    @app.get("/api/circuits")
    def list_circuits():
        store = get_store()
        try:
            return store.list_circuits()
        finally:
            store.close()

    @app.get("/api/circuits/{circuit_ref}")
    def get_circuit(circuit_ref: int):
        store = get_store()
        try:
            return store.get_circuit_details(circuit_ref)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Circuit {circuit_ref} not found")
        finally:
            store.close()

    @app.get("/api/circuits/{circuit_ref}/monitoring")
    def get_monitoring(circuit_ref: int):
        store = get_store()
        try:
            return store.get_monitoring(circuit_ref)
        except KeyError:
            raise HTTPException(status_code=404, detail="Circuit not found")
        finally:
            store.close()

    @app.patch("/api/circuits/{circuit_ref}/monitoring")
    def configure_monitoring(circuit_ref: int, req: MonitoringRequest):
        store = get_store()
        try:
            try:
                return store.configure_monitoring(circuit_ref, req.enabled, req.interval_minutes)
            except KeyError:
                raise HTTPException(status_code=404, detail="Circuit not found")
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc))
        finally:
            store.close()

    @app.post("/api/circuits")
    def register_circuit(req: RegisterRequest):
        store = get_store()
        rpc = RpcClient(req.rpc_url)
        try:
            processor = normalize_address(req.processor)
            circuit_id = req.circuit_id
            vectors = req.test_vectors

            chain_id = rpc.checked_chain()
            ref = store.register(chain_id, processor, circuit_id)
            store.configure_monitoring(ref, rpc_url=req.rpc_url)

            snapshot = make_snapshot(rpc, processor, circuit_id, vectors)
            snap_id = store.save_snapshot(ref, snapshot)

            # Check if any test vector mismatched on baseline
            mismatches = [r for r in snapshot.get("test_results", []) if not r.get("matches")]
            if mismatches:
                status = "Test output mismatch"
                details = {"test_results": snapshot["test_results"], "mismatches": mismatches}
            else:
                status = "Baseline"
                details = {"test_results": snapshot["test_results"]}

            store.save_check(ref, snap_id, status, details)

            return {
                "success": True,
                "circuit_ref": ref,
                "snapshot_id": snap_id,
                "status": status,
                "snapshot": snapshot,
            }
        except (RpcError, VerificationError, ValueError) as exc:
            store.save_rpc_error(None, exc, rpc.raw)
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": str(exc),
                    "classification": "Unable to verify",
                    "raw_count": len(rpc.raw),
                },
            )
        finally:
            store.close()

    @app.post("/api/circuits/{circuit_ref}/recheck")
    def recheck_circuit(circuit_ref: int, req: RecheckRequest):
        store = get_store()
        try:
            chain_id, processor, circuit_id = store.circuit(circuit_ref)
        except KeyError:
            store.close()
            raise HTTPException(status_code=404, detail="Circuit not found")

        old_snap = store.latest_snapshot(circuit_ref)
        if old_snap is None:
            store.close()
            raise HTTPException(
                status_code=400,
                detail="Circuit has no baseline snapshot; register baseline first",
            )

        rpc_url = req.rpc_url or RPC_DEFAULT
        attempted_dt = datetime.now(timezone.utc)
        attempted = attempted_dt.isoformat(timespec="seconds")
        token = f"manual:{circuit_ref}:{uuid.uuid4().hex}"
        if not store.claim_manual_check(circuit_ref, token, attempted,
                (attempted_dt + timedelta(seconds=60)).isoformat(timespec="seconds")):
            store.close()
            raise HTTPException(status_code=409, detail="A check is already running for this circuit")
        rpc = RpcClient(rpc_url)
        vectors = req.test_vectors or old_snap.get("test_vectors", XOR_VECTORS)

        try:
            new_snap = make_snapshot(rpc, processor, circuit_id, vectors)
            comparison = compare_snapshots(old_snap, new_snap)

            snap_id, _check_id = store.save_monitoring_result(circuit_ref, comparison["status"], comparison,
                attempted, True, new_snap, claim_token=token)

            # Map status to dashboard health category
            health_map = {
                "No change": "Healthy",
                "Baseline": "Healthy",
                "Circuit changed": "Change detected",
                "Dependency changed": "Change detected",
                "Implementation changed": "Change detected",
                "Test output mismatch": "Test mismatch",
            }
            health = health_map.get(comparison["status"], "Change detected")

            return {
                "success": True,
                "circuit_ref": circuit_ref,
                "snapshot_id": snap_id,
                "status": comparison["status"],
                "health": health,
                "comparison": comparison,
                "snapshot": new_snap,
            }
        except Exception as exc:
            # RPC failure or verification error must NEVER create a change alert!
            store.save_monitoring_result(circuit_ref, "Unable to verify",
                {"classification": "Unable to verify", "error": str(exc)}, attempted,
                False, rpc_error=str(exc), raw=rpc.raw, claim_token=token)
            return JSONResponse(
                status_code=502,
                content={
                    "success": False,
                    "error": str(exc),
                    "classification": "Unable to verify",
                    "status": "Unable to verify",
                    "raw_count": len(rpc.raw),
                },
            )
        finally:
            store.release_circuit_claim(circuit_ref, token)
            store.close()

    @app.get("/api/checks")
    def list_checks(circuit_ref: Optional[int] = Query(None), limit: int = Query(100)):
        store = get_store()
        try:
            return store.list_checks(circuit_ref=circuit_ref, limit=limit)
        finally:
            store.close()

    @app.get("/api/alerts")
    def list_alerts(limit: int = Query(100)):
        store = get_store()
        try:
            return store.list_alerts(limit=limit)
        finally:
            store.close()

    @app.get("/api/alerts/{alert_id}")
    def get_alert(alert_id: int):
        store = get_store()
        try:
            item = store.get_alert(alert_id)
            if not item:
                raise HTTPException(status_code=404, detail="Alert not found")
            return item
        finally:
            store.close()

    @app.post("/api/demo/run-e2e")
    def run_e2e_demo():
        """
        Executes Part C End-to-End demonstration:
        Register Circuit 5 -> Read X Layer -> Resolve circuits 2, 3 and 1 ->
        Save baseline -> Run XOR tests -> Recheck -> Compare snapshots -> Return results.
        """
        store = get_store()
        rpc = RpcClient(RPC_DEFAULT)
        try:
            processor = normalize_address(CPU)
            circuit_id = 5
            vectors = XOR_VECTORS

            # Step 1: Validate chain
            chain_id = rpc.checked_chain()

            # Step 2: Register in SQLite
            ref = store.register(chain_id, processor, circuit_id)

            # Step 3: Capture baseline snapshot (reads netlist, resolves deps 2, 3, 1, runs XOR eval)
            baseline = make_snapshot(rpc, processor, circuit_id, vectors)
            baseline_id = store.save_snapshot(ref, baseline)
            store.save_check(ref, baseline_id, "Baseline", {"test_results": baseline["test_results"]})

            # Step 4: Recheck against current block
            second_rpc = RpcClient(RPC_DEFAULT)
            second = make_snapshot(second_rpc, processor, circuit_id, vectors, block=baseline["block"])
            comparison = compare_snapshots(baseline, second)
            second_id = store.save_snapshot(ref, second)
            store.save_check(ref, second_id, comparison["status"], comparison)
            health_map = {
                "No change": "Healthy",
                "Baseline": "Healthy",
                "Circuit changed": "Change detected",
                "Dependency changed": "Change detected",
                "Implementation changed": "Change detected",
                "Test output mismatch": "Test mismatch",
            }
            health = health_map.get(comparison["status"], "Not checked")

            return {
                "success": True,
                "circuit_ref": ref,
                "baseline_snapshot_id": baseline_id,
                "second_snapshot_id": second_id,
                "block_number": baseline["block"]["number"],
                "block_hash": baseline["block"]["hash"],
                "gate_count": baseline["metadata"]["gateCount"],
                "expanded_gates": baseline["expanded_gate_count"],
                "dependencies_resolved": [d["circuit_id"] for d in baseline["dependencies"]],
                "xor_test_results": baseline["test_results"],
                "comparison": comparison,
                "health": health,
            }
        except Exception as exc:
            store.save_rpc_error(None, exc, rpc.raw)
            return JSONResponse(
                status_code=502,
                content={
                    "success": False,
                    "error": str(exc),
                    "classification": "Unable to verify",
                },
            )
        finally:
            store.close()

    # Mount static assets
    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @app.get("/")
    def index():
        index_file = WEB_DIR / "index.html"
        if index_file.exists():
            return FileResponse(index_file)
        return HTMLResponse("<h1>TapeWatch Web UI</h1><p>Web assets not found.</p>")

    return app


app = create_app()

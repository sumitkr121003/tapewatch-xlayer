"""SQLite-leased recurring circuit monitor."""
from __future__ import annotations

import asyncio
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .engine import RPC_DEFAULT, RpcClient, compare_snapshots, make_snapshot
from .storage import Store, utc_iso


def run_monitor_check(db_path: str | Path, circuit_ref: int, rpc_url: str) -> dict[str, Any]:
    store = Store(db_path)
    rpc = RpcClient(rpc_url, timeout=15, retries=2, max_requests=1000)
    try:
        _chain, processor, circuit_id = store.circuit(circuit_ref)
        old = store.latest_snapshot(circuit_ref)
        if old is None:
            raise RuntimeError("Circuit has no baseline snapshot")
        new = make_snapshot(rpc, processor, circuit_id, old.get("test_vectors", []))
        comparison = compare_snapshots(old, new)
        return {"snapshot": new, "status": comparison["status"], "details": comparison,
                "successful": True, "raw": rpc.raw}
    except Exception as exc:
        return {"status": "Unable to verify", "details": {"classification": "Unable to verify", "error": str(exc)},
                "successful": False, "error": str(exc), "raw": rpc.raw}
    finally:
        store.close()


class MonitoringScheduler:
    def __init__(self, db_path: str | Path, check_runner: Callable[..., dict[str, Any]] = run_monitor_check,
                 poll_seconds: float = 5, lease_seconds: int = 60):
        self.db_path = Path(db_path)
        self.check_runner = check_runner
        self.poll_seconds = poll_seconds
        self.lease_seconds = lease_seconds
        self.owner = uuid.uuid4().hex
        self.active: dict[int, str] = {}
        self._guard = threading.Lock()
        self._closed = False

    def run_due_once(self, now: datetime | None = None) -> int:
        now = now or datetime.now(timezone.utc)
        stamp = utc_iso(now)
        lease_until = utc_iso(now + timedelta(seconds=self.lease_seconds))
        store = Store(self.db_path)
        try:
            if not store.acquire_scheduler_lease(self.owner, stamp, lease_until):
                return 0
            claims = store.claim_due_checks(self.owner, stamp, lease_until)
        finally:
            store.close()
        completed = 0
        for item in claims:
            ref, token = item["circuit_ref"], item["claim_token"]
            with self._guard:
                self.active[ref] = token
            attempted = utc_iso(now)
            result: dict[str, Any]
            try:
                result = self.check_runner(self.db_path, ref, item["rpc_url"])
                successful = bool(result.get("successful", True))
                status = result.get("status", "No change") if successful else "Unable to verify"
                details = result.get("details", {})
                snapshot = result.get("snapshot") if successful else None
                rpc_error = result.get("error") if not successful else None
                raw = result.get("raw", [])
            except Exception as exc:
                successful, status, snapshot = False, "Unable to verify", None
                details, rpc_error, raw = {"classification": "Unable to verify", "error": str(exc)}, str(exc), []
            store = Store(self.db_path)
            try:
                store.save_monitoring_result(ref, status, details, attempted, successful,
                                             snapshot=snapshot, rpc_error=rpc_error, raw=raw,
                                             claim_token=token)
            finally:
                store.close()
                with self._guard:
                    self.active.pop(ref, None)
            completed += 1
        return completed

    async def run_forever(self, stop: asyncio.Event) -> None:
        try:
            while not stop.is_set():
                now = datetime.now(timezone.utc)
                store = Store(self.db_path)
                try:
                    lease_until = utc_iso(now + timedelta(seconds=self.lease_seconds))
                    owned = store.acquire_scheduler_lease(self.owner, utc_iso(now), lease_until)
                    if owned:
                        with self._guard:
                            active = dict(self.active)
                        store.renew_scheduler_lease(self.owner, lease_until, active)
                finally:
                    store.close()
                if owned:
                    work = asyncio.create_task(asyncio.to_thread(self.run_due_once, now))
                    while not work.done():
                        if stop.is_set():
                            # Finish the active bounded RPC work without spinning during shutdown.
                            await asyncio.sleep(min(0.25, self.poll_seconds))
                        else:
                            try:
                                await asyncio.wait_for(stop.wait(), timeout=min(10, max(1, self.lease_seconds // 3)))
                            except asyncio.TimeoutError:
                                pass
                        # Keep the global leader lease and active circuit claims alive during slow RPC reads.
                        store = Store(self.db_path)
                        try:
                            with self._guard:
                                active = dict(self.active)
                            store.renew_scheduler_lease(self.owner,
                                utc_iso(datetime.now(timezone.utc) + timedelta(seconds=self.lease_seconds)), active)
                        finally:
                            store.close()
                    await work
                try:
                    await asyncio.wait_for(stop.wait(), timeout=self.poll_seconds)
                except asyncio.TimeoutError:
                    pass
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        store = Store(self.db_path)
        try:
            store.release_scheduler_lease(self.owner)
        finally:
            store.close()

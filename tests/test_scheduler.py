from __future__ import annotations

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from tapewatch.scheduler import MonitoringScheduler
from tapewatch.storage import Store, utc_iso


def make_store(path):
    store = Store(path)
    ref = store.register(196, "0x" + "ab" * 20, 5)
    baseline = {"block": {"number": 1, "hash": "0x01"}, "snapshot_hash": "0xbase",
                "metadata": {"nIn": 2}, "test_vectors": [], "dependencies": []}
    snap = store.save_snapshot(ref, baseline)
    store.save_check(ref, snap, "Baseline", {})
    return store, ref


def fixture_snapshot(n=2):
    return {"block": {"number": n, "hash": f"0x{n:02x}"}, "snapshot_hash": f"0x{n}",
            "metadata": {"nIn": 2}, "test_vectors": [], "dependencies": []}


def set_due(store, ref, at):
    store.db.execute("UPDATE circuit_monitoring SET next_check_at=? WHERE circuit_ref=?", (utc_iso(at), ref))
    store.db.commit()


def test_due_circuit_automatically_checked_and_persisted(tmp_path):
    store, ref = make_store(tmp_path / "due.sqlite")
    now = datetime.now(timezone.utc)
    set_due(store, ref, now - timedelta(seconds=1))
    calls = []
    def runner(db, circuit, rpc):
        calls.append((circuit, rpc))
        return {"snapshot": fixture_snapshot(), "status": "No change", "details": {}, "successful": True}
    worker = MonitoringScheduler(store.path, runner)
    assert worker.run_due_once(now) == 1
    assert calls == [(ref, "https://rpc.xlayer.tech")]
    assert store.latest_check(ref)["status"] == "No change"
    assert len(store.list_snapshots(ref)) == 2
    assert store.get_monitoring(ref)["last_successful_check_at"]
    assert store.get_monitoring(ref)["next_check_at"]
    worker.close(); store.close()


def test_background_worker_polls_and_checks_due_circuit(tmp_path):
    store, ref = make_store(tmp_path / "background.sqlite")
    set_due(store, ref, datetime.now(timezone.utc) - timedelta(seconds=1))
    called = threading.Event()
    def runner(*_):
        called.set()
        return {"status": "No change", "details": {}, "successful": True}
    worker = MonitoringScheduler(store.path, runner, poll_seconds=0.01)
    async def exercise():
        stop = asyncio.Event()
        task = asyncio.create_task(worker.run_forever(stop))
        deadline = asyncio.get_running_loop().time() + 3
        try:
            while not called.is_set() and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.01)
            assert called.is_set(), "background scheduler did not execute the due check"
        finally:
            stop.set()
            await asyncio.wait_for(task, timeout=3)
    asyncio.run(exercise())
    assert store.latest_check(ref)["status"] == "No change"
    store.close()


def test_graceful_shutdown_waits_for_active_check_and_releases_lease(tmp_path):
    store, ref = make_store(tmp_path / "shutdown.sqlite")
    set_due(store, ref, datetime.now(timezone.utc) - timedelta(seconds=1))
    entered, finish = threading.Event(), threading.Event()
    def runner(*_):
        entered.set()
        finish.wait(3)
        return {"status": "No change", "details": {}, "successful": True}
    worker = MonitoringScheduler(store.path, runner, poll_seconds=0.01)
    async def exercise():
        stop = asyncio.Event()
        task = asyncio.create_task(worker.run_forever(stop))
        deadline = asyncio.get_running_loop().time() + 3
        while not entered.is_set() and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.01)
        assert entered.is_set(), "background worker did not start the due check"
        stop.set()
        await asyncio.sleep(0.03)
        assert not task.done(), "shutdown should wait for the active check"
        finish.set()
        await asyncio.wait_for(task, timeout=3)
    asyncio.run(exercise())
    assert store.latest_check(ref)["status"] == "No change"
    assert store.db.execute("SELECT owner FROM scheduler_lease WHERE singleton_id=1").fetchone()[0] is None
    store.close()


def test_future_circuit_not_checked_early(tmp_path):
    store, ref = make_store(tmp_path / "future.sqlite")
    now = datetime.now(timezone.utc)
    set_due(store, ref, now + timedelta(minutes=1))
    worker = MonitoringScheduler(store.path, lambda *args: pytest.fail("premature check"))
    assert worker.run_due_once(now) == 0
    worker.close(); store.close()


def test_paused_circuit_skipped_and_resume_schedules_next_check(tmp_path):
    store, ref = make_store(tmp_path / "pause.sqlite")
    now = datetime.now(timezone.utc)
    store.configure_monitoring(ref, enabled=False, now=now)
    worker = MonitoringScheduler(store.path, lambda *args: pytest.fail("paused check"))
    assert worker.run_due_once(now + timedelta(days=1)) == 0
    resumed = store.configure_monitoring(ref, enabled=True, now=now)
    assert resumed["enabled"] is True
    expected = (now + timedelta(minutes=15)).replace(microsecond=0)
    assert datetime.fromisoformat(resumed["next_check_at"]) == expected
    worker.close(); store.close()


def test_restart_restores_persisted_schedule(tmp_path):
    store, ref = make_store(tmp_path / "restart.sqlite")
    now = datetime.now(timezone.utc)
    set_due(store, ref, now - timedelta(seconds=10))
    due = store.get_monitoring(ref)["next_check_at"]
    store.close()
    store2 = Store(tmp_path / "restart.sqlite")
    assert store2.get_monitoring(ref)["next_check_at"] == due
    worker = MonitoringScheduler(store2.path, lambda *args: {"status": "No change", "details": {}, "successful": True})
    assert worker.run_due_once(now) == 1
    worker.close(); store2.close()


def test_concurrent_workers_do_not_duplicate_check(tmp_path):
    store, ref = make_store(tmp_path / "concurrent.sqlite")
    now = datetime.now(timezone.utc)
    set_due(store, ref, now - timedelta(seconds=2))
    entered, release = threading.Event(), threading.Event()
    calls = []
    def runner(*_):
        calls.append(1); entered.set(); release.wait(3)
        return {"status": "No change", "details": {}, "successful": True}
    first = MonitoringScheduler(store.path, runner)
    second = MonitoringScheduler(store.path, runner)
    with ThreadPoolExecutor(2) as pool:
        future = pool.submit(first.run_due_once, now)
        assert entered.wait(2)
        assert second.run_due_once(now) == 0
        release.set()
        assert future.result() == 1
    assert len(calls) == 1
    first.close(); second.close(); store.close()


def test_rpc_failure_is_unable_to_verify_without_alert(tmp_path):
    store, ref = make_store(tmp_path / "failure.sqlite")
    now = datetime.now(timezone.utc); set_due(store, ref, now - timedelta(seconds=1))
    baseline_success = store.latest_check(ref)["created_at"]
    worker = MonitoringScheduler(store.path, lambda *_: (_ for _ in ()).throw(TimeoutError("RPC timeout")))
    assert worker.run_due_once(now) == 1
    assert store.latest_check(ref)["status"] == "Unable to verify"
    assert store.db.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0
    assert store.get_monitoring(ref)["last_successful_check_at"] == baseline_success
    assert store.get_monitoring(ref)["last_attempt_at"]
    worker.close(); store.close()


def test_failed_rpc_raw_records_are_persisted(tmp_path):
    store, ref = make_store(tmp_path / "raw-failure.sqlite")
    now = datetime.now(timezone.utc); set_due(store, ref, now - timedelta(seconds=1))
    raw = [{"endpoint": "https://rpc.xlayer.tech", "method": "eth_blockNumber", "attempt": 3,
            "http_status": 503, "raw_response": "upstream unavailable"}]
    result = {"successful": False, "status": "Unable to verify", "error": "HTTP 503",
              "details": {"classification": "Unable to verify"}, "raw": raw}
    worker = MonitoringScheduler(store.path, lambda *_: result)
    assert worker.run_due_once(now) == 1
    saved = json.loads(store.db.execute("SELECT raw_json FROM rpc_errors WHERE circuit_ref=?", (ref,)).fetchone()[0])
    assert saved == raw
    worker.close(); store.close()


def test_interval_validation(tmp_path):
    store, ref = make_store(tmp_path / "interval.sqlite")
    with pytest.raises(ValueError):
        store.configure_monitoring(ref, interval_minutes=4)
    assert store.configure_monitoring(ref, interval_minutes=5)["interval_minutes"] == 5
    with pytest.raises(ValueError):
        store.configure_monitoring(ref, interval_minutes=10081)
    store.close()


def test_manual_check_claim_works_when_paused(tmp_path):
    store, ref = make_store(tmp_path / "manual.sqlite")
    store.configure_monitoring(ref, enabled=False)
    at = utc_iso()
    assert store.claim_manual_check(ref, "manual:test", at, utc_iso(datetime.now(timezone.utc) + timedelta(seconds=60)))
    store.save_monitoring_result(ref, "No change", {}, at, True, fixture_snapshot(), claim_token="manual:test")
    assert store.latest_check(ref)["status"] == "No change"
    store.close()


def test_store_persists_last_success_and_history(tmp_path):
    store, ref = make_store(tmp_path / "history.sqlite")
    attempted = utc_iso()
    store.save_monitoring_result(ref, "No change", {"sample": True}, attempted, True, fixture_snapshot())
    detail = store.get_circuit_details(ref)
    assert len(detail["checks"]) == 2
    assert len(detail["snapshots"]) == 2
    assert detail["monitoring"]["last_status"] == "No change"
    assert detail["monitoring"]["last_successful_check_at"] == attempted
    store.close()


def test_pause_due_boundary_resume_restart_and_duplicate_prevention(tmp_path):
    db_path = tmp_path / "pause-boundary.sqlite"
    store, ref = make_store(db_path)
    start = datetime(2026, 2, 1, 12, 0, 0, tzinfo=timezone.utc)
    prior_due = start + timedelta(minutes=5)
    set_due(store, ref, prior_due)

    paused = store.configure_monitoring(ref, enabled=False, now=start)
    assert paused["enabled"] is False
    assert paused["next_check_at"] is None
    paused_worker = MonitoringScheduler(db_path, lambda *_: pytest.fail("paused due check ran"))
    assert paused_worker.run_due_once(prior_due) == 0
    assert store.db.execute("SELECT COUNT(*) FROM checks WHERE circuit_ref=?", (ref,)).fetchone()[0] == 1

    resume_at = prior_due + timedelta(seconds=10)
    resumed = store.configure_monitoring(ref, enabled=True, interval_minutes=5, now=resume_at)
    expected_due = resume_at + timedelta(minutes=5)
    assert datetime.fromisoformat(resumed["next_check_at"]) == expected_due
    store.close()

    # A process restart sees the exact persisted due instant; future work is not early.
    recovered_store = Store(db_path)
    assert recovered_store.get_monitoring(ref)["next_check_at"] == resumed["next_check_at"]
    recovered_store.close()
    early_runner = MonitoringScheduler(db_path, lambda *_: pytest.fail("resumed check ran before next due"))
    assert early_runner.run_due_once(expected_due - timedelta(seconds=1)) == 0
    early_runner.close()

    entered, release = threading.Event(), threading.Event()
    calls = []
    def real_runner(*_):
        calls.append(1)
        entered.set()
        assert release.wait(3)
        return {"snapshot": fixture_snapshot(3), "status": "No change", "details": {}, "successful": True}

    first = MonitoringScheduler(db_path, real_runner)
    second = MonitoringScheduler(db_path, real_runner)
    with ThreadPoolExecutor(2) as pool:
        due_future = pool.submit(first.run_due_once, expected_due)
        assert entered.wait(2), "resumed check did not start at the persisted due instant"
        assert second.run_due_once(expected_due) == 0
        release.set()
        assert due_future.result() == 1

    verified = Store(db_path)
    try:
        assert len(calls) == 1
        assert verified.latest_check(ref)["status"] == "No change"
        assert len(verified.list_snapshots(ref)) == 2
        assert verified.db.execute("SELECT COUNT(*) FROM alerts WHERE circuit_ref=?", (ref,)).fetchone()[0] == 0
        assert verified.get_monitoring(ref)["last_attempt_at"] == utc_iso(expected_due)
        assert datetime.fromisoformat(verified.get_monitoring(ref)["next_check_at"]) == expected_due + timedelta(minutes=5)
    finally:
        verified.close()
        first.close()
        second.close()

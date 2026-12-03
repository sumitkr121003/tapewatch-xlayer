from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


DEFAULT_MONITORING_INTERVAL_MINUTES = 15
MIN_MONITORING_INTERVAL_MINUTES = 5
MAX_MONITORING_INTERVAL_MINUTES = 10080


def utc_iso(value: datetime | None = None) -> str:
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path = "tapewatch.sqlite3"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=10, check_same_thread=True)
        self.db.execute("PRAGMA busy_timeout=10000")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS circuits (
          id INTEGER PRIMARY KEY, chain_id INTEGER NOT NULL, processor TEXT NOT NULL,
          circuit_id INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          UNIQUE(chain_id, processor, circuit_id));
        CREATE TABLE IF NOT EXISTS snapshots (
          id INTEGER PRIMARY KEY, circuit_ref INTEGER NOT NULL REFERENCES circuits(id),
          block_number INTEGER NOT NULL, block_hash TEXT NOT NULL, snapshot_hash TEXT NOT NULL,
          content_json TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS checks (
          id INTEGER PRIMARY KEY, circuit_ref INTEGER NOT NULL REFERENCES circuits(id),
          snapshot_ref INTEGER REFERENCES snapshots(id), status TEXT NOT NULL,
          details_json TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS rpc_errors (
          id INTEGER PRIMARY KEY, circuit_ref INTEGER, error TEXT NOT NULL,
          raw_json TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS alerts (
          id INTEGER PRIMARY KEY, circuit_ref INTEGER NOT NULL REFERENCES circuits(id),
          check_ref INTEGER NOT NULL REFERENCES checks(id), status TEXT NOT NULL,
          details_json TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS circuit_monitoring (
          circuit_ref INTEGER PRIMARY KEY REFERENCES circuits(id) ON DELETE CASCADE,
          enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
          interval_minutes INTEGER NOT NULL DEFAULT 15 CHECK(interval_minutes >= 5 AND interval_minutes <= 10080),
          rpc_url TEXT NOT NULL DEFAULT 'https://rpc.xlayer.tech',
          next_check_at TEXT,
          last_attempt_at TEXT,
          last_successful_check_at TEXT,
          last_status TEXT,
          claim_token TEXT,
          claim_until TEXT
        );
        CREATE TABLE IF NOT EXISTS scheduler_lease (
          singleton_id INTEGER PRIMARY KEY CHECK(singleton_id=1),
          owner TEXT,
          lease_until TEXT
        );
        INSERT OR IGNORE INTO scheduler_lease(singleton_id, owner, lease_until) VALUES(1,NULL,NULL);
        """)
        self.db.commit()
        # Upgrade older application databases without resetting existing settings.
        now = utc_iso()
        for (ref,) in self.db.execute("SELECT id FROM circuits WHERE id NOT IN (SELECT circuit_ref FROM circuit_monitoring)").fetchall():
            self.db.execute("INSERT OR IGNORE INTO circuit_monitoring(circuit_ref, enabled, interval_minutes, rpc_url, next_check_at) VALUES(?,1,15,'https://rpc.xlayer.tech',?)",
                            (ref, utc_iso(datetime.now(timezone.utc) + timedelta(minutes=DEFAULT_MONITORING_INTERVAL_MINUTES))))
        # Backfill monitoring timestamps from existing verifications after upgrade.
        refs = self.db.execute("SELECT circuit_ref FROM circuit_monitoring WHERE last_attempt_at IS NULL").fetchall()
        for (ref,) in refs:
            latest = self.db.execute("SELECT status, created_at FROM checks WHERE circuit_ref=? ORDER BY id DESC LIMIT 1", (ref,)).fetchone()
            if latest:
                successful = self.db.execute("SELECT created_at FROM checks WHERE circuit_ref=? AND status NOT IN ('Unable to verify','RPC failure') ORDER BY id DESC LIMIT 1", (ref,)).fetchone()
                self.db.execute("UPDATE circuit_monitoring SET last_attempt_at=?, last_successful_check_at=?, last_status=? WHERE circuit_ref=?",
                                (latest[1], successful[0] if successful else None, latest[0], ref))
        self.db.commit()

    def register(self, chain_id: int, processor: str, circuit_id: int) -> int:
        self.db.execute("INSERT OR IGNORE INTO circuits(chain_id, processor, circuit_id) VALUES(?,?,?)",
                        (chain_id, processor.lower(), circuit_id))
        self.db.commit()
        row = self.db.execute("SELECT id FROM circuits WHERE chain_id=? AND processor=? AND circuit_id=?",
                              (chain_id, processor.lower(), circuit_id)).fetchone()
        ref = int(row[0])
        self.ensure_monitoring(ref)
        return ref

    def ensure_monitoring(self, ref: int, rpc_url: str = "https://rpc.xlayer.tech") -> None:
        next_check = utc_iso(datetime.now(timezone.utc) + timedelta(minutes=DEFAULT_MONITORING_INTERVAL_MINUTES))
        self.db.execute("INSERT OR IGNORE INTO circuit_monitoring(circuit_ref, enabled, interval_minutes, rpc_url, next_check_at) VALUES(?,1,?,?,?)",
                        (ref, DEFAULT_MONITORING_INTERVAL_MINUTES, rpc_url, next_check))
        self.db.commit()

    def get_monitoring(self, ref: int) -> dict[str, Any]:
        if not self.db.execute("SELECT 1 FROM circuits WHERE id=?", (ref,)).fetchone():
            raise KeyError(f"Unknown circuit {ref}")
        self.ensure_monitoring(ref)
        row = self.db.execute("SELECT enabled, interval_minutes, rpc_url, next_check_at, last_attempt_at, last_successful_check_at, last_status FROM circuit_monitoring WHERE circuit_ref=?", (ref,)).fetchone()
        if not row:
            raise KeyError(f"Unknown circuit {ref}")
        return {"enabled": bool(row[0]), "interval_minutes": row[1], "rpc_url": row[2],
                "next_check_at": row[3], "last_attempt_at": row[4],
                "last_successful_check_at": row[5], "last_status": row[6]}

    def configure_monitoring(self, ref: int, enabled: bool | None = None, interval_minutes: int | None = None,
                             rpc_url: str | None = None, now: datetime | None = None) -> dict[str, Any]:
        current = self.get_monitoring(ref)
        interval = current["interval_minutes"] if interval_minutes is None else interval_minutes
        if isinstance(interval, bool) or not isinstance(interval, int) or not MIN_MONITORING_INTERVAL_MINUTES <= interval <= MAX_MONITORING_INTERVAL_MINUTES:
            raise ValueError(f"interval_minutes must be between {MIN_MONITORING_INTERVAL_MINUTES} and {MAX_MONITORING_INTERVAL_MINUTES}")
        active = current["enabled"] if enabled is None else bool(enabled)
        endpoint = rpc_url or current["rpc_url"]
        if not endpoint.startswith(("https://", "http://")):
            raise ValueError("rpc_url must use HTTP or HTTPS")
        changed = interval != current["interval_minutes"] or active != current["enabled"] or (rpc_url is not None and endpoint != current["rpc_url"])
        due_at = utc_iso((now or datetime.now(timezone.utc)) + timedelta(minutes=interval)) if active and changed else current["next_check_at"]
        if not active:
            due_at = None
        self.db.execute("UPDATE circuit_monitoring SET enabled=?, interval_minutes=?, rpc_url=?, next_check_at=? WHERE circuit_ref=?",
                        (int(active), interval, endpoint, due_at, ref))
        self.db.commit()
        return self.get_monitoring(ref)

    def circuit(self, ref: int) -> tuple[int, str, int]:
        row = self.db.execute("SELECT chain_id, processor, circuit_id FROM circuits WHERE id=?", (ref,)).fetchone()
        if not row:
            raise KeyError(f"Unknown registered circuit {ref}")
        return int(row[0]), str(row[1]), int(row[2])

    def acquire_scheduler_lease(self, owner: str, now: str, lease_until: str) -> bool:
        self.db.execute("BEGIN IMMEDIATE")
        row = self.db.execute("SELECT owner, lease_until FROM scheduler_lease WHERE singleton_id=1").fetchone()
        if row[0] not in (None, owner) and row[1] is not None and row[1] > now:
            self.db.rollback()
            return False
        self.db.execute("UPDATE scheduler_lease SET owner=?, lease_until=? WHERE singleton_id=1", (owner, lease_until))
        self.db.commit()
        return True

    def renew_scheduler_lease(self, owner: str, lease_until: str, claims: dict[int, str] | None = None) -> bool:
        self.db.execute("BEGIN IMMEDIATE")
        cur = self.db.execute("UPDATE scheduler_lease SET lease_until=? WHERE singleton_id=1 AND owner=?", (lease_until, owner))
        if cur.rowcount:
            for ref, token in (claims or {}).items():
                self.db.execute("UPDATE circuit_monitoring SET claim_until=? WHERE circuit_ref=? AND claim_token=?", (lease_until, ref, token))
        self.db.commit()
        return cur.rowcount == 1

    def release_scheduler_lease(self, owner: str) -> None:
        self.db.execute("BEGIN IMMEDIATE")
        self.db.execute("UPDATE scheduler_lease SET owner=NULL, lease_until=NULL WHERE singleton_id=1 AND owner=?", (owner,))
        self.db.execute("UPDATE circuit_monitoring SET claim_token=NULL, claim_until=NULL WHERE claim_token LIKE ?", (owner + ":%",))
        self.db.commit()

    def claim_due_checks(self, owner: str, now: str, lease_until: str) -> list[dict[str, Any]]:
        self.db.execute("BEGIN IMMEDIATE")
        rows = self.db.execute("SELECT circuit_ref, interval_minutes, rpc_url FROM circuit_monitoring WHERE enabled=1 AND next_check_at IS NOT NULL AND next_check_at<=? AND (claim_until IS NULL OR claim_until<=?) ORDER BY next_check_at, circuit_ref", (now, now)).fetchall()
        claims = []
        for ref, interval, rpc_url in rows:
            token = f"{owner}:{ref}:{uuid.uuid4().hex}"
            cur = self.db.execute("UPDATE circuit_monitoring SET claim_token=?, claim_until=? WHERE circuit_ref=? AND enabled=1 AND (claim_until IS NULL OR claim_until<=?)", (token, lease_until, ref, now))
            if cur.rowcount:
                claims.append({"circuit_ref": ref, "interval_minutes": interval, "rpc_url": rpc_url, "claim_token": token})
        self.db.commit()
        return claims

    def claim_manual_check(self, ref: int, token: str, now: str, lease_until: str) -> bool:
        self.ensure_monitoring(ref)
        self.db.execute("BEGIN IMMEDIATE")
        cur = self.db.execute("UPDATE circuit_monitoring SET claim_token=?, claim_until=? WHERE circuit_ref=? AND (claim_until IS NULL OR claim_until<=?)", (token, lease_until, ref, now))
        self.db.commit()
        return cur.rowcount == 1

    def release_circuit_claim(self, ref: int, token: str) -> None:
        self.db.execute("UPDATE circuit_monitoring SET claim_token=NULL, claim_until=NULL WHERE circuit_ref=? AND claim_token=?", (ref, token))
        self.db.commit()

    def save_monitoring_result(self, ref: int, status: str, details: dict[str, Any], attempted_at: str,
                               successful: bool, snapshot: dict[str, Any] | None = None,
                               rpc_error: str | None = None, raw: list[dict[str, Any]] | None = None,
                               claim_token: str | None = None) -> tuple[int | None, int]:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            snapshot_id = None
            if snapshot is not None:
                cur = self.db.execute("INSERT INTO snapshots(circuit_ref, block_number, block_hash, snapshot_hash, content_json) VALUES(?,?,?,?,?)",
                    (ref, snapshot["block"]["number"], snapshot["block"]["hash"], snapshot["snapshot_hash"], json.dumps(snapshot, sort_keys=True, separators=(",", ":"))))
                snapshot_id = int(cur.lastrowid)
            cur = self.db.execute("INSERT INTO checks(circuit_ref, snapshot_ref, status, details_json) VALUES(?,?,?,?)",
                                  (ref, snapshot_id, status, json.dumps(details, sort_keys=True)))
            check_id = int(cur.lastrowid)
            if status in {"Circuit changed", "Dependency changed", "Implementation changed", "Test output mismatch"}:
                self.db.execute("INSERT INTO alerts(circuit_ref, check_ref, status, details_json) VALUES(?,?,?,?)", (ref, check_id, status, json.dumps(details, sort_keys=True)))
            if rpc_error:
                self.db.execute("INSERT INTO rpc_errors(circuit_ref, error, raw_json) VALUES(?,?,?)", (ref, rpc_error, json.dumps(raw or [], sort_keys=True)))
            monitor = self.db.execute("SELECT enabled, interval_minutes FROM circuit_monitoring WHERE circuit_ref=?", (ref,)).fetchone()
            if monitor:
                due = utc_iso(datetime.fromisoformat(attempted_at) + timedelta(minutes=monitor[1])) if monitor[0] else None
                self.db.execute("UPDATE circuit_monitoring SET last_attempt_at=?, last_successful_check_at=CASE WHEN ? THEN ? ELSE last_successful_check_at END, last_status=?, next_check_at=?, claim_token=NULL, claim_until=NULL WHERE circuit_ref=? AND (claim_token=? OR ? IS NULL)",
                    (attempted_at, int(successful), attempted_at, status, due, ref, claim_token, claim_token))
            self.db.commit()
            return snapshot_id, check_id
        except Exception:
            self.db.rollback()
            raise

    def save_snapshot(self, ref: int, snapshot: dict[str, Any]) -> int:
        cur = self.db.execute("INSERT INTO snapshots(circuit_ref, block_number, block_hash, snapshot_hash, content_json) VALUES(?,?,?,?,?)",
                              (ref, snapshot["block"]["number"], snapshot["block"]["hash"], snapshot["snapshot_hash"],
                               json.dumps(snapshot, sort_keys=True, separators=(",", ":"))))
        self.db.commit()
        return int(cur.lastrowid)

    def latest_snapshot(self, ref: int) -> dict[str, Any] | None:
        row = self.db.execute("SELECT content_json FROM snapshots WHERE circuit_ref=? ORDER BY id DESC LIMIT 1", (ref,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_check(self, ref: int, snapshot_ref: int | None, status: str, details: dict[str, Any]) -> None:
        cur = self.db.execute("INSERT INTO checks(circuit_ref, snapshot_ref, status, details_json) VALUES(?,?,?,?)",
                              (ref, snapshot_ref, status, json.dumps(details, sort_keys=True)))
        if status in {"Circuit changed", "Dependency changed", "Implementation changed", "Test output mismatch"}:
            self.db.execute("INSERT INTO alerts(circuit_ref, check_ref, status, details_json) VALUES(?,?,?,?)",
                            (ref, cur.lastrowid, status, json.dumps(details, sort_keys=True)))
        self.db.commit()

    def save_rpc_error(self, ref: int | None, error: Exception, raw: list[dict[str, Any]]) -> None:
        self.db.execute("INSERT INTO rpc_errors(circuit_ref, error, raw_json) VALUES(?,?,?)",
                        (ref, str(error), json.dumps(raw, sort_keys=True)))
        self.db.commit()

    def list_circuits(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT id, chain_id, processor, circuit_id, created_at FROM circuits ORDER BY id ASC").fetchall()
        result = []
        for row in rows:
            c_id, chain_id, processor, circuit_id, created_at = row
            latest_snap = self.latest_snapshot(c_id)
            latest_chk = self.latest_check(c_id)
            alert_count = self.db.execute("SELECT COUNT(*) FROM alerts WHERE circuit_ref=?", (c_id,)).fetchone()[0]
            health = "Not checked"
            if latest_chk:
                status = latest_chk["status"]
                if status == "Test output mismatch":
                    health = "Test mismatch"
                elif status in {"Circuit changed", "Dependency changed", "Implementation changed"}:
                    health = "Change detected"
                elif status in {"Unable to verify", "RPC failure"}:
                    health = "Unable to verify"
                elif status in {"No change", "Baseline"}:
                    health = "Healthy"
            result.append({
                "id": c_id,
                "chain_id": chain_id,
                "processor": processor,
                "circuit_id": circuit_id,
                "created_at": created_at,
                "health": health,
                "alert_count": alert_count,
                "latest_check": latest_chk,
                "metadata": latest_snap.get("metadata") if latest_snap else None,
                "expanded_gate_count": latest_snap.get("expanded_gate_count") if latest_snap else None,
                "dependency_count": len(latest_snap.get("dependencies", [])) if latest_snap else 0,
                "last_block": latest_snap.get("block", {}).get("number") if latest_snap else None,
                "monitoring": self.get_monitoring(c_id),
            })
        return result

    def get_circuit_details(self, ref: int) -> dict[str, Any]:
        chain_id, processor, circuit_id = self.circuit(ref)
        created_at = self.db.execute("SELECT created_at FROM circuits WHERE id=?", (ref,)).fetchone()[0]
        latest_snap = self.latest_snapshot(ref)
        snapshots = self.list_snapshots(ref)
        checks = self.list_checks(circuit_ref=ref, limit=50)
        alerts = self.list_alerts_for_circuit(ref)
        health = "Not checked"
        if checks:
            status = checks[0]["status"]
            if status == "Test output mismatch":
                health = "Test mismatch"
            elif status in {"Circuit changed", "Dependency changed", "Implementation changed"}:
                health = "Change detected"
            elif status in {"Unable to verify", "RPC failure"}:
                health = "Unable to verify"
            elif status in {"No change", "Baseline"}:
                health = "Healthy"
        return {
            "id": ref,
            "chain_id": chain_id,
            "processor": processor,
            "circuit_id": circuit_id,
            "created_at": created_at,
            "health": health,
            "monitoring": self.get_monitoring(ref),
            "latest_snapshot": latest_snap,
            "snapshots": snapshots,
            "checks": checks,
            "alerts": alerts,
        }

    def latest_check(self, ref: int) -> dict[str, Any] | None:
        row = self.db.execute("SELECT id, status, details_json, created_at FROM checks WHERE circuit_ref=? ORDER BY id DESC LIMIT 1", (ref,)).fetchone()
        if not row:
            return None
        return {"id": row[0], "status": row[1], "details": json.loads(row[2]), "created_at": row[3]}

    def list_snapshots(self, ref: int, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT id, block_number, block_hash, snapshot_hash, content_json, created_at FROM snapshots WHERE circuit_ref=? ORDER BY id DESC LIMIT ?", (ref, limit)).fetchall()
        return [{"id": r[0], "block_number": r[1], "block_hash": r[2], "snapshot_hash": r[3], "content": json.loads(r[4]), "created_at": r[5]} for r in rows]

    def list_checks(self, circuit_ref: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if circuit_ref is not None:
            rows = self.db.execute("""
                SELECT c.id, c.circuit_ref, c.snapshot_ref, c.status, c.details_json, c.created_at,
                       circ.processor, circ.circuit_id, circ.chain_id,
                       s.block_number, s.block_hash
                FROM checks c
                JOIN circuits circ ON c.circuit_ref = circ.id
                LEFT JOIN snapshots s ON c.snapshot_ref = s.id
                WHERE c.circuit_ref = ?
                ORDER BY c.id DESC LIMIT ?
            """, (circuit_ref, limit)).fetchall()
        else:
            rows = self.db.execute("""
                SELECT c.id, c.circuit_ref, c.snapshot_ref, c.status, c.details_json, c.created_at,
                       circ.processor, circ.circuit_id, circ.chain_id,
                       s.block_number, s.block_hash
                FROM checks c
                JOIN circuits circ ON c.circuit_ref = circ.id
                LEFT JOIN snapshots s ON c.snapshot_ref = s.id
                ORDER BY c.id DESC LIMIT ?
            """, (limit,)).fetchall()
        return [{
            "id": r[0], "circuit_ref": r[1], "snapshot_ref": r[2], "status": r[3],
            "details": json.loads(r[4]), "created_at": r[5],
            "processor": r[6], "circuit_id": r[7], "chain_id": r[8],
            "block_number": r[9], "block_hash": r[10]
        } for r in rows]

    def list_alerts(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.db.execute("""
            SELECT a.id, a.circuit_ref, a.check_ref, a.status, a.details_json, a.created_at,
                   c.processor, c.circuit_id, c.chain_id,
                   s.block_number, s.block_hash
            FROM alerts a
            JOIN circuits c ON a.circuit_ref = c.id
            JOIN checks chk ON a.check_ref = chk.id
            LEFT JOIN snapshots s ON chk.snapshot_ref = s.id
            ORDER BY a.id DESC LIMIT ?
        """, (limit,)).fetchall()
        return [{
            "id": r[0], "circuit_ref": r[1], "check_ref": r[2], "status": r[3],
            "details": json.loads(r[4]), "created_at": r[5],
            "processor": r[6], "circuit_id": r[7], "chain_id": r[8],
            "block_number": r[9], "block_hash": r[10]
        } for r in rows]

    def list_alerts_for_circuit(self, ref: int) -> list[dict[str, Any]]:
        rows = self.db.execute("""
            SELECT a.id, a.circuit_ref, a.check_ref, a.status, a.details_json, a.created_at,
                   s.block_number, s.block_hash
            FROM alerts a
            JOIN checks chk ON a.check_ref = chk.id
            LEFT JOIN snapshots s ON chk.snapshot_ref = s.id
            WHERE a.circuit_ref = ?
            ORDER BY a.id DESC
        """, (ref,)).fetchall()
        return [{
            "id": r[0], "circuit_ref": r[1], "check_ref": r[2], "status": r[3],
            "details": json.loads(r[4]), "created_at": r[5],
            "block_number": r[6], "block_hash": r[7]
        } for r in rows]

    def get_alert(self, alert_id: int) -> dict[str, Any] | None:
        row = self.db.execute("""
            SELECT a.id, a.circuit_ref, a.check_ref, a.status, a.details_json, a.created_at,
                   c.processor, c.circuit_id, c.chain_id,
                   s.block_number, s.block_hash, s.snapshot_hash
            FROM alerts a
            JOIN circuits c ON a.circuit_ref = c.id
            JOIN checks chk ON a.check_ref = chk.id
            LEFT JOIN snapshots s ON chk.snapshot_ref = s.id
            WHERE a.id = ?
        """, (alert_id,)).fetchone()
        if not row:
            return None
        return {
            "id": row[0], "circuit_ref": row[1], "check_ref": row[2], "status": row[3],
            "details": json.loads(row[4]), "created_at": row[5],
            "processor": row[6], "circuit_id": row[7], "chain_id": row[8],
            "block_number": row[9], "block_hash": row[10], "snapshot_hash": row[11]
        }

    def get_stats(self) -> dict[str, Any]:
        total_circuits = self.db.execute("SELECT COUNT(*) FROM circuits").fetchone()[0]
        total_snapshots = self.db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
        total_checks = self.db.execute("SELECT COUNT(*) FROM checks").fetchone()[0]
        total_alerts = self.db.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
        total_rpc_errors = self.db.execute("SELECT COUNT(*) FROM rpc_errors").fetchone()[0]
        circuits = self.list_circuits()
        healthy_count = sum(1 for c in circuits if c["health"] == "Healthy")
        change_detected_count = sum(1 for c in circuits if c["health"] == "Change detected")
        mismatch_count = sum(1 for c in circuits if c["health"] == "Test mismatch")
        unable_to_verify_count = sum(1 for c in circuits if c["health"] == "Unable to verify")
        return {
            "total_circuits": total_circuits,
            "total_snapshots": total_snapshots,
            "total_checks": total_checks,
            "total_alerts": total_alerts,
            "total_rpc_errors": total_rpc_errors,
            "healthy_circuits": healthy_count,
            "change_detected_circuits": change_detected_count,
            "test_mismatch_circuits": mismatch_count,
            "unable_to_verify_circuits": unable_to_verify_count,
        }

    def close(self) -> None:
        self.db.close()

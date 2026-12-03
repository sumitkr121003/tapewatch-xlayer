# TapeWatch Architecture

## Runtime map

```mermaid
flowchart LR
  Browser[Six-screen HTML/CSS/JS dashboard] -->|HTTP JSON API| API[FastAPI]
  API --> Engine[RPC client and circuit reader]
  Scheduler[FastAPI lifespan scheduler] -->|due checks| Engine
  Engine -->|read-only JSON-RPC| XLayer[OKX X Layer chain 196]
  API --> Store[SQLite storage]
  Scheduler -->|leases, claims, results| Store
  Engine -->|snapshots and comparisons| Store
```

The browser is a small single-page dashboard. FastAPI serves its static files and JSON endpoints. The API and recurring worker share the existing verification engine; neither path constructs or submits a blockchain transaction.

## Verification flow

1. The application checks that the RPC endpoint reports chain ID 196.
2. The reader pins the check to a block and validates the block hash before and after the reads.
3. It decodes configured processor metadata and binary netlist records. `REF` records are traversed recursively under depth, request-count, cycle, and expanded-gate limits.
4. It hashes the netlist, dependency closure, runtime bytecode, and snapshot content deterministically.
5. It invokes the contract's read-only evaluator for each configured packed input and compares exact output bytes.
6. A subsequent check compares metadata, netlist, dependency closure, implementation bytecode hash, and vector results against the stored baseline.

The current verified live example is processor `0xB04EB79D1A5EECaabAAfF7B77d7c27578EE693FF`, circuit 5, with REF circuits 2, 3, and 1. It is a tested example, not a claim that every TapeOut processor is compatible without configuration or validation.

## Scheduler

FastAPI starts one scheduler loop during application lifespan and stops it during shutdown. Each loop checks due work from SQLite. The scheduler uses a database-wide singleton lease to elect an owner and an atomic per-circuit claim to prevent a second worker or manual check from running concurrently for the same circuit. Claims and the owner lease expire after 60 seconds unless renewed; restart can recover expired ownership.

Checks use the same snapshot and comparison functions as manual rechecks. RPC operations have a 15-second per-request timeout, up to two retries, and a 1,000-request limit per check. Existing recursive REF limits remain in force. During graceful shutdown the worker stops starting new work and waits for current bounded work to finish.

## SQLite records

| Table | Purpose |
|---|---|
| `circuits` | Registered chain, processor, circuit ID |
| `snapshots` | Block-pinned decoded circuit/dependency contents and hashes |
| `checks` | Baseline, successful comparison, or verification-failure history |
| `alerts` | Confirmed comparison differences and evaluation mismatches |
| `rpc_errors` | Transport/verification failures and captured raw RPC records |
| `circuit_monitoring` | Enabled state, interval, RPC URL, next due time, last attempt/success/status, claim |
| `scheduler_lease` | Singleton scheduler-owner lease |

Snapshot/check/alert/error persistence for a scheduler or manual check is performed in a SQLite transaction. On an RPC failure TapeWatch records **Unable to verify**, preserves the last successful time, and creates no change alert. A scheduled task being enabled is not itself a healthy result.

## API surface

| Method and path | Purpose |
|---|---|
| `GET /` | Dashboard shell |
| `GET /api/stats` | Counts by stored state |
| `GET /api/circuits` | Circuit list and monitoring summary |
| `POST /api/circuits` | Read live state and save a baseline |
| `GET /api/circuits/{id}` | Circuit detail, snapshots, checks, alerts |
| `GET /api/circuits/{id}/monitoring` | Persisted schedule and timestamps |
| `PATCH /api/circuits/{id}/monitoring` | Configure interval or pause/resume |
| `POST /api/circuits/{id}/recheck` | Immediate manual check, including when paused |
| `GET /api/checks` | Check history; optional circuit filter |
| `GET /api/alerts` | Alert list |
| `GET /api/alerts/{id}` | Alert details |
| `POST /api/demo/run-e2e` | Live Circuit 5 registration, vector evaluation, and pinned comparison demo |

## Security and deployment boundary

There are no wallet, private-key, signing, transaction, or contract-upgrade components. The application reads the chain through JSON-RPC. SQLite is expected on a local filesystem shared consistently by app processes. The API currently has no authentication and broad CORS settings; the supported developer setup binds to `127.0.0.1`. External exposure requires access-control and deployment review not included in this hackathon scope.

## Repository files

- `tapewatch/engine.py` — RPC, ABI decoding, REF resolver, snapshot and comparison logic.
- `tapewatch/storage.py` — SQLite schema, migration, transaction, scheduler-lease logic.
- `tapewatch/scheduler.py` — recurring worker and production monitoring runner.
- `tapewatch/server.py` — FastAPI routes and application lifespan.
- `tapewatch/web/` — six dashboard screens and SVG graph.
- `tests/` — engine, change-detection, API, and scheduler tests.


## Demonstration evidence boundary

The Phase 9 recording performs a fresh Circuit 5 registration through the live UI and official RPC. Its automatic-monitoring panel shows a persisted five-minute schedule, but the scheduled result displayed later in the video is the separately timestamped Phase 7 live result; it is never presented as a check from the recording session or as a manual recheck. The dependency-change screen is generated only in a cloned SQLite database and is labeled synthetic. The live baseline database remains separate.

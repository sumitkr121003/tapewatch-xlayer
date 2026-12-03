# TapeWatch — TapeOut Circuit Integrity on X Layer

TapeWatch helps TapeOut circuit developers inspect configured processor circuits and monitor their dependency trees on X Layer (chain ID 196). It reads processor metadata and netlists, follows recursive `REF` records, evaluates configured vectors, and stores block-pinned baselines for later comparison.

## Problem and approach

A processor address alone does not show the full circuit definition. Its netlist can reference circuits in other processors, so developers need to inspect the root circuit and its recursive closure together. TapeWatch presents metadata, decoded records, dependencies, hashes, evaluation results, scheduled checks, history, and alerts in a local dashboard.

The X Layer integration uses the public RPC endpoint `https://rpc.xlayer.tech` and read-only JSON-RPC calls. TapeWatch inspects configured TapeOut processors and circuits, resolves recursive `REF` dependencies, evaluates configured test vectors, and compares block-pinned snapshots. No transaction is submitted.

## Features

- Six-screen dashboard: Overview, Register Circuit, Circuit Details, Dependency Explorer, Monitoring History, and Alert Details.
- Recursive dependency resolution and an interactive SVG graph.
- Block-pinned snapshots, deterministic hashes, and comparison-based change alerts.
- Four-vector on-chain evaluation for the configured Circuit 5 example.
- SQLite persistence and recurring monitoring with pause/resume controls.
- Explicit `Unable to verify` handling for RPC failures; network failures do not produce change alerts.

Registration records a local baseline from read-only chain calls. It does not submit a transaction.

## Technology

Python 3.11+, FastAPI, Pydantic, Uvicorn, SQLite, HTML, CSS, vanilla JavaScript, and SVG. The test suite uses pytest and requests.

## Local setup

From the project root:

```powershell
python -m pip install fastapi pydantic uvicorn pytest requests
```

Start the dashboard with a local SQLite database:

```powershell
python -m tapewatch.cli --db tapewatch.sqlite3 dashboard --port 8000
```

The supported CLI accepts loopback addresses only and defaults to `127.0.0.1`. Open `http://127.0.0.1:8000`. Keep the API on loopback: it has no authentication and uses broad CORS settings.

## Register and monitor a circuit

Use **Register Circuit** to enter a processor address and circuit ID, select an RPC endpoint, configure vectors, and read a baseline. No wallet or signing key is used. The **Dependency Explorer** shows recursive `REF` relationships. **Circuit Details** shows metadata, hashes, netlist records, evaluations, and monitoring controls. Overview and Circuit Details can pause/resume the schedule and run an immediate manual check. Monitoring results are stored in SQLite and appear in Monitoring History; alerts are shown in Alert Details.

Automatic monitoring runs while the application process is running. The default interval is 15 minutes; supported intervals range from 5 to 10,080 minutes. The scheduler stores due times and uses SQLite leases to avoid duplicate workers for a shared local database.

## Tests

Run deterministic tests:

```powershell
python -m pytest -q
```

The opt-in live X Layer test is separate. Run it from a temporary working directory so its raw RPC files do not replace existing local evidence:

```powershell
$project = (Get-Location).Path
$env:PYTHONPATH = $project
$env:TAPEWATCH_LIVE = "1"
$env:TAPEWATCH_RPC = "https://rpc.xlayer.tech"
Push-Location $env:TEMP
python -m pytest -q (Join-Path $project "tests\test_live_xlayer.py")
Pop-Location
Remove-Item Env:TAPEWATCH_LIVE
Remove-Item Env:TAPEWATCH_RPC
Remove-Item Env:PYTHONPATH
```

## Current capabilities and future work

Working features include read-only circuit inspection, recursive dependency resolution, configured vector evaluation, block-pinned snapshots, SQLite persistence, scheduled monitoring, and change/verification-failure reporting. These features run locally and require the application process to remain active for scheduled checks.

Future work includes proxy/beacon implementation resolution, outbound alert delivery, broader circuit compatibility validation, and production deployment safeguards. TapeWatch is a hackathon prototype, has not undergone a security audit, and its API has no authentication; keep it on loopback.

## Security boundaries and known limitations

TapeWatch has no wallet, private key, transaction submission, or contract-upgrade path. The product command binds to loopback. It is a hackathon prototype and has not undergone a security audit. The public RPC can throttle or be unavailable. Selected vectors do not cover every possible circuit input. Proxy/beacon implementation resolution and outbound alert delivery are not included. Monitoring requires the application scheduler to be running; an expired SQLite lease can delay recovery after process loss.

Synthetic dependency changes in the demo are labeled as local fixtures and are not represented as mainnet events. The automatic-check screen in the demonstration is a historical persisted Phase 7 result with its original timestamp; the recording does not claim to wait for a new five-minute scheduled check.

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

CHAIN_ID = 196
RPC_DEFAULT = "https://rpc.xlayer.tech"
CPU = "0xB04EB79D1A5EECaabAAfF7B77d7c27578EE693FF"
SELECTORS = {"circuit_info": "084d60f1", "netlist": "3fc4be56", "eval": "934d06ea"}


class VerificationError(Exception):
    pass


class RpcError(VerificationError):
    pass


class DecodeError(VerificationError):
    pass


@dataclass
class Limits:
    max_depth: int = 16
    max_total_gates: int = 100_000
    max_requests: int = 1_000


class RpcClient:
    def __init__(self, endpoint: str = RPC_DEFAULT, timeout: float = 15, retries: int = 2, max_requests: int = 1_000):
        if not endpoint.startswith(("https://", "http://")):
            raise ValueError("RPC endpoint must be HTTP(S)")
        if timeout <= 0 or retries < 0 or retries > 5:
            raise ValueError("timeout must be positive and retries must be 0..5")
        if max_requests < 1:
            raise ValueError("max_requests must be positive")
        self.endpoint, self.timeout, self.retries, self.max_requests = endpoint, timeout, retries, max_requests
        self.raw: list[dict[str, Any]] = []
        self.counter = 0

    def request(self, method: str, params: list[Any]) -> Any:
        if self.counter >= self.max_requests:
            raise RpcError(f"RPC request limit {self.max_requests} exceeded")
        self.counter += 1
        req_id = self.counter
        body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode()
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            rec: dict[str, Any] = {"endpoint": self.endpoint, "method": method, "params": params, "attempt": attempt + 1}
            try:
                request = urllib.request.Request(self.endpoint, data=body, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    text = response.read().decode("utf-8")
                    rec.update(http_status=response.status, raw_response=text)
                obj = json.loads(text)
                rec["parsed_response"] = obj
                self.raw.append(rec)
                if obj.get("id") != req_id or "error" in obj or "result" not in obj:
                    raise RpcError(f"RPC {method} returned an invalid/error response: {obj.get('error', 'missing result or mismatched id')}")
                return obj["result"]
            except urllib.error.HTTPError as exc:
                rec.update(error_type="HTTPError", http_status=exc.code, raw_response=exc.read().decode(errors="replace"))
                last_error = RpcError(f"HTTP {exc.code} for {method}")
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                rec.update(error_type=type(exc).__name__, error=str(exc))
                last_error = RpcError(f"Transport failure for {method}: {exc}")
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                rec.update(error_type=type(exc).__name__, error=str(exc))
                last_error = RpcError(f"Invalid JSON from {method}: {exc}")
            self.raw.append(rec)
            if attempt < self.retries:
                time.sleep(min(0.25 * (2 ** attempt), 1.0))
        raise last_error or RpcError(f"RPC {method} failed")

    def checked_chain(self) -> int:
        got = decode_hex_quantity(self.request("eth_chainId", []), "chain id")
        if got != CHAIN_ID:
            raise RpcError(f"Wrong chain ID {got}; expected {CHAIN_ID}")
        return got

    def pin_block(self, block: str | int | None = None) -> dict[str, Any]:
        if block is None:
            number = decode_hex_quantity(self.request("eth_blockNumber", []), "block number")
            tag = hex(number)
        else:
            number = decode_hex_quantity(hex(block) if isinstance(block, int) else block, "block number")
            tag = hex(number)
        header = self.request("eth_getBlockByNumber", [tag, False])
        if not isinstance(header, dict) or not header.get("hash"):
            raise RpcError(f"Could not retrieve block header for {tag}")
        return {"number": number, "tag": tag, "hash": header["hash"].lower()}


def decode_hex_quantity(value: str, label: str) -> int:
    try:
        if not isinstance(value, str) or not value.startswith("0x"):
            raise ValueError
        return int(value, 16)
    except ValueError as exc:
        raise DecodeError(f"Invalid {label}: {value!r}") from exc


def word(value: int | str) -> bytes:
    number = int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value)
    if not 0 <= number < 2**256:
        raise ValueError("uint256 out of range")
    return number.to_bytes(32, "big")


def call_data(selector: str, *args: bytes) -> str:
    return "0x" + selector + "".join(arg.hex() for arg in args)


def decode_uints(data: str, count: int) -> list[int]:
    raw = hex_bytes(data)
    if len(raw) != 32 * count:
        raise DecodeError(f"Expected {count} ABI words, received {len(raw)} bytes")
    return [int.from_bytes(raw[i * 32:(i + 1) * 32], "big") for i in range(count)]


def decode_bytes(data: str) -> bytes:
    raw = hex_bytes(data)
    if len(raw) < 64:
        raise DecodeError("Dynamic bytes ABI result is shorter than its head")
    offset = int.from_bytes(raw[:32], "big")
    if offset % 32 or offset + 32 > len(raw):
        raise DecodeError("Invalid dynamic bytes ABI offset")
    size = int.from_bytes(raw[offset:offset + 32], "big")
    start, end = offset + 32, offset + 32 + size
    if end > len(raw):
        raise DecodeError("Dynamic bytes ABI length exceeds response")
    return raw[start:end]


def hex_bytes(value: str) -> bytes:
    if not isinstance(value, str) or not value.startswith("0x") or len(value) % 2:
        raise DecodeError("Expected even-length 0x-prefixed hex")
    try:
        return bytes.fromhex(value[2:])
    except ValueError as exc:
        raise DecodeError("Malformed hex data") from exc


def decode_netlist(net: bytes, n_in: int) -> list[dict[str, Any]]:
    pos, signal, records = 0, 2 + n_in, []
    while pos < len(net):
        start, opcode = pos, net[pos]
        pos += 1
        if opcode == 0:
            if pos + 6 > len(net):
                raise DecodeError(f"Truncated NAND at byte {start}")
            a, b = int.from_bytes(net[pos:pos + 3], "big"), int.from_bytes(net[pos + 3:pos + 6], "big")
            pos += 6
            records.append({"offset": start, "type": "NAND", "a": a, "b": b, "output_signal": signal})
            signal += 1
        elif opcode == 1:
            if pos + 3 > len(net):
                raise DecodeError(f"Truncated LATCH at byte {start}")
            d = int.from_bytes(net[pos:pos + 3], "big")
            pos += 3
            records.append({"offset": start, "type": "LATCH", "d": d, "output_signal": signal})
            signal += 1
        elif opcode == 2:
            if pos + 30 > len(net):
                raise DecodeError(f"Truncated REF header at byte {start}")
            cpu = "0x" + net[pos:pos + 20].hex()
            cid = int.from_bytes(net[pos + 20:pos + 28], "big")
            ni, no = net[pos + 28], net[pos + 29]
            pos += 30
            if no == 0 or pos + 3 * ni > len(net):
                raise DecodeError(f"Invalid or truncated REF arrays at byte {start}")
            inputs = [int.from_bytes(net[pos + 3 * i:pos + 3 * i + 3], "big") for i in range(ni)]
            pos += 3 * ni
            records.append({"offset": start, "type": "REF", "processor": cpu, "circuit_id": cid, "nIn": ni,
                            "nOut": no, "inputs": inputs, "output_signals": list(range(signal, signal + no))})
            signal += no
        else:
            raise DecodeError(f"Unknown opcode 0x{opcode:02x} at byte {start}")
    return records


def canonical_hash(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return "0x" + hashlib.sha256(data).hexdigest()


def dependency_closure_hash(dependencies: list[dict[str, Any]]) -> str:
    # Block provenance is retained on edges but excluded from dependency identity.
    stable = [{key: dep[key] for key in ("processor", "circuit_id", "metadata", "netlist_hash", "dependency_hash", "expanded_gate_count")}
              for dep in dependencies]
    return canonical_hash(stable)


class CircuitReader:
    def __init__(self, rpc: RpcClient, block: dict[str, Any], limits: Limits | None = None):
        self.rpc, self.block, self.limits = rpc, block, limits or Limits()
        self.calls = 0
        self.memo: dict[str, dict[str, Any]] = {}
        self.graph: dict[str, dict[str, Any]] = {}

    def _call(self, processor: str, selector: str, circuit_id: int) -> str:
        self.calls += 1
        if self.calls > self.limits.max_requests:
            raise VerificationError(f"Request limit {self.limits.max_requests} exceeded")
        result = self.rpc.request("eth_call", [{"to": processor, "data": call_data(selector, word(circuit_id))}, self.block["tag"]])
        if not isinstance(result, str):
            raise RpcError("eth_call result was not hex data")
        return result

    def circuit(self, processor: str, circuit_id: int, stack: tuple[str, ...] = (), depth: int = 0) -> dict[str, Any]:
        processor = normalize_address(processor)
        key = f"{processor}:{circuit_id}"
        if key in stack:
            raise VerificationError(f"REF cycle detected: {' -> '.join((*stack, key))}")
        if depth > self.limits.max_depth:
            raise VerificationError(f"Maximum REF depth {self.limits.max_depth} exceeded at {key}")
        if key in self.memo:
            return self.memo[key]
        info_raw = self._call(processor, SELECTORS["circuit_info"], circuit_id)
        n_in, n_out, n_state, gates = decode_uints(info_raw, 4)
        net_raw = self._call(processor, SELECTORS["netlist"], circuit_id)
        net = decode_bytes(net_raw)
        records = decode_netlist(net, n_in)
        own_hash = "0x" + hashlib.sha256(net).hexdigest()
        deps = []
        expanded = 0
        for record in records:
            if record["type"] != "REF":
                continue
            dep = self.circuit(record["processor"], record["circuit_id"], (*stack, key), depth + 1)
            if dep["metadata"]["nIn"] != record["nIn"] or dep["metadata"]["nOut"] != record["nOut"]:
                raise DecodeError(f"REF arity mismatch for {record['processor']} circuit {record['circuit_id']}")
            deps.append({"processor": record["processor"], "circuit_id": record["circuit_id"], "metadata": dep["metadata"],
                         "netlist_hash": dep["netlist_hash"], "dependency_hash": dep["dependency_hash"],
                         "block": self.block.copy(), "expanded_gate_count": dep["expanded_gate_count"]})
            if dep["expanded_gate_count"] is None:
                expanded = None
            elif expanded is not None:
                expanded += dep["expanded_gate_count"]
        if expanded is not None:
            expanded += sum(record["type"] in ("NAND", "LATCH") for record in records)
        if expanded is not None and expanded > self.limits.max_total_gates:
            raise VerificationError(f"Expanded gate limit {self.limits.max_total_gates} exceeded")
        expanded_valid = expanded == gates
        if not expanded_valid:
            expanded = None
        obj = {"processor": processor, "circuit_id": circuit_id,
               "metadata": {"nIn": n_in, "nOut": n_out, "nState": n_state, "gateCount": gates},
               "netlist_hash": own_hash, "netlist": records, "dependencies": deps,
               "dependency_hash": dependency_closure_hash(deps), "expanded_gate_count": expanded,
               "expanded_gate_count_valid": expanded_valid,
               "block": self.block.copy()}
        self.memo[key] = obj
        self.graph[key] = {k: v for k, v in obj.items() if k != "block"}
        return obj

    def evaluate(self, processor: str, circuit_id: int, input_bytes: bytes) -> str:
        encoded = word(circuit_id) + word(64) + word(len(input_bytes)) + input_bytes + b"\0" * ((32 - len(input_bytes) % 32) % 32)
        raw = self.rpc.request("eth_call", [{"to": normalize_address(processor), "data": "0x" + SELECTORS["eval"] + encoded.hex()}, self.block["tag"]])
        return "0x" + decode_bytes(raw).hex()


def normalize_address(address: str) -> str:
    if not isinstance(address, str) or len(address) != 42 or not address.startswith("0x"):
        raise ValueError(f"Invalid processor address: {address!r}")
    try:
        bytes.fromhex(address[2:])
    except ValueError as exc:
        raise ValueError(f"Invalid processor address: {address!r}") from exc
    return "0x" + address[2:].lower()


def make_snapshot(rpc: RpcClient, processor: str, circuit_id: int, vectors: list[dict[str, str]], block: dict[str, Any] | None = None,
                  limits: Limits | None = None) -> dict[str, Any]:
    if len(vectors) > 128:
        raise VerificationError("Maximum of 128 test vectors per snapshot exceeded")
    for index, vector in enumerate(vectors):
        if not isinstance(vector, dict) or set(("input", "expected")) - vector.keys():
            raise VerificationError(f"Test vector {index} must contain input and expected hex bytes")
        if len(hex_bytes(vector["input"])) > 4096 or len(hex_bytes(vector["expected"])) > 4096:
            raise VerificationError(f"Test vector {index} exceeds the 4096-byte limit")
    chain_id = rpc.checked_chain()
    pinned = block or rpc.pin_block()
    header = rpc.request("eth_getBlockByNumber", [pinned["tag"], False])
    if not isinstance(header, dict) or header.get("hash", "").lower() != pinned["hash"].lower():
        raise RpcError("Pinned block hash is no longer canonical before snapshot reads")
    reader = CircuitReader(rpc, pinned, limits)
    circuit = reader.circuit(processor, circuit_id)
    code = rpc.request("eth_getCode", [normalize_address(processor), pinned["tag"]])
    code_hash = "0x" + hashlib.sha256(hex_bytes(code)).hexdigest()
    incoming: dict[str, int] = {}
    for node in reader.graph.values():
        for dependency in node["dependencies"]:
            dep_key = f"{dependency['processor']}:{dependency['circuit_id']}"
            incoming[dep_key] = incoming.get(dep_key, 0) + 1
    repeated = [{"node": key, "reference_count": count} for key, count in sorted(incoming.items()) if count > 1]
    results = []
    for vector in vectors:
        inputs = hex_bytes(vector["input"])
        expected = hex_bytes(vector["expected"])
        expected_input_bytes = (circuit["metadata"]["nIn"] + 7) // 8
        expected_output_bytes = (circuit["metadata"]["nOut"] + 7) // 8
        if len(inputs) != expected_input_bytes or len(expected) != expected_output_bytes:
            raise VerificationError(f"Vector dimensions do not match circuit: expected {expected_input_bytes} input bytes and {expected_output_bytes} output bytes")
        actual = reader.evaluate(processor, circuit_id, inputs)
        expected_hex = "0x" + expected.hex()
        results.append({"input": "0x" + inputs.hex(), "expected": expected_hex, "actual": actual, "matches": actual == expected_hex})
    final_header = rpc.request("eth_getBlockByNumber", [pinned["tag"], False])
    if not isinstance(final_header, dict) or final_header.get("hash", "").lower() != pinned["hash"].lower():
        raise RpcError("Pinned block hash changed during snapshot reads")
    body = {"chain_id": chain_id, "processor": normalize_address(processor), "circuit_id": circuit_id,
            "block": pinned, "metadata": circuit["metadata"], "netlist_hash": circuit["netlist_hash"],
            "netlist": circuit["netlist"], "dependency_hash": circuit["dependency_hash"],
            "dependencies": circuit["dependencies"], "dependency_graph": reader.graph,
            "repeated_dependencies": repeated,
            "expanded_gate_count": circuit["expanded_gate_count"],
            "expanded_gate_count_valid": circuit["expanded_gate_count_valid"],
            "implementation": {"runtime_code_hash": code_hash, "runtime_code_bytes": (len(hex_bytes(code)))},
            "test_vectors": vectors, "test_results": results}
    body["snapshot_hash"] = canonical_hash(body)
    return body


def compare_snapshots(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    changes = []
    if old.get("metadata") != new.get("metadata"):
        old_meta = old.get("metadata", {})
        new_meta = new.get("metadata", {})
        diffs = []
        for k in sorted(set(old_meta.keys()) | set(new_meta.keys())):
            if old_meta.get(k) != new_meta.get(k):
                diffs.append(f"{k} changed from {old_meta.get(k)} to {new_meta.get(k)}")
        explanation = "Circuit metadata modified: " + "; ".join(diffs)
        changes.append({"field": "metadata", "before": old_meta, "after": new_meta, "diffs": diffs, "explanation": explanation})
    if old.get("netlist_hash") != new.get("netlist_hash"):
        changes.append({"field": "netlist_hash", "before": old.get("netlist_hash"), "after": new.get("netlist_hash"),
                        "explanation": f"Parent netlist hash changed from {old.get('netlist_hash')} to {new.get('netlist_hash')}"})
    if old.get("dependency_hash") != new.get("dependency_hash"):
        old_deps = {f"{d['processor']}:{d['circuit_id']}": d for d in old.get("dependencies", [])}
        new_deps = {f"{d['processor']}:{d['circuit_id']}": d for d in new.get("dependencies", [])}
        added = [k for k in new_deps if k not in old_deps]
        removed = [k for k in old_deps if k not in new_deps]
        modified = []
        dep_explanations = []
        if added:
            dep_explanations.append(f"Added dependencies: {', '.join(added)}")
        if removed:
            dep_explanations.append(f"Removed dependencies: {', '.join(removed)}")
        for k in sorted(set(old_deps.keys()) & set(new_deps.keys())):
            od, nd = old_deps[k], new_deps[k]
            m_diffs = []
            if od.get("netlist_hash") != nd.get("netlist_hash"):
                m_diffs.append(f"netlist hash changed from {od.get('netlist_hash')} to {nd.get('netlist_hash')}")
            if od.get("metadata") != nd.get("metadata"):
                m_diffs.append(f"metadata changed from {od.get('metadata')} to {nd.get('metadata')}")
            if od.get("expanded_gate_count") != nd.get("expanded_gate_count"):
                m_diffs.append(f"gate count changed from {od.get('expanded_gate_count')} to {nd.get('expanded_gate_count')}")
            if m_diffs:
                modified.append({"key": k, "diffs": m_diffs})
                dep_explanations.append(f"Child {k} modified: {'; '.join(m_diffs)}")
        if not added and not removed and not modified:
            dep_explanations.append(f"Dependency closure hash changed from {old.get('dependency_hash')} to {new.get('dependency_hash')}")
        changes.append({"field": "dependencies", "before": old.get("dependency_hash"), "after": new.get("dependency_hash"),
                        "details": {"added": added, "removed": removed, "modified": modified},
                        "explanation": " | ".join(dep_explanations)})
    if old.get("implementation") != new.get("implementation"):
        changes.append({"field": "implementation", "before": old.get("implementation"), "after": new.get("implementation"),
                        "explanation": f"Processor runtime bytecode changed from {old.get('implementation', {}).get('runtime_code_hash')} to {new.get('implementation', {}).get('runtime_code_hash')}"})
    if old.get("expanded_gate_count") != new.get("expanded_gate_count"):
        changes.append({"field": "expanded_gate_count", "before": old.get("expanded_gate_count"), "after": new.get("expanded_gate_count"),
                        "explanation": f"Expanded gate count changed from {old.get('expanded_gate_count')} to {new.get('expanded_gate_count')}"})
    mismatches = [r for r in new.get("test_results", []) if not r.get("matches")]
    if mismatches:
        changes.append({"field": "test_output", "mismatches": mismatches,
                        "explanation": f"{len(mismatches)} test vector(s) failed evaluation"})
    types = {c["field"] for c in changes}
    has_direct_circuit_change = bool(types & {"netlist_hash", "metadata", "expanded_gate_count"})
    has_dep_change = "dependencies" in types
    if "test_output" in types:
        status = "Test output mismatch"
    elif has_direct_circuit_change:
        status = "Circuit changed"
    elif has_dep_change:
        status = "Dependency changed"
    elif "implementation" in types:
        status = "Implementation changed"
    elif types:
        status = "Circuit changed"
    else:
        status = "No change"
    return {"status": status, "changes": changes, "baseline_block": old["block"], "checked_block": new["block"],
            "has_direct_circuit_change": has_direct_circuit_change, "has_dep_change": has_dep_change}

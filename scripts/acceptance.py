#!/usr/bin/env python3
"""End-to-end CLI acceptance for dotstream.

The Rust integration tests cover the library in depth. This script verifies
the shipped binary, its JSON contract, chunk-size invariance, and stable
error locations through the command line.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "target" / "release" / "dotstream"
CHUNK_SIZES = [1, 2, 3, 7, 64, 4096, 65536]


def ensure_binary() -> Path:
    if BIN.is_file() and BIN.stat().st_mode & 0o111:
        return BIN
    subprocess.run(["cargo", "build", "--release"], cwd=ROOT, check=True)
    if not BIN.is_file():
        raise RuntimeError(f"release binary not found: {BIN}")
    return BIN


def run_parse(binary: Path, path: Path, chunk_size: int, events: bool = False):
    command = [str(binary), "parse", str(path), "--chunk-size", str(chunk_size)]
    if events:
        command.append("--events")
    result = subprocess.run(command, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        raise AssertionError(
            f"parse failed for {path} chunk={chunk_size} events={events}\n"
            f"stdout={result.stdout[:1000]}\nstderr={result.stderr[:2000]}"
        )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise AssertionError(f"invalid JSON output: {error}\n{result.stdout[:1000]}") from error


def run_expect_error(binary: Path, path: Path, chunk_size: int) -> dict:
    result = subprocess.run(
        [str(binary), "parse", str(path), "--chunk-size", str(chunk_size)],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode == 0:
        raise AssertionError(f"expected failure for {path}, got success")
    try:
        return json.loads(result.stderr)["error"]
    except (json.JSONDecodeError, KeyError) as error:
        raise AssertionError(f"invalid error JSON: {result.stderr[:1000]}") from error


def assert_complex_contract(graph: dict) -> list[str]:
    checks: list[str] = []
    expected_counts = {
        "scopes": 4,
        "nodes": 9,
        "edges": 14,
        "attribute_statements": 3,
        "assignments": 1,
    }
    if graph["counts"] != expected_counts:
        raise AssertionError(f"count mismatch: {graph['counts']} != {expected_counts}")
    checks.append("complex fixture counts")

    pairs = {(edge["source"]["id"], edge["target"]["id"]): edge for edge in graph["edges"]}
    if ("alpha", "beta") not in pairs:
        raise AssertionError("missing alpha -> beta edge")
    beta_port = pairs[("alpha", "beta")]["target"].get("port")
    if beta_port is None or beta_port.get("name") != "2":
        raise AssertionError(f"beta port mismatch: {beta_port}")
    checks.append("numeric port endpoint alignment")

    chain = [edge for edge in graph["edges"] if edge["chain"] == 3]
    chain_pairs = [(edge["source"]["id"], edge["target"]["id"]) for edge in chain]
    if chain_pairs != [("alpha", "delta"), ("delta", "epsilon")]:
        raise AssertionError(f"chain endpoint错位: {chain_pairs}")
    checks.append("multi-link chain ordering")

    port_edge = pairs.get(("core_node", "delta"))
    if port_edge is None:
        raise AssertionError("missing core_node -> delta port edge")
    port = port_edge["target"].get("port") or {}
    if port.get("name") != "p":
        raise AssertionError(f"named port mismatch: {port}")
    checks.append("named port parsing")

    expanded = {
        ("inner_node", "gamma"),
        ("inner_node", "epsilon"),
        ("candidates", "core_node"),
        ("candidates", "inner_node"),
        ("X", "P"),
        ("X", "Q"),
        ("Y", "P"),
        ("Y", "Q"),
    }
    missing = expanded - set(pairs)
    if missing:
        raise AssertionError(f"missing expanded anonymous/comma edges: {sorted(missing)}")
    checks.append("comma lists and anonymous subgraph expansion")

    scope_by_id = {scope["id"]: scope for scope in graph["scopes"]}
    if scope_by_id[3]["parent"] != 2 or scope_by_id[4]["parent"] != 0:
        raise AssertionError("inline subgraph parent ownership mismatch")
    checks.append("nested subgraph ownership")
    return checks


def main() -> int:
    binary = ensure_binary()
    fixture = ROOT / "tests" / "fixtures" / "complex.dot"
    if not fixture.is_file():
        raise FileNotFoundError(f"missing fixture: {fixture}")

    with tempfile.TemporaryDirectory(prefix="dotstream-acceptance-") as temporary:
        temp = Path(temporary)
        adversarial = temp / "adversarial.dot"
        adversarial.write_text(
            '''digraph Adv {
  // line comment { [ ( )
  /* block comment } ] ) ( */
  # hash comment { }
  a:1:e [label="say \\"hi\\" { }", color="#ffffff"];
  a -> { b c };
  X,Y -> P:q,NW;
  subgraph cluster_z { z [x=1]; z -> a:p:nw; }
}
''',
            encoding="utf-8",
        )
        malformed = temp / "malformed.dot"
        malformed.write_text('digraph G { a [label="unterminated]; }\n', encoding="utf-8")

        baseline = run_parse(binary, fixture, 65536)
        checks = assert_complex_contract(baseline)

        for size in CHUNK_SIZES:
            chunked = run_parse(binary, fixture, size)
            if chunked != baseline:
                raise AssertionError(f"complex JSON changed at chunk size {size}")
        checks.append(f"complex JSON invariant across {len(CHUNK_SIZES)} chunk sizes")

        event_baseline = run_parse(binary, fixture, 65536, events=True)
        event_byte = run_parse(binary, fixture, 1, events=True)
        if event_byte != event_baseline:
            raise AssertionError("event trace changed under byte-at-a-time chunks")
        checks.append("event trace invariant under byte chunks")

        adversarial_baseline = run_parse(binary, adversarial, 65536)
        for size in CHUNK_SIZES:
            if run_parse(binary, adversarial, size) != adversarial_baseline:
                raise AssertionError(f"adversarial JSON changed at chunk size {size}")
        adversarial_pairs = {
            (edge["source"]["id"], edge["target"]["id"]) for edge in adversarial_baseline["edges"]
        }
        for pair in [("a", "b"), ("a", "c"), ("X", "P"), ("X", "NW"), ("Y", "P"), ("Y", "NW"), ("z", "a")]:
            if pair not in adversarial_pairs:
                raise AssertionError(f"adversarial missing edge {pair}: {sorted(adversarial_pairs)}")
        checks.append("adversarial comments/escapes/ports/subgraphs")

        error_baseline = run_expect_error(binary, malformed, 65536)
        for size in [1, 2, 7, 64]:
            error = run_expect_error(binary, malformed, size)
            if error != error_baseline:
                raise AssertionError(f"error changed at chunk {size}: {error} != {error_baseline}")
        if error_baseline["code"] != "UnterminatedString":
            raise AssertionError(f"unexpected error code: {error_baseline}")
        checks.append("error code and offset stable across chunks")

    report = {
        "ok": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "binary": str(binary),
        "chunk_sizes": CHUNK_SIZES,
        "checks": checks,
        "complex_counts": baseline["counts"],
    }
    output = ROOT / "artifacts" / "acceptance-report.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"acceptance.py: {len(checks)} check groups passed; report={output}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:  # noqa: BLE001 - acceptance entrypoint reports any failure
        print(f"acceptance.py FAILED: {error}", file=sys.stderr)
        raise SystemExit(1)

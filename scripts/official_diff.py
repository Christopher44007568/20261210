#!/usr/bin/env python3
"""Differential-check turtle-stream against W3C Turtle .nt expectations.

This helper is optional and is not used by the zero-dependency C++ build.
It is useful when the W3C rdf-tests checkout is available.  Blank-node labels
are compared by graph isomorphism, so generated labels do not need to match.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


TERM_RE = __import__("re").compile(
    r'<[^>]+>|"(?:\\.|[^"\\])*"(?:@[A-Za-z0-9-]+|\^\^<[^>]+>)?|_:[^\s]+'
)


def unescape_n_triples(value: str) -> str:
    out: list[str] = []
    i = 0
    simple = {
        "t": "\t",
        "b": "\b",
        "n": "\n",
        "r": "\r",
        "f": "\f",
        '"': '"',
        "\\": "\\",
    }
    while i < len(value):
        if value[i] != "\\" or i + 1 >= len(value):
            out.append(value[i])
            i += 1
            continue
        escape = value[i + 1]
        i += 2
        if escape in simple:
            out.append(simple[escape])
        elif escape == "u":
            cp = int(value[i : i + 4], 16)
            i += 4
            if 0xD800 <= cp <= 0xDBFF and i + 6 <= len(value) and value[i : i + 2] == "\\u":
                low = int(value[i + 2 : i + 6], 16)
                i += 6
                cp = 0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00)
            out.append(chr(cp))
        elif escape == "U":
            cp = int(value[i : i + 8], 16)
            i += 8
            out.append(chr(cp))
        else:
            out.append(escape)
    return "".join(out)


def parse_term(token: str):
    if token.startswith("<"):
        return ("I", unescape_n_triples(token[1:-1]))
    if token.startswith("_:"):
        return ("B", token[2:])
    match = __import__("re").match(r'^"((?:\\.|[^"\\])*)"(.*)$', token)
    if not match:
        raise ValueError(f"bad N-Triples term: {token!r}")
    value = unescape_n_triples(match.group(1))
    suffix = match.group(2)
    if suffix.startswith("@"):
        return ("L", value, suffix[1:], None)
    if suffix.startswith("^^<") and suffix.endswith(">"):
        return ("L", value, None, suffix[3:-1])
    return ("L", value, None, None)


def parse_ntriples(path: Path) -> set[tuple]:
    triples: set[tuple] = set()
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        tokens = TERM_RE.findall(line)
        if len(tokens) != 3:
            raise ValueError(f"{path}: expected 3 terms, got {tokens!r} in {line!r}")
        triples.add(tuple(parse_term(token) for token in tokens))
    return triples


def term_key(term):
    return term


def build_incidence(triples: set[tuple]):
    incidence: dict[str, list[tuple]] = {}
    for triple in triples:
        subject, predicate, obj = triple
        if subject[0] == "B":
            incidence.setdefault(subject[1], []).append(("s", predicate, obj))
        if obj[0] == "B":
            incidence.setdefault(obj[1], []).append(("o", predicate, subject))
    patterns: dict[str, set[tuple]] = {
        label: {(direction, predicate, other) for direction, predicate, other in edges}
        for label, edges in incidence.items()
    }
    return incidence, patterns


def graphs_isomorphic(left: set[tuple], right: set[tuple]) -> bool:
    if len(left) != len(right):
        return False
    left_blanks = {term[1] for triple in left for term in triple if term[0] == "B"}
    right_blanks = {term[1] for triple in right for term in triple if term[0] == "B"}
    if not left_blanks and not right_blanks:
        return left == right
    if len(left_blanks) != len(right_blanks):
        return False

    left_inc, left_patterns = build_incidence(left)
    right_inc, right_patterns = build_incidence(right)
    mapping: dict[str, str] = {}
    reverse: dict[str, str] = {}
    assigned: set[str] = set()

    def candidates(label: str) -> set[str]:
        result = set(right_blanks) - set(reverse)
        for direction, predicate, other in left_inc[label]:
            if other[0] == "B":
                continue
            required = (direction, predicate, other)
            result = {
                candidate
                for candidate in result
                if required in right_patterns.get(candidate, set())
            }
        return result

    def mapped_term(term):
        if term[0] == "B":
            if term[1] not in mapping:
                return None
            return ("B", mapping[term[1]])
        return term

    def search() -> bool:
        if len(assigned) == len(left_blanks):
            for subject, predicate, obj in left:
                ms = mapped_term(subject)
                mo = mapped_term(obj)
                if ms is None or mo is None:
                    return False
                if (ms, predicate, mo) not in right:
                    return False
            return True

        unassigned = left_blanks - assigned
        chosen = min(unassigned, key=lambda label: len(candidates(label)))
        for target in sorted(candidates(chosen)):
            if target in reverse:
                continue
            mapping[chosen] = target
            reverse[target] = chosen
            assigned.add(chosen)
            ok = True
            for direction, predicate, other in left_inc[chosen]:
                if other[0] != "B" or other[1] not in mapping:
                    continue
                mapped_subject = ("B", mapping[chosen]) if direction == "s" else mapped_term(other)
                mapped_object = mapped_term(other) if direction == "s" else ("B", mapping[chosen])
                if (mapped_subject, predicate, mapped_object) not in right:
                    ok = False
                    break
            if ok and search():
                return True
            assigned.remove(chosen)
            del reverse[target]
            del mapping[chosen]
        return False

    return search()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite-dir", required=True)
    parser.add_argument("--cli", default="build/turtle-stream")
    parser.add_argument("--base-prefix",
                        default="https://w3c.github.io/rdf-tests/rdf/rdf11/rdf-turtle/")
    args = parser.parse_args()
    suite = Path(args.suite_dir)
    cli = Path(args.cli)

    total = 0
    failures = 0
    for expected_path in sorted(suite.glob("*.nt")):
        ttl_path = expected_path.with_suffix(".ttl")
        if not ttl_path.exists():
            continue
        total += 1
        base = args.base_prefix + ttl_path.name
        if ttl_path.name == "test-38.ttl":
            # This legacy DF1 test's golden file uses its original test base;
            # the current rdf-tests manifest does not embed that base here.
            base = "http://www.w3.org/2001/sw/DataAccess/df1/tests/"
        proc = subprocess.run([str(cli), "--base", base, str(ttl_path)],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            failures += 1
            print(f"FAIL {ttl_path.name}: CLI exit {proc.returncode}: {proc.stderr.strip()}")
            continue
        try:
            expected = parse_ntriples(expected_path)
            actual = parse_ntriples_from_text(proc.stdout)
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"FAIL {ttl_path.name}: parsing comparison data: {exc}")
            continue
        if not graphs_isomorphic(actual, expected):
            failures += 1
            print(f"FAIL {ttl_path.name}: graph mismatch actual={len(actual)} expected={len(expected)}")
            missing = list(expected - actual)[:5]
            extra = list(actual - expected)[:5]
            if missing:
                print("  missing/expected-only:", missing)
            if extra:
                print("  extra/actual-only:", extra)
    print(f"official .nt differential: {total - failures}/{total} graph-equivalent")
    return 1 if failures else 0


def parse_ntriples_from_text(text: str) -> set[tuple]:
    triples: set[tuple] = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        tokens = TERM_RE.findall(line)
        if len(tokens) != 3:
            raise ValueError(f"expected 3 terms, got {tokens!r} in {line!r}")
        triples.add(tuple(parse_term(token) for token in tokens))
    return triples


if __name__ == "__main__":
    sys.exit(main())

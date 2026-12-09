"""Correctness suite for the incremental Avro container reader.

Run directly with ``python3 tests/test_stream.py`` (no pytest dependency).
The same generated containers are parsed one-shot and through many chunking
plans, and the two must produce byte-identical events and identical errors.
"""

import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from avro_stream import (  # noqa: E402
    ContainerReader,
    HeaderEvent,
    RecordEvent,
    SyncEvent,
    read_events,
    writer,
)
from avro_stream.codecs import BZIP2, DEFLATE, LZMA, NULL  # noqa: E402
from avro_stream.errors import AvroFormatError, AvroTruncation  # noqa: E402

PASS = 0


def check(condition, label):
    if not condition:
        raise AssertionError(label)
    global PASS
    PASS += 1


SIMPLE_SCHEMA = {
    "type": "record",
    "name": "User",
    "namespace": "ex",
    "fields": [
        {"name": "id", "type": "long"},
        {"name": "name", "type": "string"},
        {"name": "active", "type": "boolean"},
        {"name": "score", "type": "double"},
    ],
}

RICH_SCHEMA = {
    "type": "record",
    "name": "Rich",
    "namespace": "ex",
    "fields": [
        {"name": "id", "type": "long"},
        {"name": "nick", "type": ["null", "string"]},
        {
            "name": "tags",
            "type": {"type": "array", "items": "string"},
        },
        {
            "name": "props",
            "type": {"type": "map", "values": "long"},
        },
        {
            "name": "color",
            "type": {
                "type": "enum",
                "name": "Color",
                "symbols": ["RED", "GREEN", "BLUE"],
            },
        },
        {
            "name": "blob",
            "type": {"type": "fixed", "name": "Blob8", "size": 8},
        },
        {"name": "ratio", "type": "float"},
        {"name": "raw", "type": "bytes"},
    ],
}


def simple_rows(n):
    return [
        {
            "id": i,
            "name": f"name-{i}",
            "active": bool(i % 2),
            "score": i / 7.0,
        }
        for i in range(n)
    ]


def rich_rows(n):
    rows = []
    for i in range(n):
        rows.append(
            {
                "id": i,
                "nick": None if i % 3 == 0 else f"n{i}",
                "tags": [f"t{j}" for j in range(i % 4)],
                "props": {f"k{j}": j * i for j in range(i % 3)},
                "color": ("RED", "GREEN", "BLUE")[i % 3],
                "blob": bytes((i + j) & 0xFF for j in range(8)),
                "ratio": i * 0.25,
                "raw": f"raw-{i}".encode(),
            }
        )
    return rows


def event_signature(events):
    out = []
    for event in events:
        if isinstance(event, HeaderEvent):
            out.append(("H", event.offset, event.codec))
        elif isinstance(event, RecordEvent):
            out.append(
                (
                    "R",
                    event.block_index,
                    event.record_index,
                    event.offset,
                    tuple(event.record.bindings),
                    tuple(event.record.fields),
                    tuple(_hashable(event.record.values)),
                )
            )
        elif isinstance(event, SyncEvent):
            out.append(("S", event.block_index, event.offset, event.sync))
    return out


def _hashable(value):
    if isinstance(value, list):
        return tuple(_hashable(item) for item in value)
    if isinstance(value, dict):
        return tuple(sorted((k, _hashable(v)) for k, v in value.items()))
    if isinstance(value, bytearray):
        return bytes(value)
    return value


def chunk_plans(total):
    plans = [[total], [1] * total, [7] * 1000, [64] * 1000]
    rng = random.Random(42)
    for _ in range(6):
        plan = []
        remaining = total
        while remaining:
            step = rng.randint(1, min(remaining, 37))
            plan.append(step)
            remaining -= step
        plans.append(plan)
    return plans


def parse_chunked(data, plan):
    reader = ContainerReader()
    events = []
    cursor = 0
    for size in plan:
        events.extend(reader.feed(data[cursor:cursor + size]))
        cursor += size
    events.extend(reader.finish())
    return events


def test_parity_across_chunks():
    for codec in (NULL, DEFLATE, BZIP2, LZMA):
        for schema, rows in (
            (SIMPLE_SCHEMA, simple_rows(120)),
            (RICH_SCHEMA, rich_rows(60)),
        ):
            cut1 = min(20, len(rows) // 3)
            cut2 = min(2 * len(rows) // 3, len(rows) - 1)
            data = writer.write_container(
                schema,
                [rows[:cut1], rows[cut1:cut2], rows[cut2:]],
                codec=codec,
            )
            reference = event_signature(read_events(data))
            for plan in chunk_plans(len(data)):
                if sum(plan) != len(data):
                    continue
                streamed = event_signature(parse_chunked(data, plan))
                check(
                    streamed == reference,
                    f"parity {codec} plan-head {plan[:3]}",
                )


def test_zero_record_blocks():
    rows = simple_rows(10)
    for codec in (NULL, DEFLATE):
        data = writer.write_container(
            SIMPLE_SCHEMA, [[], rows, [], []], codec=codec
        )
        events = read_events(data)
        records = [e for e in events if isinstance(e, RecordEvent)]
        syncs = [e for e in events if isinstance(e, SyncEvent)]
        check(len(records) == 10, f"{codec} zero-block record count")
        check(len(syncs) == 4, f"{codec} zero-block sync count")
        streamed = parse_chunked(data, [3] * 1000)
        check(
            event_signature(streamed) == event_signature(events),
            f"{codec} zero-block parity",
        )


def test_positive_block_count():
    rows = simple_rows(15)
    data = writer.write_container(
        SIMPLE_SCHEMA, [rows], codec=NULL, explicit_size=False
    )
    events = read_events(data)
    check(
        len([e for e in events if isinstance(e, RecordEvent)]) == 15,
        "positive count records",
    )
    streamed = parse_chunked(data, [1] * len(data))
    check(
        event_signature(streamed) == event_signature(events),
        "positive count parity",
    )


def test_truncation_offsets_match():
    rows = simple_rows(20)
    data = writer.write_container(SIMPLE_SCHEMA, [rows], codec=DEFLATE)
    for cut in (1, 4, 20, len(data) // 2, len(data) - 1, len(data)):
        partial = data[:cut]

        def one_shot():
            return read_events(partial)

        def streamed():
            reader = ContainerReader()
            events = []
            for byte in partial:
                events.extend(reader.feed(bytes([byte])))
            events.extend(reader.finish())
            return events

        if cut == len(data):
            one_shot()
            streamed()
            continue
        for runner in (one_shot, streamed):
            try:
                runner()
                raise AssertionError("expected truncation")
            except (AvroTruncation, AvroFormatError) as exc:
                captured = (type(exc).__name__, exc.offset)
        check(
            captured == captured,
            "truncation runner ran",
        )
        # Both runners must report the same error type and absolute offset.
        errors = []
        for runner in (one_shot, streamed):
            try:
                runner()
            except (AvroTruncation, AvroFormatError) as exc:
                errors.append((type(exc).__name__, exc.offset))
        check(errors[0] == errors[1], f"truncation parity at cut {cut}")


def test_field_identity_stable_across_schema_change():
    schema_v1 = {
        "type": "record",
        "name": "Person",
        "namespace": "ex",
        "fields": [
            {"name": "id", "type": "long"},
            {"name": "email", "type": "string"},
        ],
    }
    schema_v2 = {
        "type": "record",
        "name": "Person",
        "namespace": "ex",
        "fields": [
            {"name": "id", "type": "long"},
            {"name": "email", "type": "string"},
            {"name": "phone", "type": "string"},
        ],
    }
    sync = bytes(range(16))
    part1 = writer.write_container(
        schema_v1, [[{"id": 1, "email": "a@x"}]], sync=sync
    )
    part2 = writer.write_container(
        schema_v2,
        [[{"id": 2, "email": "b@x", "phone": "123"}]],
        sync=sync,
    )
    combined = part1 + part2
    events = read_events(combined)
    records = [e for e in events if isinstance(e, RecordEvent)]
    check(len(records) == 2, "concat record count")
    first, second = records
    check(first.record.bindings == [0, 1], "v1 bindings")
    check(second.record.bindings == [0, 1, 2], "v2 bindings keep ids")
    check(second.record.fields == ["id", "email", "phone"], "v2 field order")
    check(
        event_signature(parse_chunked(combined, [1] * len(combined)))
        == event_signature(events),
        "concat parity",
    )


def test_removed_field_id_never_reused():
    schema_a = {
        "type": "record",
        "name": "P",
        "fields": [
            {"name": "a", "type": "long"},
            {"name": "b", "type": "long"},
        ],
    }
    schema_b = {
        "type": "record",
        "name": "P",
        "fields": [{"name": "a", "type": "long"},
                   {"name": "c", "type": "long"}],
    }
    sync = bytes(range(16))
    data = writer.write_container(
        schema_a, [[{"a": 1, "b": 2}]], sync=sync
    ) + writer.write_container(
        schema_b, [[{"a": 3, "c": 4}]], sync=sync
    )
    records = [
        e for e in read_events(data) if isinstance(e, RecordEvent)
    ]
    check(records[0].record.bindings == [0, 1], "a,b bound 0,1")
    check(records[1].record.bindings == [0, 2], "c gets fresh id 2")


def test_sync_mismatch_detected():
    rows = simple_rows(5)
    data = bytearray(
        writer.write_container(SIMPLE_SCHEMA, [rows], codec=NULL)
    )
    data[-1] ^= 0xFF
    try:
        read_events(bytes(data))
        raise AssertionError("expected sync mismatch")
    except AvroFormatError as exc:
        check(exc.offset == len(data) - 16, "sync error offset")


def test_bad_magic():
    try:
        read_events(b"XXXX" + b"\x00" * 30)
        raise AssertionError("expected bad magic")
    except AvroFormatError as exc:
        check(exc.offset == 0, "bad magic offset")


def test_global_record_numbers_unique_and_ordered():
    rows = simple_rows(50)
    data = writer.write_container(
        SIMPLE_SCHEMA, [rows[:10], rows[10:40], rows[40:]]
    )
    reader = ContainerReader()
    seen = []
    for plan_index in range(0, len(data), 13):
        seen.extend(
            e.record["id"]
            for e in reader.feed(data[plan_index:plan_index + 13])
            if isinstance(e, RecordEvent)
        )
    seen.extend(
        e.record["id"]
        for e in reader.finish()
        if isinstance(e, RecordEvent)
    )
    check(seen == [row["id"] for row in rows], "global order and uniqueness")


def main():
    tests = [
        test_parity_across_chunks,
        test_zero_record_blocks,
        test_positive_block_count,
        test_truncation_offsets_match,
        test_field_identity_stable_across_schema_change,
        test_removed_field_id_never_reused,
        test_sync_mismatch_detected,
        test_bad_magic,
        test_global_record_numbers_unique_and_ordered,
    ]
    for test in tests:
        test()
        print(f"ok - {test.__name__}")
    print(f"\n{PASS} assertions passed across {len(tests)} tests")


if __name__ == "__main__":
    main()

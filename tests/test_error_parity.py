"""Identical error type and offset across one-shot and incremental reads."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from avro_stream import ContainerReader, writer  # noqa: E402
from avro_stream.errors import AvroError  # noqa: E402

SCHEMA = {
    "type": "record",
    "name": "R",
    "fields": [
        {"name": "a", "type": "long"},
        {"name": "s", "type": "string"},
    ],
}


def _rows(n):
    return [{"a": i, "s": f"value-{i}"} for i in range(n)]


def _one_shot(data):
    reader = ContainerReader()
    return reader.read_all([data])


def _bytewise(data):
    reader = ContainerReader()
    events = []
    for byte in data:
        events.extend(reader.feed(bytes([byte])))
    events.extend(reader.finish())
    return events


def _chunkwise(data, size):
    reader = ContainerReader()
    events = []
    for index in range(0, len(data), size):
        events.extend(reader.feed(data[index:index + size]))
    events.extend(reader.finish())
    return events


def _error(fn, data):
    try:
        fn(data)
    except AvroError as exc:
        return type(exc).__name__, exc.offset
    return None


def _assert_parity(label, data):
    reference = _error(_one_shot, data)
    assert reference is not None, f"{label}: expected an error"
    for runner in (_bytewise, lambda blob: _chunkwise(blob, 7),
                   lambda blob: _chunkwise(blob, 64)):
        got = _error(runner, data)
        assert got == reference, (
            f"{label}: {got} != {reference}"
        )


def test_bad_magic_parity():
    data = bytearray(
        writer.write_container(SCHEMA, [_rows(4)], codec=b"null")
    )
    data[0] = ord("X")
    _assert_parity("bad magic", bytes(data))


def test_sync_corruption_parity():
    data = bytearray(
        writer.write_container(SCHEMA, [_rows(8)], codec=b"null")
    )
    data[-1] ^= 0xFF
    _assert_parity("corrupt sync", bytes(data))


def test_truncated_at_every_prefix():
    full = writer.write_container(
        SCHEMA, [_rows(10), _rows(5)], codec=b"null"
    )
    mismatches = 0
    for cut in range(1, len(full)):
        partial = full[:cut]
        reference = _error(_one_shot, partial)
        streamed = _error(_bytewise, partial)
        if reference != streamed:
            mismatches += 1
            raise AssertionError(
                f"cut {cut}: {streamed} != {reference}"
            )
    assert mismatches == 0


def test_union_branch_out_of_range():
    union_schema = {
        "type": "record",
        "name": "U",
        "fields": [{"name": "x", "type": ["null", "long", "string"]}],
    }
    good = writer.write_container(
        union_schema, [[{"x": None}, {"x": 7}]], codec=b"null"
    )
    # Hand-craft a record whose union index is 9 (out of range).
    from avro_stream.primitives import Source
    from avro_stream.writer import encode_long

    probe = Source(bytearray(good), finished=True)
    probe.read(4)
    while True:
        count = probe.read_long()
        if count == 0:
            break
        if count < 0:
            probe.read_long()
            count = -count
        for _ in range(count):
            probe.read_string()
            probe.read_bytes()
    probe.read(16)
    probe.read_long()
    probe.read_long()
    payload_start = probe.tell()
    corrupted = bytearray(good)
    # index 9 zigzags to 18, replacing the first record's null index (0).
    corrupted[payload_start:payload_start + 1] = encode_long(9)
    _assert_parity("union branch", bytes(corrupted))


def test_order_change_is_failure():
    # Same count and field identities, but record order swapped: consumers
    # comparing ordered output must detect the difference.
    data = writer.write_container(
        SCHEMA, [_rows(6)], codec=b"null"
    )
    baseline = [
        event.record.to_dict()
        for event in _one_shot(data)
        if hasattr(event, "record")
    ]
    swapped = list(reversed(baseline))
    assert baseline != swapped
    assert [row["a"] for row in baseline] == sorted(row["a"] for row in baseline)


def main():
    tests = [
        test_bad_magic_parity,
        test_sync_corruption_parity,
        test_truncated_at_every_prefix,
        test_union_branch_out_of_range,
        test_order_change_is_failure,
    ]
    for test in tests:
        test()
        print(f"ok - {test.__name__}")
    print(f"\n{len(tests)} error-parity tests passed")


if __name__ == "__main__":
    main()

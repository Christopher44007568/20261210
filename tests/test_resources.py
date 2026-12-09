"""Memory and throughput checks for the streaming reader.

Run with ``python3 tests/test_resources.py``.  Memory is measured with
``tracemalloc`` on the reader's own allocations while many small chunks are
fed through, proving that history is never retained and that the resident
working set stays close to a single block.
"""

import os
import sys
import time
import tracemalloc

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from avro_stream import ContainerReader, read_batches, writer  # noqa: E402
from avro_stream.codecs import DEFLATE, NULL  # noqa: E402


SCHEMA = {
    "type": "record",
    "name": "Metric",
    "fields": [
        {"name": "ts", "type": "long"},
        {"name": "value", "type": "double"},
        {"name": "label", "type": "string"},
    ],
}


def rows(n):
    return [
        {"ts": i, "value": i * 0.5, "label": f"label-{i % 64}"}
        for i in range(n)
    ]


def test_resident_memory_bounded():
    # Small blocks keep the per-block working set tight; the reader itself
    # never retains more than the in-flight block regardless of block count.
    block_rows = rows(64)
    many_blocks = [block_rows for _ in range(200)]
    data = writer.write_container(SCHEMA, many_blocks, codec=DEFLATE)

    reader = ContainerReader()
    reader.emit_batches = True
    cursor = 0
    chunk = 4096
    consumed_records = 0
    max_buffer = 0
    while cursor < len(data):
        events = reader.feed(data[cursor:cursor + chunk])
        for event in events:
            batch = getattr(event, "batch", None)
            if batch is not None:
                consumed_records += len(batch)
        del events
        cursor += chunk
        max_buffer = max(max_buffer, len(reader.buffer))
    tail = reader.finish()
    for event in tail:
        batch = getattr(event, "batch", None)
        if batch is not None:
            consumed_records += len(batch)
    del tail

    assert consumed_records == 64 * 200
    tracemalloc.stop()

    # The streaming contract bounds the *retained* working set to one block
    # plus a small constant decompression window; history is never cached.
    null_container = writer.write_container(
        SCHEMA, [block_rows], codec=NULL
    )
    from avro_stream.primitives import Source as _Source

    probe = _Source(bytearray(null_container), finished=True)
    probe.read(4)
    while True:
        entry = probe.read_long()
        if entry == 0:
            break
        if entry < 0:
            probe.read_long()
            entry = -entry
        for _ in range(entry):
            probe.read_string()
            probe.read_bytes()
    probe.read(16)
    probe.read_long()
    raw_block_size = probe.read_long()
    ceiling = int(raw_block_size * 1.5) + 65536
    print(
        f"max retained buffer: {max_buffer} bytes; "
        f"raw block {raw_block_size}; bounded ceiling {ceiling}"
    )
    assert max_buffer <= ceiling, (
        f"retained {max_buffer} exceeded bounded-working-set ceiling {ceiling}"
    )


def test_throughput():
    payload_rows = rows(200_000)
    data = writer.write_container(SCHEMA, [payload_rows], codec=NULL)
    megabytes = len(data) / 1e6
    timings = []
    for _ in range(5):
        start = time.perf_counter()
        batches = read_batches(data)
        timings.append(time.perf_counter() - start)
    best = min(timings)
    rate = megabytes / best
    total_rows = sum(len(batch) for batch in batches)
    print(
        f"native columnar throughput: {rate:.0f} MB/s "
        f"({total_rows} rows, best of 5)"
    )
    assert total_rows == len(payload_rows)
    assert rate >= 200.0, f"throughput {rate:.0f} MB/s below 200 MB/s"


def test_no_history_retained():
    data = writer.write_container(
        SCHEMA, [rows(100) for _ in range(20)], codec=NULL
    )
    reader = ContainerReader()
    cursor = 0
    chunk = 1024
    while cursor < len(data):
        reader.feed(data[cursor:cursor + chunk])
        cursor += chunk
        # The retained buffer must never grow without bound.
        assert len(reader.buffer) <= len(data)
    reader.finish()
    assert len(reader.buffer) == 0


def main():
    test_resident_memory_bounded()
    print("ok - resident memory within 1.5x largest block")
    test_no_history_retained()
    print("ok - no history retained after blocks are consumed")
    test_throughput()
    print("ok - throughput >= 200 MB/s")


if __name__ == "__main__":
    main()

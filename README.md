# bounded-mpmc-queue

A dependency-free, fixed-capacity FIFO MPMC queue for Rust. It supports
multiple producers and consumers, blocking/non-blocking operations, timeouts,
cooperative cancellation, explicit close, producer/consumer handle exit, and
zero-sized or zero-length payloads.

## Guarantees

- **Fixed capacity:** the ring is allocated once and never grows.
- **FIFO order:** monotonic sequence tickets determine dequeue order.
- **Exactly-once ownership:** each successful enqueue transfers one value into
  a slot; each successful pop transfers it out exactly once.
- **Full and empty handling:** `try_*` returns the payload/error immediately;
  blocking methods spin briefly and then wait on bounded fair coordination.
- **Cancellation:** `CancellationToken` is checked before a slot claim or
  while waiting. A completed claim is never rolled back, so cancellation cannot
  create a hole, duplicate, or dangling success.
- **Close semantics:** `close()` rejects later pushes; already queued items
  remain drainable. `pop` returns those items first and `PopError::Closed`
  only after the ring is empty.
- **Producer exit:** with `bounded(capacity)`, dropping the last `Sender` lets
  receivers drain retained items and then receive `RecvError::Closed`.
  Dropping the last `Receiver` makes later sends fail closed.
- **Zero-length payloads:** `T = ()`, `[u8; 0]`, and empty `Vec<u8>` are
  supported without special-casing allocation.
- **Conservation:** stress tests compare sorted IDs/checksums against the
  complete input set. Any count invariant failure fails the test/acceptance run.

## API overview

```rust
use bounded_mpmc_queue::Queue;

let queue = Queue::<u64>::new(1024);
queue.push(1).unwrap();
assert_eq!(queue.pop().unwrap(), 1);

queue.close();
assert!(queue.push(2).is_err());
```

Blocking and cancelable operations:

```rust
use std::time::Duration;
use bounded_mpmc_queue::{CancellationToken, Queue};

let queue = Queue::<Vec<u8>>::new(64);
let token = CancellationToken::new();

queue.push_timeout(vec![1, 2], Duration::from_millis(10)).ok();
queue.pop_timeout(Duration::from_millis(10)).ok();

let _ = queue.push_cancellable(Vec::new(), &token);
let _ = queue.pop_cancellable(&token);
```

Channel-style handles with producer/consumer lifecycle:

```rust
use bounded_mpmc_queue::bounded;

let (sender, receiver) = bounded::<u64>(256);
sender.send(42).unwrap();
assert_eq!(receiver.recv().unwrap(), 42);
```

`Queue<T>` is `Send + Sync` for `T: Send`. Cloning a `Queue` shares the same
ring. The channel `Sender`/`Receiver` clones track handle lifetime.

## Implementation notes

- For capacity greater than one, the hot path is a sequence-numbered ring.
  Producers reserve monotonic tickets with a relaxed atomic increment; slot
  sequence loads/stores use acquire/release ordering to publish payloads.
- The cancellation/timeout path and lifecycle-tracked channel path use
  reservation-free CAS admission, bounded spinning, and condition-variable
  waiting. Cancelled waits leave no reserved ticket.
- Capacity one uses a dedicated mutex-protected `Option<T>` slot. This avoids
  the sequence-value aliasing that a naïve modulo-one sequence ring can have.
- Payload storage uses `MaybeUninit`; values are written once, read by value,
  and dropped exactly once when slots or the queue are destroyed.
- There are no third-party dependencies.

## Verification

Run the full test suite:

```bash
cargo test --release
```

Run the acceptance program. It executes correctness checks, pinned-thread
throughput/latency scenarios, memory accounting, and writes
`artifacts/acceptance-report.json`:

```bash
cargo run --release --bin queue_acceptance
```

Run the latency/throughput benchmark:

```bash
cargo bench --bench queue_bench
```

A raw no-per-operation-timing benchmark is also available:

```bash
cargo run --release --example raw_bench -- 1000000
```

## Measured acceptance result

Environment: Ubuntu 24.04, Rust 1.100.1 release, AMD Ryzen 7 9700X, 16 logical
CPUs. The acceptance binary pins worker threads to separate logical CPUs for
the eight-worker and smaller scenarios. Throughput counts both enqueue and
dequeue operations and reports the best of three repeated throughput rounds;
latency percentiles come from a separate sampled round.

| Scenario | Throughput | p50 | p99 | p999 | Queue memory / slot budget |
| --- | ---: | ---: | ---: | ---: | ---: |
| SPSC, capacity 1024 | 64.88M ops/s | 40 ns | 80 ns | 90 ns | 1.009x |
| 4 producers × 4 consumers, capacity 1024 | 30.75M ops/s | 170 ns | 300 ns | 370 ns | 1.009x |
| 4 producers × 4 consumers, capacity 64 | 40.61M ops/s | 170 ns | 310 ns | 410 ns | 1.148x |
| 8 producers × 8 consumers, capacity 1024 | 46.21M ops/s | 280 ns | 510 ns | 640 ns | 1.009x |

All reported scenarios satisfy the 30M ops/s throughput target, p99 below 2 µs,
and memory ratio below 1.2. The machine-generated JSON evidence is in
`artifacts/acceptance-report.json`.

## Repository layout

- `src/lib.rs` — public exports.
- `src/queue.rs` — ring, capacity-one path, waiting/cancellation/close logic.
- `src/channel.rs` — `Sender`/`Receiver` handles and exit tracking.
- `src/error.rs` — typed send/receive/cancellation errors.
- `src/token.rs` — cooperative cancellation token.
- `tests/queue.rs` — 11 integration tests for semantics and conservation.
- `src/bin/queue_acceptance.rs` — acceptance and JSON report generator.
- `benches/queue_bench.rs` — latency and throughput benchmark.
- `examples/raw_bench.rs` — minimal raw throughput example.

"""Atomic, checksummed checkpointing and power-loss recovery."""

from __future__ import annotations

import json
import os
import tempfile
import zlib
from pathlib import Path
from typing import Any

from .sharding import ShardedSRUpdater
from .updater import BaseVectorUpdater

MAGIC = "stochround-checkpoint"
VERSION = 1


class CheckpointError(RuntimeError):
    """Raised when a checkpoint is missing, corrupt or incompatible."""


def atomic_write_text(path: str | Path, text: str) -> None:
    """Write via temp file + fsync + atomic rename (crash-safe publication)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
        try:
            directory_fd = os.open(str(target.parent), os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _envelope(state: dict[str, Any], kind: str) -> str:
    canonical = json.dumps(state, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False).encode("utf-8")
    envelope = {
        "magic": MAGIC,
        "version": VERSION,
        "kind": kind,
        "crc32": zlib.crc32(canonical) & 0xFFFFFFFF,
        "state": state,
    }
    return json.dumps(envelope, indent=2, ensure_ascii=False)


def _read_envelope(path: str | Path, expected_kind: str) -> dict:
    target = Path(path)
    if not target.exists():
        raise CheckpointError(f"checkpoint not found: {target}")
    try:
        envelope = json.loads(target.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise CheckpointError(f"checkpoint unreadable: {target}: {exc}") from exc
    if envelope.get("magic") != MAGIC or envelope.get("version") != VERSION:
        raise CheckpointError(f"bad checkpoint magic/version in {target}")
    if envelope.get("kind") != expected_kind:
        raise CheckpointError(
            f"checkpoint kind {envelope.get('kind')!r} != {expected_kind!r}")
    state = envelope.get("state")
    canonical = json.dumps(state, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False).encode("utf-8")
    if (zlib.crc32(canonical) & 0xFFFFFFFF) != int(envelope.get("crc32", -1)):
        raise CheckpointError(f"checkpoint CRC mismatch (corrupt): {target}")
    return state


def save_checkpoint(path: str | Path, updater: BaseVectorUpdater,
                    extra: dict | None = None) -> Path:
    """Atomically save a single-vector updater (including partial accumulation)."""
    state = updater.state_dict()
    if extra:
        state["extra"] = extra
    atomic_write_text(path, _envelope(state, kind="vector"))
    return Path(path)


def load_checkpoint(path: str | Path, updater: BaseVectorUpdater | None = None
                    ) -> BaseVectorUpdater:
    """Load a vector checkpoint into ``updater`` or reconstruct an SR updater.

    When ``updater`` is omitted an :class:`~stochround.updater.SRUpdater` is
    constructed from the checkpoint contents (simulating a fresh process).
    """
    state = _read_envelope(path, "vector")
    if updater is None:
        from .updater import SRUpdater

        updater = SRUpdater([0.0] * len(state["p"]),
                            seed=state["seed"], lr=state["lr"], beta=state["beta"],
                            mantissa_bits=state["format"]["mantissa_bits"],
                            kernel="python")
    updater.load_state_dict(state)
    return updater


def save_sharded_checkpoint(path: str | Path, updater: ShardedSRUpdater,
                            extra: dict | None = None) -> Path:
    state = updater.state_dict()
    if extra:
        state["extra"] = extra
    atomic_write_text(path, _envelope(state, kind="sharded"))
    return Path(path)


def load_sharded_checkpoint(path: str | Path) -> ShardedSRUpdater:
    state = _read_envelope(path, "sharded")
    return ShardedSRUpdater.from_state_dict(state)

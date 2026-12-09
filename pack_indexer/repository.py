"""Multi-pack object directory and dependency-ordered chain recovery."""

from __future__ import annotations

import heapq
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .delta import apply_delta
from .errors import (
    ChainIntegrityError,
    DependencyError,
    DuplicateObjectError,
)
from .pack import (
    DELTA_TYPES,
    RESOLVED_TYPE_NAMES,
    TYPE_OFS_DELTA,
    PackEntry,
    PackFile,
    git_object_id,
    inflate_entry_handle,
    open_pack,
    read_loose_object,
)

PackKey = tuple[str, str, int]
LooseKey = tuple[str, str]
MissingKey = tuple[str, str]
BaseKey = tuple[Any, ...]


@dataclass(slots=True)
class Record:
    oid: str
    pack: str
    pack_id: str
    offset: int
    physical_index: int
    order: int
    raw_type: int
    pack_type: str
    type: str
    decompressed_length: int
    object_length: int
    base: str | None
    base_kind: str | None
    base_oid: str | None
    base_offset: int | None
    base_pack: str | None
    chain_depth: int
    committed: bool = True
    sha1_verified: bool = True
    checksum_verified: bool = True

    @property
    def sha(self) -> str:
        return self.oid

    @property
    def length(self) -> int:
        return self.decompressed_length

    @property
    def size(self) -> int:
        return self.decompressed_length

    @property
    def final_length(self) -> int:
        return self.object_length

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.update(
            {
                "sha": self.oid,
                "length": self.decompressed_length,
                "size": self.decompressed_length,
                "final_length": self.object_length,
            }
        )
        return data


@dataclass
class IndexReport:
    records: list[Record]
    packs: list[PackFile]
    scope_pack_paths: list[str]
    elapsed_seconds: float
    loaded_bytes: int
    scope_bytes: int
    max_decompressed_length: int
    max_object_length: int
    total_decompressed_bytes: int
    total_object_bytes: int

    @property
    def throughput_mb_per_second(self) -> float:
        if self.elapsed_seconds <= 0:
            return 0.0
        return self.loaded_bytes / self.elapsed_seconds / 1_000_000

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "pack-indexer/1",
            "object_count": len(self.records),
            "elapsed_seconds": round(self.elapsed_seconds, 6),
            "loaded_bytes": self.loaded_bytes,
            "scope_bytes": self.scope_bytes,
            "throughput_mb_per_second": round(self.throughput_mb_per_second, 3),
            "max_decompressed_length": self.max_decompressed_length,
            "max_object_length": self.max_object_length,
            "total_decompressed_bytes": self.total_decompressed_bytes,
            "total_object_bytes": self.total_object_bytes,
            "scope_packs": self.scope_pack_paths,
            "packs": [
                {
                    "path": str(pack.path),
                    "index": str(pack.idx_path) if pack.idx_path else None,
                    "version": pack.version,
                    "object_count": pack.object_count,
                    "size": pack.size,
                    "pack_checksum_valid": pack.pack_checksum_valid,
                    "index_checksum_valid": (
                        pack.idx.checksum_valid if pack.idx else None
                    ),
                    "duplicate_oids": [oid.hex() for oid in pack.duplicate_oids],
                }
                for pack in self.packs
            ],
            "records": [record.to_dict() for record in self.records],
        }


@dataclass
class ObjectLocation:
    oid: bytes
    kind: str
    pack: PackFile | None = None
    entry: PackEntry | None = None
    path: Path | None = None


class ObjectDirectory:
    def __init__(self) -> None:
        self.locations_by_oid: dict[bytes, list[ObjectLocation]] = {}
        self.loose_object_dirs: list[Path] = []

    def add_pack(self, pack: PackFile) -> None:
        for entry in pack.entries:
            if entry.oid is None:
                continue
            location = ObjectLocation(
                oid=entry.oid,
                kind="pack",
                pack=pack,
                entry=entry,
            )
            self.locations_by_oid.setdefault(entry.oid, []).append(location)

    def add_loose_dir(self, objects_dir: Path) -> None:
        objects_dir = Path(objects_dir)
        if objects_dir.is_dir() and objects_dir not in self.loose_object_dirs:
            self.loose_object_dirs.append(objects_dir)

    def locate_pack(self, oid: bytes) -> ObjectLocation | None:
        locations = self.locations_by_oid.get(oid)
        return locations[0] if locations else None

    def loose_path(self, oid: bytes) -> Path | None:
        relative = Path(oid[:2].hex()) / oid[2:].hex()
        for objects_dir in self.loose_object_dirs:
            candidate = objects_dir / relative
            if candidate.is_file():
                return candidate
        return None

    def locate(self, oid: bytes) -> ObjectLocation | None:
        location = self.locate_pack(oid)
        if location is not None:
            return location
        path = self.loose_path(oid)
        if path is not None:
            return ObjectLocation(oid=oid, kind="loose", path=path)
        return None


class PackIndexer:
    def __init__(self, verify_checksums: bool = True) -> None:
        self.verify_checksums = verify_checksums
        self.packs: list[PackFile] = []
        self.directory = ObjectDirectory()
        self._pack_paths: set[str] = set()
        self.scope_pack_paths: set[str] = set()
        self._graph: tuple[
            dict[BaseKey, PackEntry],
            dict[BaseKey, PackFile],
            dict[BaseKey, BaseKey | None],
            dict[BaseKey, list[BaseKey]],
        ] | None = None
        self._recovery_handles: dict[str, Any] = {}

    def add_pack_file(
        self,
        path: str | Path,
        *,
        scope: bool = True,
        include_siblings: bool = True,
    ) -> PackFile:
        from .pack import infer_pack_and_idx
        pack_path, _ = infer_pack_and_idx(path)
        pack = open_pack(pack_path, verify_checksums=self.verify_checksums)
        self._add_pack(pack, scope=scope)

        if include_siblings:
            for sibling in sorted(pack_path.parent.glob("*.pack")):
                if sibling.resolve() == pack_path.resolve():
                    continue
                if str(sibling.resolve()) in self._pack_paths:
                    continue
                sibling_pack = open_pack(
                    sibling, verify_checksums=self.verify_checksums
                )
                self._add_pack(sibling_pack, scope=False)

        return pack

    def add_repository(self, path: str | Path) -> None:
        root = Path(path).resolve()
        pack_dirs: list[Path] = []
        for candidate in (
            root / "objects" / "pack",
            root / ".git" / "objects" / "pack",
            root,
        ):
            if candidate.is_dir() and any(candidate.glob("*.pack")):
                pack_dirs.append(candidate)

        seen_dirs: set[Path] = set()
        for pack_dir in pack_dirs:
            if pack_dir.resolve() in seen_dirs:
                continue
            seen_dirs.add(pack_dir.resolve())
            objects_dir = pack_dir.parent
            self.directory.add_loose_dir(objects_dir)
            for pack_path in sorted(pack_dir.glob("*.pack")):
                if str(pack_path.resolve()) in self._pack_paths:
                    self.scope_pack_paths.add(str(pack_path.resolve()))
                    continue
                pack = open_pack(
                    pack_path, verify_checksums=self.verify_checksums
                )
                self._add_pack(pack, scope=True)

        if not self.packs:
            raise DependencyError(f"no pack files found under repository path: {root}")

    def _add_pack(self, pack: PackFile, *, scope: bool) -> None:
        resolved = str(pack.path.resolve())
        if resolved in self._pack_paths:
            if scope:
                self.scope_pack_paths.add(resolved)
            return
        self._pack_paths.add(resolved)
        self.packs.append(pack)
        self.directory.add_pack(pack)
        objects_dir = pack.path.parent.parent
        if objects_dir.name == "objects":
            self.directory.add_loose_dir(objects_dir)
        if scope:
            self.scope_pack_paths.add(resolved)

    def recover(self) -> IndexReport:
        try:
            return self._recover_impl()
        finally:
            for handle in self._recovery_handles.values():
                handle.close()
            self._recovery_handles.clear()

    def _recover_impl(self) -> IndexReport:
        started = time.perf_counter()
        scope_keys = self._scope_keys()
        nodes, node_pack, base_map, children = self._build_graph()
        self._graph = (nodes, node_pack, base_map, children)
        order = self._dependency_order(nodes, base_map, children, node_pack)
        self._recovery_handles.clear()

        records_by_key: dict[BaseKey, Record] = {}
        computed_oids: dict[BaseKey, bytes] = {}
        depth_by_key: dict[BaseKey, int] = {}

        max_decompressed = 0
        max_object = 0
        total_decompressed = 0
        total_object = 0

        stream_key: BaseKey | None = None
        stream_content: bytes | bytearray | None = None
        stream_type: str | None = None

        for global_order, key in enumerate(order):
            entry = nodes[key]
            pack = node_pack[key]
            base_key = base_map[key]

            if base_key is not None and base_key[0] == "pack":
                depth_by_key[key] = depth_by_key.get(base_key, 0) + 1
            elif entry.raw_type in DELTA_TYPES:
                depth_by_key[key] = 1
            else:
                depth_by_key[key] = 0

            if base_key != stream_key:
                stream_key = None
                stream_content = None
                stream_type = None

            cached_base = None
            cached_type = None
            if (
                entry.raw_type in DELTA_TYPES
                and base_key is not None
                and base_key[0] == "pack"
                and base_key == stream_key
                and stream_content is not None
                and stream_type is not None
            ):
                cached_base = stream_content
                cached_type = stream_type

            record, content, object_type = self._recover_node(
                key=key,
                entry=entry,
                pack=pack,
                base_key=base_key,
                cached_base=cached_base,
                cached_base_type=cached_type,
                records_by_key=records_by_key,
                computed_oids=computed_oids,
                depth=depth_by_key[key],
                global_order=global_order,
            )

            records_by_key[key] = record
            computed_oids[key] = bytes.fromhex(record.oid)
            max_decompressed = max(max_decompressed, record.decompressed_length)
            max_object = max(max_object, record.object_length)
            total_decompressed += record.decompressed_length
            total_object += record.object_length

            stream_key = key
            stream_content = content
            stream_type = object_type

        output_records = [
            records_by_key[key]
            for key in order
            if key in scope_keys
        ]
        for output_order, record in enumerate(output_records):
            record.order = output_order

        max_decompressed = max(
            (record.decompressed_length for record in output_records), default=0
        )
        max_object = max(
            (record.object_length for record in output_records), default=0
        )
        total_decompressed = sum(
            record.decompressed_length for record in output_records
        )
        total_object = sum(record.object_length for record in output_records)

        elapsed = time.perf_counter() - started
        loaded_bytes = sum(pack.size for pack in self.packs)
        scope_bytes = sum(
            pack.size
            for pack in self.packs
            if str(pack.path.resolve()) in self.scope_pack_paths
        )

        try:
            return IndexReport(
                records=output_records,
                packs=self.packs,
                scope_pack_paths=sorted(self.scope_pack_paths),
                elapsed_seconds=elapsed,
                loaded_bytes=loaded_bytes,
                scope_bytes=scope_bytes,
                max_decompressed_length=max_decompressed,
                max_object_length=max_object,
                total_decompressed_bytes=total_decompressed,
                total_object_bytes=total_object,
            )
        finally:
            for handle in self._recovery_handles.values():
                handle.close()
            self._recovery_handles.clear()

    def _inflate_entry(self, entry: PackEntry, pack: PackFile) -> bytes:
        key = str(pack.path.resolve())
        handle = self._recovery_handles.get(key)
        if handle is None:
            handle = pack.path.open("rb", buffering=0)
            self._recovery_handles[key] = handle
        return inflate_entry_handle(handle, entry)

    def _scope_keys(self) -> set[BaseKey]:
        keys: set[BaseKey] = set()
        for pack in self.packs:
            if str(pack.path.resolve()) in self.scope_pack_paths:
                for entry in pack.entries:
                    keys.add(("pack", str(pack.path.resolve()), entry.offset))
        return keys

    def _pack_key(self, pack: PackFile, entry: PackEntry) -> PackKey:
        return ("pack", str(pack.path.resolve()), entry.offset)

    def _build_graph(
        self,
    ) -> tuple[
        dict[BaseKey, PackEntry],
        dict[BaseKey, PackFile],
        dict[BaseKey, BaseKey | None],
        dict[BaseKey, list[BaseKey]],
    ]:
        nodes: dict[BaseKey, PackEntry] = {}
        node_pack: dict[BaseKey, PackFile] = {}
        base_map: dict[BaseKey, BaseKey | None] = {}
        children: dict[BaseKey, list[BaseKey]] = {}
        missing: list[tuple[PackFile, PackEntry, bytes]] = []

        for pack in self.packs:
            if pack.duplicate_oids and str(pack.path.resolve()) in self.scope_pack_paths:
                raise DuplicateObjectError(
                    f"duplicate object ids in indexed pack {pack.path}: "
                    + ", ".join(oid.hex() for oid in pack.duplicate_oids)
                )

            for entry in pack.entries:
                key = self._pack_key(pack, entry)
                nodes[key] = entry
                node_pack[key] = pack

                if entry.raw_type in RESOLVED_TYPE_NAMES:
                    base_key: BaseKey | None = None
                elif entry.raw_type == TYPE_OFS_DELTA:
                    if entry.base_offset is None:
                        raise ChainIntegrityError(
                            f"OFS delta at {pack.path}:{entry.offset} lacks offset"
                        )
                    if entry.base_offset not in pack.by_offset:
                        raise ChainIntegrityError(
                            f"OFS delta at {pack.path}:{entry.offset} points to "
                            f"missing object offset {entry.base_offset}"
                        )
                    base_key = ("pack", str(pack.path.resolve()), entry.base_offset)
                else:
                    assert entry.base_oid is not None
                    location = self.directory.locate(entry.base_oid)
                    if location is None:
                        missing.append((pack, entry, entry.base_oid))
                        base_key = ("missing", entry.base_oid.hex())
                    elif location.kind == "pack" and location.pack and location.entry:
                        base_key = self._pack_key(location.pack, location.entry)
                    else:
                        base_key = ("loose", entry.base_oid.hex())

                base_map[key] = base_key
                if base_key is not None and base_key[0] == "pack":
                    children.setdefault(base_key, []).append(key)

        if missing:
            details = "; ".join(
                f"{oid.hex()} referenced at {pack.path}:{entry.offset}"
                for pack, entry, oid in missing
            )
            raise DependencyError(f"missing delta base objects: {details}")

        return nodes, node_pack, base_map, children

    def _pack_sort_index(self) -> dict[str, int]:
        return {
            str(pack.path.resolve()): index for index, pack in enumerate(self.packs)
        }

    def _sort_key(self, key: BaseKey, pack_index: dict[str, int]) -> tuple[int, int]:
        if key[0] == "pack":
            return pack_index.get(key[1], 1_000_000), int(key[2])
        return 1_000_000, 0

    def _dependency_order(
        self,
        nodes: dict[BaseKey, PackEntry],
        base_map: dict[BaseKey, BaseKey | None],
        children: dict[BaseKey, list[BaseKey]],
        node_pack: dict[BaseKey, PackFile],
    ) -> list[BaseKey]:
        pack_index = self._pack_sort_index()

        indegree: dict[BaseKey, int] = {key: 0 for key in nodes}
        for key, base_key in base_map.items():
            if base_key is not None and base_key[0] == "pack" and base_key in nodes:
                indegree[key] += 1

        heap: list[tuple[tuple[int, int], BaseKey]] = [
            (self._sort_key(key, pack_index), key)
            for key, degree in indegree.items()
            if degree == 0
        ]
        heapq.heapify(heap)
        kahn_order: list[BaseKey] = []
        while heap:
            _, key = heapq.heappop(heap)
            kahn_order.append(key)
            for child in children.get(key, []):
                indegree[child] -= 1
                if indegree[child] == 0:
                    heapq.heappush(
                        heap, (self._sort_key(child, pack_index), child)
                    )

        if len(kahn_order) != len(nodes):
            cyclic = [key for key, degree in indegree.items() if degree > 0]
            rendered = ", ".join(self._render_key(key, node_pack) for key in cyclic[:10])
            raise ChainIntegrityError(f"delta dependency cycle detected: {rendered}")

        roots = [
            key
            for key, base_key in base_map.items()
            if base_key is None
            or base_key[0] != "pack"
            or base_key not in nodes
        ]
        roots.sort(key=lambda key: self._sort_key(key, pack_index))

        order: list[BaseKey] = []
        visited: set[BaseKey] = set()
        for root in roots:
            stack = [root]
            while stack:
                key = stack.pop()
                if key in visited:
                    continue
                visited.add(key)
                order.append(key)
                child_keys = sorted(
                    children.get(key, []),
                    key=lambda child: self._sort_key(child, pack_index),
                    reverse=True,
                )
                stack.extend(child_keys)

        if len(order) != len(nodes):
            raise ChainIntegrityError("delta dependency graph could not be ordered")
        return order

    def _render_key(self, key: BaseKey, node_pack: dict[BaseKey, PackFile]) -> str:
        if key[0] == "pack":
            pack = node_pack.get(key)
            path = str(pack.path) if pack else key[1]
            return f"{path}:{key[2]}"
        return str(key)

    def _verify_oid(
        self,
        entry: PackEntry,
        content: bytes | bytearray,
        object_type: str,
    ) -> bytes:
        oid = git_object_id(object_type, content)
        if entry.oid is not None and oid != entry.oid:
            expected = entry.oid.hex()
            actual = oid.hex()
            raise ChainIntegrityError(
                f"recovered object id mismatch at {entry.offset}: "
                f"expected {expected}, computed {actual}"
            )
        return oid

    def _recover_node(
        self,
        *,
        key: BaseKey,
        entry: PackEntry,
        pack: PackFile,
        base_key: BaseKey | None,
        cached_base: bytes | bytearray | None,
        cached_base_type: str | None,
        records_by_key: dict[BaseKey, Record],
        computed_oids: dict[BaseKey, bytes],
        depth: int,
        global_order: int,
    ) -> tuple[Record, bytes | bytearray, str]:
        if entry.raw_type in DELTA_TYPES:
            if cached_base is not None and cached_base_type is not None:
                base_content = cached_base
                object_type = cached_base_type
            else:
                base_content, object_type = self._load_base(base_key)

            delta_payload = self._inflate_entry(entry, pack)
            content = apply_delta(base_content, delta_payload)
            decompressed_length = len(delta_payload)
        else:
            content = self._inflate_entry(entry, pack)
            object_type = RESOLVED_TYPE_NAMES[entry.raw_type]
            decompressed_length = len(content)

        oid = self._verify_oid(entry, content, object_type)
        record = self._make_record(
            entry=entry,
            pack=pack,
            key=key,
            base_key=base_key,
            object_type=object_type,
            decompressed_length=decompressed_length,
            object_length=len(content),
            oid=oid,
            depth=depth,
            global_order=global_order,
            records_by_key=records_by_key,
            computed_oids=computed_oids,
        )
        return record, content, object_type

    def _load_base(self, base_key: BaseKey | None) -> tuple[bytes | bytearray, str]:
        if base_key is None:
            raise ChainIntegrityError("delta has no base dependency")
        if base_key[0] == "loose":
            oid = bytes.fromhex(base_key[1])
            path = self.directory.loose_path(oid)
            if path is None:
                raise DependencyError(f"missing loose base object {base_key[1]}")
            object_type, content, _ = read_loose_object(path)
            return content, object_type
        if base_key[0] == "missing":
            raise DependencyError(f"missing delta base object {base_key[1]}")
        if base_key[0] != "pack":
            raise DependencyError(f"unknown base dependency {base_key!r}")
        return self._reconstruct_pack_chain(base_key)

    def _reconstruct_pack_chain(
        self, target_key: BaseKey
    ) -> tuple[bytearray | bytes, str]:
        if self._graph is None:
            raise ChainIntegrityError("dependency graph has not been built")
        nodes, node_pack, base_map, _ = self._graph
        chain_keys: list[BaseKey] = []
        current: BaseKey | None = target_key
        while current is not None and current[0] == "pack":
            chain_keys.append(current)
            current = base_map.get(current)
        chain_keys.reverse()
        if not chain_keys:
            raise ChainIntegrityError(f"cannot reconstruct pack chain {target_key}")

        first_key = chain_keys[0]
        first_entry = nodes[first_key]
        first_pack = node_pack[first_key]
        external_base = current

        if first_entry.raw_type not in DELTA_TYPES:
            content = self._inflate_entry(first_entry, first_pack)
            object_type = RESOLVED_TYPE_NAMES[first_entry.raw_type]
            self._verify_oid(first_entry, content, object_type)
        else:
            if external_base is not None and external_base[0] == "loose":
                base_content, object_type = self._load_base(external_base)
            elif external_base is None:
                raise ChainIntegrityError(f"chain root {first_key} is a delta without base")
            else:
                raise DependencyError(f"missing chain base {external_base}")
            delta_payload = self._inflate_entry(first_entry, first_pack)
            content = apply_delta(base_content, delta_payload)
            self._verify_oid(first_entry, content, object_type)

        for key in chain_keys[1:]:
            entry = nodes[key]
            pack = node_pack[key]
            delta_payload = self._inflate_entry(entry, pack)
            content = apply_delta(content, delta_payload)
            self._verify_oid(entry, content, object_type)

        return content, object_type

    def _make_record(
        self,
        *,
        entry: PackEntry,
        pack: PackFile,
        key: BaseKey,
        base_key: BaseKey | None,
        object_type: str,
        decompressed_length: int,
        object_length: int,
        oid: bytes,
        depth: int,
        global_order: int,
        records_by_key: dict[BaseKey, Record],
        computed_oids: dict[BaseKey, bytes],
    ) -> Record:
        base = None
        base_kind = None
        base_oid = None
        base_offset = None
        base_pack = None

        if entry.raw_type == TYPE_OFS_DELTA:
            base_kind = "ofs"
            base_offset = entry.base_offset
            base_pack = str(pack.path)
            base_entry = pack.by_offset.get(entry.base_offset or -1)
            if base_entry is not None:
                base_oid_bytes = base_entry.oid or computed_oids.get(
                    ("pack", str(pack.path.resolve()), entry.base_offset)
                )
                if base_oid_bytes is not None:
                    base_oid = base_oid_bytes.hex()
            base = f"offset:{entry.base_offset}"
            if base_oid:
                base = base_oid
        elif entry.raw_type == 7:
            base_kind = "ref"
            base_oid = entry.base_oid.hex() if entry.base_oid else None
            base = base_oid
            location = self.directory.locate(entry.base_oid or b"")
            if location is not None:
                if location.kind == "pack" and location.pack:
                    base_pack = str(location.pack.path)
                elif location.path:
                    base_pack = str(location.path)
        else:
            base_kind = "root"

        return Record(
            oid=oid.hex(),
            pack=str(pack.path),
            pack_id=pack.pack_id,
            offset=entry.offset,
            physical_index=entry.index,
            order=global_order,
            raw_type=entry.raw_type,
            pack_type=entry.pack_type,
            type=object_type,
            decompressed_length=decompressed_length,
            object_length=object_length,
            base=base,
            base_kind=base_kind,
            base_oid=base_oid,
            base_offset=base_offset,
            base_pack=base_pack,
            chain_depth=depth,
            committed=True,
            sha1_verified=True,
            checksum_verified=pack.pack_checksum_valid,
        )


def index_pack(
    path: str | Path,
    *,
    verify_checksums: bool = True,
) -> IndexReport:
    indexer = PackIndexer(verify_checksums=verify_checksums)
    indexer.add_pack_file(path, scope=True, include_siblings=True)
    return indexer.recover()


def index_repository(path: str | Path) -> IndexReport:
    indexer = PackIndexer()
    indexer.add_repository(path)
    return indexer.recover()

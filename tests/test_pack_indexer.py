from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

from pack_indexer.cli import main as cli_main
from pack_indexer.errors import (
    ChainIntegrityError,
    DependencyError,
    DuplicateObjectError,
    ChecksumError,
    PackFormatError,
)
from pack_indexer.pack import PACK_MAGIC, git_object_id
from pack_indexer.repository import index_pack, index_repository
from tests.pack_factory import (
    PackBuilder,
    BuiltObject,
    encode_ofs_distance,
    encode_size_header,
    literal_delta,
)

ROOT = Path(__file__).resolve().parents[1]
BUNDLED_PACK = ROOT / ".git" / "objects" / "pack" / (
    "pack-243a1ad324bede9b3b05f9e1e9aeb88d8e196198.pack"
)


def write_raw_pack(path: Path, entries: list[dict]) -> None:
    chunks = [PACK_MAGIC, (2).to_bytes(4, "big"), len(entries).to_bytes(4, "big")]
    offset = 12
    offsets: list[int] = []
    for entry in entries:
        offsets.append(offset)
        dependency = entry.get("dependency", b"")
        if entry.get("ofs_distance") is not None:
            dependency = encode_ofs_distance(entry["ofs_distance"])
        header = encode_size_header(entry["raw_type"], len(entry["payload"]))
        packed = zlib.compress(entry["payload"], level=6)
        block = header + dependency + packed
        chunks.append(block)
        offset += len(block)
    prefix = b"".join(chunks)
    path.write_bytes(prefix + __import__("hashlib").sha1(prefix).digest())


class PackIndexerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def test_bundled_repository_pack_matches_known_objects(self) -> None:
        if not BUNDLED_PACK.is_file():
            self.skipTest("bundled fixture pack is not present")
        report = index_pack(BUNDLED_PACK)
        by_oid = {record.oid: record for record in report.records}
        self.assertEqual(
            sorted(by_oid),
            [
                "46733f1a8bbd47a647a2cf49a1bc6e3e4406680f",
                "6ccce1a6d9a95b3311b0b3c951fb3c52d2da9b1a",
                "ce6865ff6b836ee631e8e2016c0a2a0f108ebbc4",
            ],
        )
        self.assertEqual(
            by_oid["46733f1a8bbd47a647a2cf49a1bc6e3e4406680f"].type, "commit"
        )
        self.assertEqual(
            by_oid["46733f1a8bbd47a647a2cf49a1bc6e3e4406680f"].object_length, 265
        )
        self.assertEqual(
            by_oid["ce6865ff6b836ee631e8e2016c0a2a0f108ebbc4"].type, "blob"
        )
        self.assertEqual(
            by_oid["ce6865ff6b836ee631e8e2016c0a2a0f108ebbc4"].object_length, 49
        )
        self.assertTrue(all(record.sha1_verified for record in report.records))

    def test_ofs_chain_outputs_type_length_and_base_in_order(self) -> None:
        builder = PackBuilder(self.dir, "ofs-chain")
        base = b"base line\n" * 120
        first_target = b"first recovered object\n" * 80
        second_target = b"second recovered object\n" * 70
        base_oid = builder.add_root("blob", base)
        first_oid = builder.add_ofs_delta("blob", first_target, 0)
        second_delta = literal_delta(len(first_target), second_target)
        second_oid = builder.add_ofs_delta(
            "blob", second_target, 1, delta=second_delta
        )
        built = builder.build()

        report = index_pack(built.pack_path)
        self.assertEqual([record.oid for record in report.records], [
            base_oid.hex(),
            first_oid.hex(),
            second_oid.hex(),
        ])

        root, first, second = report.records
        self.assertEqual(root.type, "blob")
        self.assertEqual(root.decompressed_length, len(base))
        self.assertEqual(root.object_length, len(base))
        self.assertIsNone(root.base)

        self.assertEqual(first.pack_type, "ofs-delta")
        self.assertEqual(first.type, "blob")
        self.assertEqual(first.decompressed_length, len(first_delta := literal_delta(len(base), first_target)))
        self.assertEqual(first.object_length, len(first_target))
        self.assertEqual(first.base, base_oid.hex())
        self.assertEqual(first.base_kind, "ofs")
        self.assertEqual(first.base_offset, built.objects[0].offset)
        self.assertEqual(first.chain_depth, 1)

        self.assertEqual(second.decompressed_length, len(second_delta))
        self.assertEqual(second.object_length, len(second_target))
        self.assertEqual(second.base, first_oid.hex())
        self.assertEqual(second.base_offset, built.objects[1].offset)
        self.assertEqual(second.chain_depth, 2)
        self.assertTrue(all(record.committed for record in report.records))

    def test_ref_delta_cross_pack_waits_for_and_confirms_base(self) -> None:
        base_dir = self.dir / "packs"
        base_dir.mkdir()
        base_content = b"cross-pack base content\n" * 100
        target_content = b"cross-pack recovered target\n" * 90

        base_builder = PackBuilder(base_dir, "aaaa-base")
        base_oid = base_builder.add_root("blob", base_content)
        base_built = base_builder.build()

        delta_builder = PackBuilder(base_dir, "bbbb-ref")
        target_oid = delta_builder.add_ref_delta(
            "blob", target_content, base_oid, base_content
        )
        delta_built = delta_builder.build()

        single_report = index_pack(delta_built.pack_path)
        self.assertEqual(len(single_report.records), 1)
        record = single_report.records[0]
        self.assertEqual(record.oid, target_oid.hex())
        self.assertEqual(record.base_oid, base_oid.hex())
        self.assertEqual(record.base_kind, "ref")
        self.assertEqual(Path(record.base_pack), base_built.pack_path)
        self.assertEqual(record.object_length, len(target_content))
        self.assertEqual(len(single_report.packs), 2)
        self.assertTrue(all(pack.pack_checksum_valid for pack in single_report.packs))

        repository_report = index_repository(base_dir)
        self.assertEqual(
            [record.oid for record in repository_report.records],
            [base_oid.hex(), target_oid.hex()],
        )
        self.assertEqual(repository_report.records[1].base, base_oid.hex())

    def test_reordered_ref_delta_is_scheduled_after_later_base(self) -> None:
        builder = PackBuilder(self.dir, "reordered-ref")
        base_content = b"later physical base\n" * 50
        target_content = b"earlier physical delta target\n" * 40
        base_oid = git_object_id("blob", base_content)
        target_oid = builder.add_ref_delta(
            "blob", target_content, base_oid, base_content
        )
        builder.add_root("blob", base_content)
        built = builder.build()

        report = index_pack(built.pack_path)
        self.assertEqual(
            [record.oid for record in report.records],
            [base_oid.hex(), target_oid.hex()],
        )
        delta_record = report.records[1]
        self.assertEqual(delta_record.physical_index, 0)
        self.assertEqual(delta_record.base_oid, base_oid.hex())
        self.assertLess(report.records[0].order, delta_record.order)

    def test_ref_delta_can_confirm_loose_base(self) -> None:
        objects_dir = self.dir / "objects"
        pack_dir = objects_dir / "pack"
        pack_dir.mkdir(parents=True)
        base_content = b"loose object base\n" * 60
        base_oid = git_object_id("blob", base_content)
        loose_path = objects_dir / base_oid[:2].hex() / base_oid[2:].hex()
        loose_path.parent.mkdir(parents=True)
        loose_header = f"blob {len(base_content)}\0".encode("ascii")
        loose_path.write_bytes(zlib.compress(loose_header + base_content))

        target_content = b"delta against loose base\n" * 50
        builder = PackBuilder(pack_dir, "loose-ref")
        target_oid = builder.add_ref_delta(
            "blob", target_content, base_oid, base_content
        )
        built = builder.build()

        report = index_pack(built.pack_path)
        self.assertEqual(len(report.records), 1)
        record = report.records[0]
        self.assertEqual(record.oid, target_oid.hex())
        self.assertEqual(record.base_kind, "ref")
        self.assertEqual(record.base_oid, base_oid.hex())
        self.assertEqual(Path(record.base_pack), loose_path)
        self.assertEqual(record.object_length, len(target_content))

    def test_long_chain_keeps_dependency_order(self) -> None:
        builder = PackBuilder(self.dir, "long-chain")
        previous = b"chain root\n" * 32
        current = previous
        builder.add_root("blob", current)
        chain_length = 800
        for index in range(1, chain_length + 1):
            current = f"chain object {index:05d}\n".encode() * 24
            delta = literal_delta(len(previous), current)
            builder.add_ofs_delta("blob", current, index - 1, delta=delta)
            previous = current
        built = builder.build()

        report = index_pack(built.pack_path)
        self.assertEqual(len(report.records), chain_length + 1)
        self.assertEqual(report.records[-1].chain_depth, chain_length)
        offsets = [record.offset for record in report.records]
        self.assertEqual(offsets[0], built.objects[0].offset)
        for previous_record, record in zip(report.records, report.records[1:]):
            self.assertEqual(record.base, previous_record.oid)

    def test_missing_cross_pack_base_is_rejected(self) -> None:
        builder = PackBuilder(self.dir, "missing-base")
        target = b"orphan delta target" * 20
        builder.add_ref_delta(
            "blob", target, b"\x11" * 20, b"unrelated base" * 10
        )
        built = builder.build()
        with self.assertRaises(DependencyError):
            index_pack(built.pack_path)

        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = cli_main([str(built.pack_path), "--format", "jsonl"])
        self.assertEqual(exit_code, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("missing delta base", stderr.getvalue())

    def test_broken_ofs_offset_is_rejected(self) -> None:
        base = b"broken offset base\n" * 20
        target = b"broken offset target\n" * 20
        delta = literal_delta(len(base), target)
        root_payload = base
        root_header = encode_size_header(3, len(root_payload))
        root_block = root_header + zlib.compress(root_payload)
        root_offset = 12
        delta_offset = root_offset + len(root_block)
        entries = [
            {"raw_type": 3, "payload": root_payload},
            {
                "raw_type": 6,
                "payload": delta,
                "ofs_distance": delta_offset - 5,
            },
        ]
        pack_path = self.dir / "broken-ofs.pack"
        write_raw_pack(pack_path, entries)
        with self.assertRaises(ChainIntegrityError):
            index_pack(pack_path)

    def test_cyclic_ref_chain_is_rejected(self) -> None:
        builder = PackBuilder(self.dir, "cycle")
        oid_a = git_object_id("blob", b"cycle-a")
        oid_b = git_object_id("blob", b"cycle-b")
        builder.add_ref_delta("blob", b"cycle-a", oid_b, b"cycle-b", delta=b"")
        builder.add_ref_delta("blob", b"cycle-b", oid_a, b"cycle-a", delta=b"")
        built = builder.build()
        with self.assertRaises(ChainIntegrityError) as context:
            index_pack(built.pack_path)
        self.assertIn("cycle", str(context.exception).lower())

    def test_duplicate_oid_in_one_pack_is_rejected(self) -> None:
        builder = PackBuilder(self.dir, "duplicate")
        content = b"duplicated object content\n" * 20
        builder.add_root("blob", content)
        builder.add_root("blob", content)
        built = builder.build()
        with self.assertRaises(DuplicateObjectError):
            index_pack(built.pack_path)

    def test_pack_trailer_tampering_is_rejected(self) -> None:
        builder = PackBuilder(self.dir, "tampered")
        builder.add_root("blob", b"tamper me\n" * 50)
        built = builder.build()
        data = bytearray(built.pack_path.read_bytes())
        data[-1] ^= 0xFF
        built.pack_path.write_bytes(data)
        with self.assertRaises(ChecksumError):
            index_pack(built.pack_path)

    def test_wrong_index_oid_is_detected_after_recovery(self) -> None:
        builder = PackBuilder(self.dir, "wrong-oid")
        content = b"index identity fixture\n" * 40
        correct_oid = builder.add_root("blob", content)
        built = builder.build(write_idx=False)
        wrong_oid = b"\x22" * 20
        builder._write_idx(
            built.idx_path,
            [BuiltObject(oid=wrong_oid, offset=built.objects[0].offset, raw_type=3, payload_length=len(content))],
        )
        with self.assertRaises(ChainIntegrityError) as context:
            index_pack(built.pack_path)
        self.assertIn("object id mismatch", str(context.exception))
        self.assertEqual(correct_oid, git_object_id("blob", content))

    def test_cli_jsonl_records_contain_required_fields(self) -> None:
        builder = PackBuilder(self.dir, "cli")
        base = b"cli base\n" * 30
        target = b"cli target\n" * 30
        base_oid = builder.add_root("blob", base)
        target_oid = builder.add_ofs_delta("blob", target, 0)
        built = builder.build()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = cli_main([str(built.pack_path), "--format", "jsonl"])
        self.assertEqual(exit_code, 0)
        records = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual([record["oid"] for record in records], [
            base_oid.hex(),
            target_oid.hex(),
        ])
        for record in records:
            self.assertIn("type", record)
            self.assertIn("decompressed_length", record)
            self.assertIn("base", record)
            self.assertTrue(record["sha1_verified"])


if __name__ == "__main__":
    unittest.main()

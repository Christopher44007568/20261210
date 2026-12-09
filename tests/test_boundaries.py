"""Tail-segment, binary-boundary and large-input coverage."""
import os
import unittest

import _paths  # noqa: F401

from multiscan import Scanner, reference_scan


class TailAndBoundaries(unittest.TestCase):
    def test_match_ending_on_final_byte_for_every_length(self):
        for length in range(1, 80):
            pattern = b"Q" * length
            # Pattern ends exactly at the last byte, with varied prefix.
            for prefix in (b"", b"x", b"x" * 64, b"\x00" * 17):
                data = prefix + pattern
                with Scanner([pattern]) as sc:
                    got = [tuple(h) for h in sc.scan(data)]
                expected_start = len(prefix)
                self.assertIn((0, expected_start, len(data)), got,
                              f"length={length} prefix={prefix!r} got={got}")
                self.assertEqual(got, reference_scan([pattern], data))

    def test_marker_in_last_16_bytes_of_large_buffer(self):
        marker = b"TAIL_MARKER_0126"
        data = os.urandom(200_000)
        data = data[:len(data) - len(marker)] + marker
        patterns = [b"noise_pattern_xyz", marker, b"another"]
        with Scanner(patterns) as sc:
            got = [tuple(h) for h in sc.scan(data)]
        self.assertIn((1, len(data) - len(marker), len(data)), got)
        self.assertEqual(got, reference_scan(patterns, data))

    def test_markers_near_every_block_like_offset(self):
        marker = b"BLOCKBOUND"
        data = bytearray(b"." * 50_000)
        # Place markers at offsets that stress 4-byte signature / tail logic.
        for offset in (0, 1, 2, 3, 4, 7, 8, 15, 16, 31, 32, 63, 64,
                       4093, 4094, 4095, 4096, 4097, 65535, 65536,
                       len(data) - len(marker)):
            data[offset:offset + len(marker)] = marker
        patterns = [marker, b"BLOCKBO", b"LOCKBOUND"]
        raw = bytes(data)
        with Scanner(patterns) as sc:
            got = [tuple(h) for h in sc.scan(raw)]
        self.assertEqual(got, reference_scan(patterns, raw))

    def test_binary_input_roundtrip(self):
        data = bytes(range(256)) * 4
        patterns = [bytes([i, i + 1]) for i in range(0, 255, 7)]
        patterns += [b"\xff\xfe\xfd", b"\x00\x00", bytes(range(16))]
        with Scanner(patterns) as sc:
            got = [tuple(h) for h in sc.scan(data)]
        self.assertEqual(got, reference_scan(patterns, data))

    def test_utf8_multibyte_offsets_are_byte_offsets(self):
        text = "日本語テスト：multi"
        data = text.encode("utf-8")
        patterns = ["日本", "語テ", "multi", "："]
        specs = [(p.encode("utf-8"), 0) for p in patterns]
        with Scanner(specs) as sc:
            got = [tuple(h) for h in sc.scan(data)]
        self.assertEqual(got, reference_scan(specs, data))
        # Every reported span must decode to the exact pattern bytes.
        for pid, start, end in got:
            self.assertEqual(data[start:end], specs[pid][0])

    def test_no_input_length_cap(self):
        # 30 MiB input with a marker at both ends; the engine must accept the
        # full buffer and report the tail marker.
        marker = b"CAPLESS_MARKER"
        size = 30 * 1024 * 1024
        data = bytearray(b"a" * size)
        data[0:len(marker)] = marker
        data[size - len(marker):size] = marker
        with Scanner([marker]) as sc:
            got = [tuple(h) for h in sc.scan(bytes(data))]
        self.assertEqual(got, [
            (0, 0, len(marker)),
            (0, size - len(marker), size),
        ])


if __name__ == "__main__":
    unittest.main(verbosity=2)

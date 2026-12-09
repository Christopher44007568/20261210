from __future__ import annotations

import hashlib
import random
import unittest

from grpc_web_framer import (
    GrpcWebDecompressionError,
    GrpcWebFramer,
    GrpcWebMessage,
    InvalidGrpcWebFrameError,
    InvalidGrpcWebTextError,
    InvalidGrpcWebTrailerError,
    IncompleteGrpcWebStreamError,
    MissingGrpcWebTrailerError,
    encode_response,
    encode_trailer_frame,
    parse_chunks,
    parse_grpc_web_response,
)
from grpc_web_framer.codec import compress_message, encode_frame, encode_trailer


def split_chunks(data: bytes, sizes: list[int] | int) -> list[bytes]:
    if isinstance(sizes, int):
        sizes = [sizes]
    chunks: list[bytes] = []
    position = 0
    size_index = 0
    while position < len(data):
        size = sizes[size_index % len(sizes)]
        size_index += 1
        chunks.append(data[position:position + size])
        position += size
    return chunks


def parse_with_splits(data: bytes, size: int, encoding: str = "binary"):
    return parse_chunks(split_chunks(data, size), encoding=encoding)


class GrpcWebFramerTests(unittest.TestCase):
    def test_binary_multiple_messages_and_trailer(self) -> None:
        payloads = [
            b"",
            b"hello grpc-web",
            b"\x0a\x03abc\x12\x00",
            bytes((index * 37) & 0xFF for index in range(4096)),
        ]
        response = encode_response(
            payloads,
            status=0,
            trailer_headers=[
                ("x-request-id", "abc-123"),
                ("x-repeat", "one"),
                ("x-repeat", "two"),
            ],
        )
        result = parse_grpc_web_response(response)

        self.assertEqual([message.index for message in result.messages], [0, 1, 2, 3])
        self.assertEqual([message.content for message in result.messages], payloads)
        self.assertEqual(
            [message.frame_offset for message in result.messages],
            [0, 5, 24, 36],
        )
        self.assertEqual(result.trailer.status_code, 0)
        self.assertIsNone(result.trailer.grpc_message)
        self.assertEqual(result.trailer.get("x-request-id"), "abc-123")
        self.assertEqual(result.trailer.get_all("x-repeat"), ("one", "two"))
        self.assertTrue(response.endswith(result.trailer.raw))

    def test_every_fixed_chunk_size_matches_whole_response(self) -> None:
        payloads = [b"alpha", b"", b"beta" * 100, bytes(range(256))]
        response = encode_response(payloads, status=0, trailer_headers=[("x", "y")])
        expected = parse_grpc_web_response(response)

        for chunk_size in range(1, 65):
            with self.subTest(chunk_size=chunk_size):
                result = parse_with_splits(response, chunk_size)
                self.assertEqual(
                    [message.content for message in result.messages], payloads
                )
                self.assertEqual(
                    [message.frame_offset for message in result.messages],
                    [message.frame_offset for message in expected.messages],
                )
                self.assertEqual(result.trailer.raw, expected.trailer.raw)
                self.assertEqual(result.trailer.status_code, 0)

    def test_random_chunk_boundaries_are_equivalent(self) -> None:
        payloads = [random.Random(114).randbytes(2000) for _ in range(8)]
        response = encode_response(payloads, status=0)
        expected = parse_grpc_web_response(response)
        rng = random.Random(20261210)

        for trial in range(40):
            chunks: list[bytes] = []
            position = 0
            while position < len(response):
                size = rng.randint(1, 97)
                chunks.append(response[position:position + size])
                position += size
            result = parse_chunks(chunks)
            self.assertEqual(
                [message.content for message in result.messages],
                [message.content for message in expected.messages],
            )
            self.assertEqual(
                [message.frame_offset for message in result.messages],
                [message.frame_offset for message in expected.messages],
            )
            self.assertEqual(result.trailer.raw, expected.trailer.raw)
            self.assertEqual(len({message.index for message in result.messages}), 8)

    def test_text_base64_binary_equivalence_and_wrapped_whitespace(self) -> None:
        payloads = [b"text mode", b"\x00\x01\x02" * 100, b""]
        binary = encode_response(
            payloads, status=13, status_message="internal failure"
        )
        text = encode_response(payloads, text=True, status=13, status_message="internal failure")
        self.assertNotIn(b"\x00", text)

        result = parse_grpc_web_response(text, encoding="text")
        self.assertEqual([message.content for message in result.messages], payloads)
        self.assertEqual(result.trailer.status_code, 13)
        self.assertEqual(result.trailer.grpc_message, "internal failure")

        wrapped = b"\r\n".join(text[i:i + 76] for i in range(0, len(text), 76)) + b"\r\n"
        for chunk_size in (1, 2, 3, 4, 5, 17, 77):
            result = parse_with_splits(wrapped, chunk_size, encoding="text")
            self.assertEqual([message.content for message in result.messages], payloads)
            self.assertEqual(result.trailer.status_code, 13)

    def test_compression_algorithms_and_chunked_decompression(self) -> None:
        payload = b"gRPC-Web decompression boundary " * 200
        for algorithm in ("gzip", "zlib", "raw"):
            with self.subTest(algorithm=algorithm):
                response = encode_response([payload], compress=algorithm, status=0)
                whole = parse_grpc_web_response(response)
                self.assertTrue(whole.messages[0].compressed)
                self.assertEqual(whole.messages[0].content, payload)
                chunked = parse_with_splits(response, 7, encoding="binary")
                self.assertEqual(chunked.messages[0].content, payload)
                self.assertEqual(chunked.trailer.status_code, 0)

    def test_half_header_and_half_payload_wait_for_complete_frame(self) -> None:
        response = encode_response([b"half-frame"], status=0)
        framer = GrpcWebFramer()

        self.assertEqual(framer.feed(response[:5]), [])
        self.assertEqual(framer.feed(response[5:8]), [])
        events = framer.feed(response[8:])
        self.assertEqual(len(events), 2)
        message, trailer = events
        self.assertEqual(message.content, b"half-frame")
        self.assertEqual(trailer.status_code, 0)
        self.assertEqual(framer.finish().status_code, 0)

    def test_incomplete_header_error_offset_matches_whole_parse(self) -> None:
        response = encode_response([b"abc"], status=0)
        truncated = response[:3]
        with self.assertRaises(IncompleteGrpcWebStreamError) as whole:
            parse_grpc_web_response(truncated)
        self.assertEqual(whole.exception.offset, 0)
        self.assertEqual(whole.exception.missing_length, 2)

        framer = GrpcWebFramer()
        framer.feed(truncated)
        with self.assertRaises(IncompleteGrpcWebStreamError) as chunked:
            framer.finish()
        self.assertEqual(chunked.exception.offset, whole.exception.offset)
        self.assertEqual(chunked.exception.reason, whole.exception.reason)

    def test_incomplete_payload_reports_frame_start_and_length(self) -> None:
        frame = encode_frame(b"x" * 100)
        truncated = frame[:8]
        with self.assertRaises(IncompleteGrpcWebStreamError) as caught:
            parse_grpc_web_response(truncated)
        self.assertEqual(caught.exception.offset, 0)
        self.assertEqual(caught.exception.expected_length, 100)
        self.assertEqual(caught.exception.received_length, 3)
        self.assertEqual(caught.exception.missing_length, 97)

    def test_missing_trailer_is_not_success(self) -> None:
        response_without_trailer = encode_frame(b"only message")
        framer = GrpcWebFramer()
        events = framer.feed(response_without_trailer)
        self.assertEqual(len(events), 1)
        with self.assertRaises(MissingGrpcWebTrailerError) as caught:
            framer.finish()
        self.assertEqual(caught.exception.reason, "missing_trailer")

    def test_nonzero_grpc_status_is_returned_not_raised(self) -> None:
        response = encode_response(
            [b"partial"], status=14, status_message="unavailable"
        )
        result = parse_grpc_web_response(response)
        self.assertEqual(result.status_code, 14)
        self.assertEqual(result.trailer.grpc_message, "unavailable")
        self.assertEqual(result.messages[0].content, b"partial")

    def test_missing_grpc_status_in_trailer_raises(self) -> None:
        bad_trailer = encode_frame(b"x-foo: bar\r\n", trailer=True)
        response = encode_frame(b"message") + bad_trailer
        with self.assertRaises(InvalidGrpcWebTrailerError) as caught:
            parse_grpc_web_response(response)
        self.assertEqual(caught.exception.offset, 12)
        self.assertEqual(caught.exception.reason, "missing_grpc_status")

    def test_compressed_trailer_frame_0x81(self) -> None:
        trailer_payload = encode_trailer(
            [("x-trailer", "compressed-value")], status=0
        )
        compressed_trailer = compress_message(trailer_payload, "gzip")
        response = encode_frame(b"before compressed trailer") + encode_frame(
            compressed_trailer, trailer=True, compressed=True
        )
        whole = parse_grpc_web_response(response)
        self.assertEqual(whole.messages[0].content, b"before compressed trailer")
        self.assertEqual(whole.trailer.status_code, 0)
        self.assertEqual(whole.trailer.get("x-trailer"), "compressed-value")
        self.assertEqual(whole.trailer.raw, trailer_payload)

        chunked = parse_with_splits(response, 3)
        self.assertEqual(chunked.trailer.raw, trailer_payload)
        self.assertEqual(chunked.trailer.get("x-trailer"), "compressed-value")

    def test_text_rejects_bytes_after_terminal_padding(self) -> None:
        payload = b"padding-boundary!"
        binary = encode_response([payload], status=0)
        text = encode_response([payload], status=0, text=True)
        bad_text = text + b"AAAA"

        with self.assertRaises(InvalidGrpcWebTextError) as whole:
            parse_grpc_web_response(bad_text, encoding="text")
        self.assertEqual(whole.exception.reason, "data_after_base64_padding")
        self.assertEqual(whole.exception.offset, len(binary))

        for chunk_size in (1, 2, 3, 4, 7, 13, 64):
            framer = GrpcWebFramer(encoding="text")
            with self.assertRaises(InvalidGrpcWebTextError) as chunked:
                for chunk in split_chunks(bad_text, chunk_size):
                    framer.feed(chunk)
                framer.finish()
            self.assertEqual(chunked.exception.reason, whole.exception.reason)
            self.assertEqual(chunked.exception.offset, whole.exception.offset)

    def test_invalid_trailer_header_line_offset(self) -> None:
        bad_trailer = encode_frame(b"not-a-header\r\n", trailer=True)
        with self.assertRaises(InvalidGrpcWebTrailerError) as caught:
            parse_grpc_web_response(bad_trailer)
        self.assertEqual(caught.exception.offset, 5)

    def test_invalid_frame_header_byte(self) -> None:
        bad = b"\x02\x00\x00\x00\x00" + encode_trailer_frame(status=0)
        with self.assertRaises(InvalidGrpcWebFrameError) as caught:
            parse_grpc_web_response(bad)
        self.assertEqual(caught.exception.offset, 0)
        self.assertEqual(caught.exception.reason, "invalid_frame_header_byte")

    def test_abnormal_length_does_not_allocate_and_matches_chunks(self) -> None:
        bad = b"\x00" + (0xFFFFFFFF).to_bytes(4, "big") + b"abc"
        with self.assertRaises(IncompleteGrpcWebStreamError) as whole:
            parse_grpc_web_response(bad)
        self.assertEqual(whole.exception.offset, 0)
        self.assertEqual(whole.exception.expected_length, 0xFFFFFFFF)

        chunked_error: IncompleteGrpcWebStreamError | None = None
        framer = GrpcWebFramer()
        for chunk in split_chunks(bad, 2):
            framer.feed(chunk)
        try:
            framer.finish()
        except IncompleteGrpcWebStreamError as exc:
            chunked_error = exc
        self.assertIsNotNone(chunked_error)
        assert chunked_error is not None
        self.assertEqual(chunked_error.offset, whole.exception.offset)
        self.assertEqual(chunked_error.expected_length, 0xFFFFFFFF)

    def test_frame_length_limit_is_explicit(self) -> None:
        frame = b"\x00" + (65537).to_bytes(4, "big")
        with self.assertRaises(InvalidGrpcWebFrameError) as caught:
            parse_grpc_web_response(frame, max_frame_length=65536)
        self.assertEqual(caught.exception.reason, "frame_length_limit")

    def test_bytes_after_trailer_are_rejected(self) -> None:
        response = encode_response([b"ok"], status=0) + b"\x00\x00"
        with self.assertRaises(InvalidGrpcWebFrameError) as caught:
            parse_grpc_web_response(response)
        self.assertEqual(caught.exception.offset, len(response) - 2)

    def test_corrupt_compression_is_not_replaced_by_empty_message(self) -> None:
        bad_message = encode_frame(b"this is not a compressed payload", compressed=True)
        response = bad_message + encode_trailer_frame(status=0)
        with self.assertRaises(GrpcWebDecompressionError):
            parse_grpc_web_response(response)

        framer = GrpcWebFramer()
        with self.assertRaises(GrpcWebDecompressionError):
            for chunk in split_chunks(response, 3):
                framer.feed(chunk)

    def test_large_message_and_streaming_events(self) -> None:
        payload = hashlib.sha256(b"large-message").digest() * 4096
        response = encode_response([payload, payload], status=0)
        events = []
        framer = GrpcWebFramer()
        for chunk in split_chunks(response, 4096):
            events.extend(framer.feed(chunk))
        trailer = framer.finish()
        messages = [event for event in events if isinstance(event, GrpcWebMessage)]
        self.assertEqual([message.content for message in messages], [payload, payload])
        self.assertEqual(trailer.status_code, 0)
        self.assertEqual(len({message.frame_offset for message in messages}), 2)

    def test_bounded_logical_state_for_many_small_frames(self) -> None:
        payload = b"x" * 4096
        response = encode_response([payload] * 128, status=0)
        framer = GrpcWebFramer()
        max_buffered = 0
        message_events = 0
        for chunk in split_chunks(response, 1024):
            events = framer.feed(chunk)
            message_events += sum(isinstance(event, GrpcWebMessage) for event in events)
            max_buffered = max(max_buffered, framer.buffered_bytes)
        trailer = framer.finish()
        self.assertEqual(message_events, 128)
        self.assertEqual(trailer.status_code, 0)
        self.assertLessEqual(max_buffered, 64 * 1024)


if __name__ == "__main__":
    unittest.main()

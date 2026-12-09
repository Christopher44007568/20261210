"""Incremental base64 decoding for ``application/grpc-web-text`` bodies."""

from __future__ import annotations

import base64
import binascii

from .errors import InvalidGrpcWebTextError

_WHITESPACE = b" \t\r\n\v\f"
_WHITESPACE_DELETE = bytes.maketrans(b"", b"")


class StreamingBase64Decoder:
    """Decode base64 groups as chunks arrive, retaining at most 3 characters."""

    def __init__(self) -> None:
        self._pending = bytearray()
        self.raw_offset = 0
        self.decoded_offset = 0
        self._padding_seen = False

    def feed(self, data: bytes | bytearray | memoryview) -> bytes:
        raw = bytes(data)
        self.raw_offset += len(raw)
        cleaned = raw.translate(_WHITESPACE_DELETE, _WHITESPACE)

        if self._padding_seen and cleaned:
            raise InvalidGrpcWebTextError(
                "base64 gRPC-Web text contains data after the terminal padding",
                offset=self.decoded_offset,
                raw_offset=self.raw_offset,
                reason="data_after_base64_padding",
            )

        combined = bytes(self._pending) + cleaned
        self._pending.clear()

        complete_length = len(combined) // 4 * 4
        groups = combined[:complete_length]
        remainder = combined[complete_length:]

        decoded = b""
        if groups:
            if b"=" in groups:
                decoded = self._decode_groups_with_padding(groups, remainder)
            else:
                try:
                    decoded = base64.b64decode(groups, validate=True)
                except (binascii.Error, ValueError) as exc:
                    bad_group_offset = self._find_invalid_group(groups)
                    decoded_before_bad = 0
                    if bad_group_offset > 0:
                        try:
                            decoded_before_bad = len(
                                base64.b64decode(groups[:bad_group_offset], validate=True)
                            )
                        except (binascii.Error, ValueError):
                            decoded_before_bad = bad_group_offset * 3 // 4
                    error_offset = self.decoded_offset + decoded_before_bad
                    raise InvalidGrpcWebTextError(
                        f"invalid base64 gRPC-Web text: {exc}",
                        offset=error_offset,
                        raw_offset=self.raw_offset,
                        reason="invalid_base64",
                        bad_group=(
                            groups[bad_group_offset:bad_group_offset + 4].decode(
                                "ascii", errors="replace"
                            )
                            if bad_group_offset >= 0
                            else None
                        ),
                    ) from exc
                self.decoded_offset += len(decoded)
        self._pending.extend(remainder)
        return decoded

    def _decode_groups_with_padding(self, groups: bytes, remainder: bytes) -> bytes:
        first_padding = groups.find(b"=")
        padding_group_start = first_padding // 4 * 4
        prefix_groups = groups[:padding_group_start]
        padding_group = groups[padding_group_start:padding_group_start + 4]
        trailing_groups = groups[padding_group_start + 4:]

        try:
            prefix_decoded = (
                base64.b64decode(prefix_groups, validate=True) if prefix_groups else b""
            )
        except (binascii.Error, ValueError) as exc:
            raise self._invalid_group_error(
                prefix_groups, exc, base_offset=self.decoded_offset
            ) from exc

        try:
            padding_decoded = base64.b64decode(padding_group, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise InvalidGrpcWebTextError(
                f"invalid base64 gRPC-Web text padding: {exc}",
                offset=self.decoded_offset + len(prefix_decoded),
                raw_offset=self.raw_offset,
                reason="invalid_base64_padding",
                padding_group=padding_group.decode("ascii", errors="replace"),
            ) from exc

        self.decoded_offset += len(prefix_decoded) + len(padding_decoded)

        if trailing_groups or remainder:
            raise InvalidGrpcWebTextError(
                "base64 gRPC-Web text contains data after padding",
                offset=self.decoded_offset,
                raw_offset=self.raw_offset,
                reason="data_after_base64_padding",
            )

        if padding_group.count(b"=") > 2 or padding_group[-1] != ord("=") and padding_group[-2] != ord("="):
            raise InvalidGrpcWebTextError(
                "invalid base64 padding placement",
                offset=self.decoded_offset,
                raw_offset=self.raw_offset,
                reason="invalid_base64_padding",
            )

        self._padding_seen = True
        return prefix_decoded + padding_decoded

    def finish(self) -> bytes:
        if self._pending:
            raise InvalidGrpcWebTextError(
                "base64 text stream ended with an incomplete four-character group",
                offset=self.decoded_offset,
                raw_offset=self.raw_offset,
                reason="incomplete_base64",
                pending=bytes(self._pending).decode("ascii", errors="replace"),
            )
        if not self._padding_seen and self.decoded_offset == 0 and self.raw_offset:
            # A non-empty stream whose length is not a multiple of four would
            # have left pending bytes; this branch is only defensive.
            raise InvalidGrpcWebTextError(
                "base64 text stream did not contain a complete group",
                offset=0,
                raw_offset=self.raw_offset,
                reason="incomplete_base64",
            )
        return b""

    @staticmethod
    def _find_invalid_group(groups: bytes) -> int:
        for group_offset in range(0, len(groups) - 3, 4):
            group = groups[group_offset:group_offset + 4]
            try:
                base64.b64decode(group, validate=True)
            except (binascii.Error, ValueError):
                return group_offset
        return -1

    def _invalid_group_error(
        self, groups: bytes, exc: Exception, *, base_offset: int
    ) -> InvalidGrpcWebTextError:
        bad_group_offset = self._find_invalid_group(groups)
        decoded_before_bad = 0
        if bad_group_offset > 0:
            try:
                decoded_before_bad = len(
                    base64.b64decode(groups[:bad_group_offset], validate=True)
                )
            except (binascii.Error, ValueError):
                decoded_before_bad = bad_group_offset * 3 // 4
        return InvalidGrpcWebTextError(
            f"invalid base64 gRPC-Web text: {exc}",
            offset=base_offset + decoded_before_bad,
            raw_offset=self.raw_offset,
            reason="invalid_base64",
            bad_group=(
                groups[bad_group_offset:bad_group_offset + 4].decode(
                    "ascii", errors="replace"
                )
                if bad_group_offset >= 0
                else None
            ),
        )

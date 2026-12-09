"""Exact Elias-Fano monotone inverted lists for unsigned 64-bit document IDs."""

from __future__ import annotations

import struct
from array import array
from typing import Iterable, Iterator, Sequence

try:
    from . import _ef_native as _ef_native
except ImportError:
    _ef_native = None

from .native import CtypesQuery, native_kernel as _ctypes_kernel


MAGIC = b"EFAN"
FORMAT_VERSION = 1
UINT64_MAX = (1 << 64) - 1
UINT64_MASK = UINT64_MAX
RANK_STRIDES = (1, 2, 4, 8, 16, 32, 64)
RANK_WORK_BUDGET = 0.20
HEADER = struct.Struct("<4sHHQQBBQQ")
HEADER_SIZE = HEADER.size


def coerce_u64(value: object) -> int:
    """Return *value* as a validated unsigned 64-bit integer."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        result = value
    elif hasattr(value, "__index__"):
        result = int(value.__index__())
    else:
        raise TypeError(f"document identifier must be an integer, got {type(value)!r}")
    if result < 0 or result > UINT64_MAX:
        raise ValueError("document identifier is outside the unsigned 64-bit range")
    return result


def query_u64(value: object) -> int | None:
    """Coerce a membership query without raising for an invalid query."""
    try:
        return coerce_u64(value)
    except (TypeError, ValueError):
        return None


def choose_low_bits(count: int, maximum: int) -> int:
    """Choose the split minimizing the canonical packed EF byte count."""
    if count == 0:
        return 0
    best_bits = 0
    best_size: int | None = None
    for low_bits in range(65):
        high_maximum = 0 if low_bits == 64 else maximum >> low_bits
        high_bit_length = count + high_maximum
        low_bytes = (count * low_bits + 7) // 8
        high_bytes = (high_bit_length + 7) // 8
        total = low_bytes + high_bytes
        if best_size is None or total < best_size:
            best_size = total
            best_bits = low_bits
    return best_bits


def _read_low(low_words: array[int], low_bits: int, index: int) -> int:
    if low_bits == 0:
        return 0
    bit_position = index * low_bits
    word_index = bit_position >> 6
    shift = bit_position & 63
    packed = low_words[word_index] >> shift
    if shift and word_index + 1 < len(low_words):
        packed |= low_words[word_index + 1] << (64 - shift)
    if low_bits == 64:
        return packed & UINT64_MASK
    return packed & ((1 << low_bits) - 1)


class _LowBitPacker:
    __slots__ = ("low_bits", "mask", "words", "accumulator", "bit_count")

    def __init__(self, low_bits: int):
        self.low_bits = low_bits
        self.mask = UINT64_MAX if low_bits == 64 else (1 << low_bits) - 1
        self.words = array("Q")
        self.accumulator = 0
        self.bit_count = 0

    def add(self, value: int) -> None:
        stored = value if self.low_bits == 64 else value & self.mask
        self.accumulator |= stored << self.bit_count
        self.bit_count += self.low_bits
        while self.bit_count >= 64:
            self.words.append(self.accumulator & UINT64_MASK)
            self.accumulator >>= 64
            self.bit_count -= 64

    def finish(self) -> array[int]:
        if self.bit_count:
            self.words.append(self.accumulator)
        self.words.append(0)
        return self.words


class EliasFanoBuilder:
    """Streaming builder for an already nondecreasing identifier stream."""

    __slots__ = (
        "low_bits",
        "count",
        "maximum",
        "low_packer",
        "high_words",
    )

    def __init__(self, low_bits: int):
        if not 0 <= low_bits <= 64:
            raise ValueError("low_bits must be in [0, 64]")
        self.low_bits = low_bits
        self.count = 0
        self.maximum = 0
        self.low_packer = _LowBitPacker(low_bits)
        self.high_words = array("Q", [0])

    def add(self, value: object) -> None:
        identifier = coerce_u64(value)
        if self.count and identifier < self.maximum:
            raise ValueError("EliasFanoBuilder requires a nondecreasing stream")
        index = self.count
        self.low_packer.add(identifier)

        high_prefix = 0 if self.low_bits == 64 else identifier >> self.low_bits
        position = high_prefix + index
        word_index = position >> 6
        if word_index >= len(self.high_words):
            self.high_words.extend(array("Q", [0]) * (word_index + 1 - len(self.high_words)))
        self.high_words[word_index] |= 1 << (position & 63)

        self.count += 1
        self.maximum = max(self.maximum, identifier)

    def finish(self) -> "EliasFano":
        return EliasFano._assemble(
            count=self.count,
            low_bits=self.low_bits,
            maximum=self.maximum,
            low_words=self.low_packer.finish(),
            high_words=self.high_words,
        )


class EliasFano:
    """An exact immutable Elias-Fano multiset of unsigned 64-bit doc IDs."""

    def __init__(self) -> None:
        raise TypeError("use EliasFano.build(), EliasFanoBuilder, or EliasFano.from_bytes()")

    @classmethod
    def _assemble(
        cls,
        *,
        count: int,
        low_bits: int,
        maximum: int,
        low_words: array[int],
        high_words: array[int],
    ) -> "EliasFano":
        high_bit_length = count if low_bits == 64 else count + (maximum >> low_bits)
        high_word_count = (high_bit_length + 63) // 64
        low_byte_size = (count * low_bits + 7) // 8
        high_byte_size = (high_bit_length + 7) // 8
        payload_size = HEADER_SIZE + low_byte_size + high_byte_size
        rank_stride = RANK_STRIDES[-1]
        for candidate_stride in RANK_STRIDES:
            rank_group_count = (high_word_count + candidate_stride - 1) // candidate_stride
            rank_byte_size = rank_group_count * array("Q").itemsize
            if rank_byte_size <= RANK_WORK_BUDGET * payload_size:
                rank_stride = candidate_stride
                break
        if len(high_words) < high_word_count:
            high_words.extend(array("Q", [0]) * (high_word_count - len(high_words)))
        high_words.append(0)

        rank_blocks = array("Q")
        ones = 0
        for word_index in range(high_word_count):
            if word_index % rank_stride == 0:
                rank_blocks.append(ones)
            ones += high_words[word_index].bit_count()

        self = cls.__new__(cls)
        self._count = count
        self._low_bits = low_bits
        self._maximum = maximum if count else 0
        self._high_bit_length = high_bit_length
        self._low_words = low_words
        self._high_words = high_words
        self._rank_blocks = rank_blocks
        self._rank_stride = rank_stride
        self._query_kernel = None
        self._native_contains = None
        if hasattr(_ef_native, "make_kernel"):
            self._query_kernel = _ef_native.make_kernel(
                count,
                low_bits,
                rank_stride,
                high_bit_length,
                self._maximum,
                low_words,
                high_words,
                rank_blocks,
            )
        elif _ctypes_kernel is not None:
            self._query_kernel = CtypesQuery(
                _ctypes_kernel,
                count=count,
                low_bits=low_bits,
                rank_stride=rank_stride,
                high_bit_length=high_bit_length,
                maximum_value=self._maximum,
                low_words=low_words,
                high_words=high_words,
                rank_blocks=rank_blocks,
            )
        if self._query_kernel is not None:
            self._native_contains = self._query_kernel.contains
        return self

    @classmethod
    def build(
        cls,
        values: Iterable[object],
        *,
        low_bits: int | None = None,
        sort: bool = True,
    ) -> "EliasFano":
        """Build from an iterable, preserving every duplicate occurrence."""
        identifiers = [coerce_u64(value) for value in values]
        if sort:
            identifiers.sort()
        count = len(identifiers)
        maximum = identifiers[-1] if identifiers else 0
        if low_bits is None:
            low_bits = choose_low_bits(count, maximum)
        elif not 0 <= low_bits <= 64:
            raise ValueError("low_bits must be in [0, 64]")

        builder = EliasFanoBuilder(low_bits)
        for identifier in identifiers:
            builder.add(identifier)
        result = builder.finish()
        if not sort and identifiers:
            # The builder validates monotonicity; keep the computed maximum exact.
            result._maximum = maximum
        return result

    @classmethod
    def from_bytes(cls, data: bytes | bytearray | memoryview) -> "EliasFano":
        raw = bytes(data)
        if len(raw) < HEADER_SIZE:
            raise ValueError("truncated Elias-Fano header")
        magic, version, _flags, count, maximum, low_bits, _reserved, low_len, high_bits = (
            HEADER.unpack_from(raw)
        )
        if magic != MAGIC or version != FORMAT_VERSION:
            raise ValueError("unsupported Elias-Fano container")
        expected_low_len = (count * low_bits + 7) // 8
        expected_high_bits = count if low_bits == 64 else count + (maximum >> low_bits)
        expected_high_len = (high_bits + 7) // 8
        if low_len != expected_low_len or high_bits != expected_high_bits:
            raise ValueError("inconsistent Elias-Fano metadata")
        end = HEADER_SIZE + low_len + expected_high_len
        if len(raw) < end:
            raise ValueError("truncated Elias-Fano payload")

        low_data = raw[HEADER_SIZE : HEADER_SIZE + low_len]
        low_words = array("Q")
        low_words.frombytes(low_data + b"\0" * ((-len(low_data)) % 8))
        low_words.append(0)

        high_start = HEADER_SIZE + low_len
        high_data = raw[high_start : high_start + expected_high_len]
        high_words = array("Q")
        high_words.frombytes(high_data + b"\0" * ((-len(high_data)) % 8))

        return cls._assemble(
            count=count,
            low_bits=low_bits,
            maximum=maximum,
            low_words=low_words,
            high_words=high_words,
        )

    def to_bytes(self) -> bytes:
        low_data = self._low_words.tobytes()[: self.low_byte_size]
        high_data = self._high_words.tobytes()[: self.high_byte_size]
        header = HEADER.pack(
            MAGIC,
            FORMAT_VERSION,
            0,
            self._count,
            self._maximum,
            self._low_bits,
            0,
            self.low_byte_size,
            self._high_bit_length,
        )
        return header + low_data + high_data

    def save(self, path: str) -> None:
        with open(path, "wb") as handle:
            handle.write(self.to_bytes())

    @classmethod
    def load(cls, path: str) -> "EliasFano":
        with open(path, "rb") as handle:
            return cls.from_bytes(handle.read())

    @property
    def count(self) -> int:
        return self._count

    def __len__(self) -> int:
        return self._count

    @property
    def low_bits(self) -> int:
        return self._low_bits

    @property
    def maximum_value(self) -> int:
        return self._maximum

    @property
    def high_bit_length(self) -> int:
        return self._high_bit_length

    @property
    def low_byte_size(self) -> int:
        return (self._count * self._low_bits + 7) // 8

    @property
    def high_byte_size(self) -> int:
        return (self._high_bit_length + 7) // 8

    @property
    def encoded_size(self) -> int:
        return HEADER_SIZE + self.low_byte_size + self.high_byte_size

    @property
    def payload_size(self) -> int:
        return self.encoded_size

    @property
    def rank_directory_size(self) -> int:
        return len(self._rank_blocks) * array("Q").itemsize

    @property
    def auxiliary_size(self) -> int:
        return self.rank_directory_size

    def __repr__(self) -> str:
        return (
            f"EliasFano(count={self._count}, low_bits={self._low_bits}, "
            f"maximum={self._maximum}, encoded_size={self.encoded_size})"
        )

    def __iter__(self) -> Iterator[int]:
        occurrence = 0
        for word_index, word in enumerate(self._high_words):
            while word:
                lowest_bit = word & -word
                bit_index = lowest_bit.bit_length() - 1
                position = (word_index << 6) + bit_index
                high_prefix = position - occurrence
                if self._low_bits == 0:
                    value = high_prefix
                else:
                    low_value = _read_low(self._low_words, self._low_bits, occurrence)
                    value = (high_prefix << self._low_bits) | low_value
                yield value
                word ^= lowest_bit
                occurrence += 1

    def to_list(self) -> list[int]:
        return list(self)

    def to_array(self) -> array[int]:
        return array("Q", self)

    def __getitem__(self, index: int | slice) -> int | list[int]:
        if isinstance(index, slice):
            return list(self)[index]
        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError("index must be an integer")
        if index < 0:
            index += self._count
        if not 0 <= index < self._count:
            raise IndexError("EliasFano index out of range")

        remaining = index + 1
        word_count = (self._high_bit_length + 63) // 64
        for word_index in range(word_count):
            word = self._high_words[word_index]
            ones = word.bit_count()
            if remaining > ones:
                remaining -= ones
                continue
            for _ in range(remaining - 1):
                word &= word - 1
            bit_index = (word & -word).bit_length() - 1
            position = (word_index << 6) + bit_index
            high_prefix = position - index
            if self._low_bits == 0:
                return high_prefix
            low_value = _read_low(self._low_words, self._low_bits, index)
            return (high_prefix << self._low_bits) | low_value
        raise IndexError("EliasFano index out of range")

    def _rank_at(self, position: int) -> int:
        if position <= 0:
            return 0
        if position >= self._high_bit_length:
            return self._count
        word_index = position >> 6
        bit_index = position & 63
        rank_stride = self._rank_stride
        block = word_index // rank_stride
        first_word = block * rank_stride
        rank = self._rank_blocks[block]
        for current_word in range(first_word, word_index):
            rank += self._high_words[current_word].bit_count()
        if bit_index:
            prefix = self._high_words[word_index] & ((1 << bit_index) - 1)
            rank += prefix.bit_count()
        return rank

    def _run_length(self, position: int) -> int:
        word_index = position >> 6
        bit_index = position & 63
        shifted = self._high_words[word_index] >> bit_index
        inverse = (~shifted) & UINT64_MASK
        if inverse == 0:
            trailing = 64
        else:
            trailing = (inverse & -inverse).bit_length() - 1
        run = trailing
        if trailing != 64 - bit_index:
            return run

        word_count = (self._high_bit_length + 63) // 64
        word_index += 1
        while word_index < word_count and self._high_words[word_index] == UINT64_MASK:
            run += 64
            word_index += 1
        if word_index < word_count:
            inverse = (~self._high_words[word_index]) & UINT64_MASK
            run += (inverse & -inverse).bit_length() - 1
        return run

    def _locate(self, query: int) -> tuple[int, int, int] | None:
        high_query = 0 if self._low_bits == 64 else query >> self._low_bits
        low_mask = UINT64_MASK if self._low_bits == 64 else (1 << self._low_bits) - 1
        wanted_low = query & low_mask

        left = 0
        right = self._high_bit_length
        while left < right:
            middle = left + ((right - left) >> 1)
            current_high = middle - self._rank_at(middle)
            if current_high >= high_query:
                right = middle
            else:
                left = middle + 1

        position = left
        if position >= self._high_bit_length:
            return None
        word_index = position >> 6
        bit_index = position & 63
        if ((self._high_words[word_index] >> bit_index) & 1) == 0:
            return None

        group_start = self._rank_at(position)
        group_end = group_start + self._run_length(position)
        return group_start, group_end, wanted_low

    def _contains_python(self, query: int) -> bool:
        located = self._locate(query)
        if located is None:
            return False
        group_start, group_end, wanted_low = located
        if self._low_bits == 0:
            return True

        left = group_start
        right = group_end
        while left < right:
            middle = left + ((right - left) >> 1)
            stored_low = _read_low(self._low_words, self._low_bits, middle)
            if stored_low < wanted_low:
                left = middle + 1
            else:
                right = middle
        return left < group_end and _read_low(self._low_words, self._low_bits, left) == wanted_low

    def contains(self, query: object) -> bool:
        if isinstance(query, int):
            identifier = int(query)
        else:
            identifier = query_u64(query)
            if identifier is None:
                return False
        if self._count == 0 or identifier < 0 or identifier > self._maximum:
            return False
        if self._native_contains is not None:
            return self._native_contains(identifier)
        return self._contains_python(identifier)

    def __contains__(self, query: object) -> bool:
        return self.contains(query)

    def multiplicity(self, query: object) -> int:
        identifier = query_u64(query)
        if identifier is None or self._count == 0 or identifier > self._maximum:
            return 0
        located = self._locate(identifier)
        if located is None:
            return 0
        group_start, group_end, wanted_low = located
        if self._low_bits == 0:
            return group_end - group_start

        left = group_start
        right = group_end
        while left < right:
            middle = left + ((right - left) >> 1)
            if _read_low(self._low_words, self._low_bits, middle) < wanted_low:
                left = middle + 1
            else:
                right = middle
        lower = left

        left = group_start
        right = group_end
        while left < right:
            middle = left + ((right - left) >> 1)
            if _read_low(self._low_words, self._low_bits, middle) <= wanted_low:
                left = middle + 1
            else:
                right = middle
        upper = left
        return upper - lower

    frequency = multiplicity

    def is_sorted(self) -> bool:
        previous: int | None = None
        for value in self:
            if previous is not None and value < previous:
                return False
            previous = value
        return True


def merge_adjacent(left: EliasFano | Iterable[object], right: EliasFano | Iterable[object]) -> EliasFano:
    """Merge two adjacent monotone tables while retaining all duplicate occurrences."""
    if not isinstance(left, EliasFano):
        left = EliasFano.build(left)
    if not isinstance(right, EliasFano):
        right = EliasFano.build(right)

    total = len(left) + len(right)
    maximum = max(left.maximum_value if len(left) else 0,
                  right.maximum_value if len(right) else 0)
    low_bits = choose_low_bits(total, maximum) if total else 0
    builder = EliasFanoBuilder(low_bits)

    left_iterator = iter(left)
    right_iterator = iter(right)
    try:
        left_value = next(left_iterator)
    except StopIteration:
        left_value = None
    try:
        right_value = next(right_iterator)
    except StopIteration:
        right_value = None

    while left_value is not None or right_value is not None:
        if right_value is None or (left_value is not None and left_value <= right_value):
            builder.add(left_value)
            try:
                left_value = next(left_iterator)
            except StopIteration:
                left_value = None
        else:
            builder.add(right_value)
            try:
                right_value = next(right_iterator)
            except StopIteration:
                right_value = None

    return builder.finish()


merge = merge_adjacent


def merge_all(tables: Sequence[EliasFano | Iterable[object]]) -> EliasFano:
    result = EliasFano.build([])
    for table in tables:
        result = merge_adjacent(result, table)
    return result

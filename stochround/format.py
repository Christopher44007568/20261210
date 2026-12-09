"""Low-precision floating format and rounding primitives.

The low-precision format is an IEEE-754 binary64 value whose mantissa is
reduced to ``mantissa_bits`` stored fraction bits (the implicit leading one
is always present).  The binary64 exponent range is retained so the format
has no overflow/underflow surprises in the controlled workloads; the same
bit-level machinery is what a packed fp16/bf16-style cast would use.

Two rounding modes are provided:

* ``stochastic``: the discarded fraction decides the rounding direction with
  probability equal to the fraction, using a uniform random word.  The
  operation is unbiased (``E[SR(x)] = x``);
* ``truncate``: the discarded mantissa bits are cleared (round toward zero on
  the magnitude, i.e. conventional chopping).  It has a one-directional
  systematic bias.

The bit-level rules here are the canonical reference that the optional C
kernel (``stochround/native/sr_kernel.c``) must match bit-for-bit.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

MASK64 = (1 << 64) - 1
SIGN_BIT = 1 << 63
MAG_MASK = SIGN_BIT - 1
F64_MANTISSA_BITS = 52


def f64_to_bits(value: float) -> int:
    """Reinterpret a Python float (binary64) as its 64-bit pattern."""
    return struct.unpack("<Q", struct.pack("<d", value))[0]


def bits_to_f64(bits: int) -> float:
    """Reinterpret a 64-bit pattern as a Python float (binary64)."""
    return struct.unpack("<d", struct.pack("<Q", bits & MASK64))[0]


@dataclass(frozen=True)
class LPFormat:
    """A reduced-mantissa binary floating format.

    Parameters
    ----------
    mantissa_bits:
        Number of stored fraction bits (1..52).  ``10`` is fp16-like
        precision, ``23`` is binary32-like, ``52`` is full binary64.
    name:
        Human-readable profile name used in reports.
    """

    mantissa_bits: int = 23
    name: str = "lp32"

    def __post_init__(self) -> None:
        if not isinstance(self.mantissa_bits, int) or not (1 <= self.mantissa_bits <= 52):
            raise ValueError("mantissa_bits must be an integer in [1, 52]")

    @property
    def discard_bits(self) -> int:
        """Number of low mantissa bits discarded by the format."""
        return F64_MANTISSA_BITS - self.mantissa_bits

    @property
    def low_mask(self) -> int:
        return (1 << self.discard_bits) - 1

    @property
    def grid_step_bits(self) -> int:
        """Bit-pattern increment between adjacent format grid points."""
        return 1 << self.discard_bits

    def grid_spacing(self, value: float) -> float:
        """Approximate absolute grid spacing (ULP) at ``value``."""
        if value == 0.0 or not math.isfinite(value):
            return 0.0
        bits = f64_to_bits(abs(value))
        exponent = (bits >> F64_MANTISSA_BITS) & 0x7FF
        if exponent == 0:  # subnormal binary64 (not used by our workloads)
            return math.ldexp(1.0, -1074 + self.discard_bits)
        # Reduced grid step = 2**(exp-1023) * 2**(-mantissa_bits).
        return math.ldexp(1.0, exponent - 1023 - self.mantissa_bits)

    def truncate_bits(self, magnitude_bits: int) -> int:
        """Clear the discarded low bits of a positive-magnitude bit pattern."""
        return magnitude_bits & ~self.low_mask

    def round_bits_stochastic(self, bits: int, random_word: int) -> int:
        """Apply stochastic rounding to a full binary64 bit pattern.

        The sign bit is preserved and rounding is performed on the magnitude,
        which makes the rule exactly symmetric for negative values.
        """
        sign = bits & SIGN_BIT
        magnitude = bits & MAG_MASK
        remainder = magnitude & self.low_mask
        random_fraction = random_word & self.low_mask
        if random_fraction < remainder:
            rounded_magnitude = (magnitude & ~self.low_mask) + self.grid_step_bits
        else:
            rounded_magnitude = magnitude & ~self.low_mask
        return (rounded_magnitude | sign) & MASK64

    def round_bits_truncate(self, bits: int) -> int:
        """Truncation rounding of a full binary64 bit pattern."""
        sign = bits & SIGN_BIT
        magnitude = bits & MAG_MASK
        return (magnitude & ~self.low_mask) | sign

    def round_scalar(
        self,
        value: float,
        random_word: int | None = None,
        *,
        mode: str = "stochastic",
    ) -> float:
        """Round one float to the format grid.

        For ``mode="stochastic"`` a uniform ``random_word`` is required.
        For ``mode="truncate"`` no randomness is used.  Zero and non-finite
        values are passed through unchanged.
        """
        if value == 0.0 or not math.isfinite(value):
            return value
        bits = f64_to_bits(value)
        if mode == "truncate":
            rounded = self.round_bits_truncate(bits)
        elif mode == "stochastic":
            if random_word is None:
                raise ValueError("stochastic rounding requires a random_word")
            rounded = self.round_bits_stochastic(bits, random_word)
        else:
            raise ValueError(f"unknown rounding mode: {mode!r}")
        return bits_to_f64(rounded)

    def truncate_scalar(self, value: float) -> float:
        """Convenience wrapper for truncation rounding."""
        return self.round_scalar(value, mode="truncate")

    def is_on_grid(self, value: float) -> bool:
        """True when ``value`` is exactly representable on the format grid."""
        if value == 0.0 or not math.isfinite(value):
            return True
        bits = f64_to_bits(value)
        return (bits & self.low_mask) == 0

    def as_dict(self) -> dict:
        return {"mantissa_bits": self.mantissa_bits, "name": self.name}

    @classmethod
    def from_dict(cls, data: dict) -> "LPFormat":
        return cls(mantissa_bits=int(data["mantissa_bits"]), name=str(data.get("name", "lp")))


def empirical_sr_bias(values, fmt: LPFormat, words) -> float:
    """Mean signed rounding error of SR over ``values``/``words`` (audit helper)."""
    total = 0.0
    for value, word in zip(values, words):
        total += fmt.round_scalar(value, word) - value
    return total / max(1, len(values))

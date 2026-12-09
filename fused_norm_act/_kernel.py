"""ctypes binding to the fused normalization+activation C++ kernel."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path


_DTYPE_CODES = {
    "float32": 0,
    "float64": 1,
}

ACT_GELU = 0
ACT_RELU = 1
ACT_SILU = 2
ACT_TANH = 3
ACT_NONE = 4

ACTIVATION_CODES = {
    "gelu": ACT_GELU,
    "relu": ACT_RELU,
    "silu": ACT_SILU,
    "tanh": ACT_TANH,
    "none": ACT_NONE,
}

_ERROR_MESSAGES = {
    -1: "input/output pointer is null",
    -2: "unsupported dtype (only float32/float64)",
    -3: "unsupported activation",
    -4: "eps must be in [0, 1)",
    -5: "strides must be non-zero",
    -6: "invalid dimension",
    -7: "input and output buffers must not overlap",
}


def _candidate_library_paths() -> list[Path]:
    here = Path(__file__).resolve().parent
    root = here.parent
    name = "libfused_norm_act.so"
    return [
        root / "build" / name,
        here / name,
        Path(__file__).parent / ".." / "build" / name,
    ]


def _load_library() -> ctypes.CDLL:
    last_error: Exception | None = None
    for path in _candidate_library_paths():
        resolved = path.resolve()
        if resolved.exists():
            try:
                return ctypes.CDLL(str(resolved))
            except OSError as exc:  # pragma: no cover - environment dependent
                last_error = exc
    searched = "\n".join(f"  - {p}" for p in _candidate_library_paths())
    raise RuntimeError(
        "libfused_norm_act.so not found; run build.sh first. Searched:\n"
        f"{searched}"
        + (f"\nlast load error: {last_error}" if last_error else "")
    )


_lib = _load_library()

_lib.fna_fused_norm_act.restype = ctypes.c_int
_lib.fna_fused_norm_act.argtypes = [
    ctypes.c_void_p,  # input
    ctypes.c_void_p,  # output
    ctypes.c_void_p,  # weight
    ctypes.c_void_p,  # bias
    ctypes.c_int,     # dtype
    ctypes.c_size_t,  # rows
    ctypes.c_size_t,  # cols
    ctypes.c_ssize_t,  # in_stride_row
    ctypes.c_ssize_t,  # in_stride_col
    ctypes.c_ssize_t,  # out_stride_row
    ctypes.c_ssize_t,  # out_stride_col
    ctypes.c_int,      # activation
    ctypes.c_double,   # eps
]

_lib.fna_aux_bytes.restype = ctypes.c_int64
_lib.fna_aux_bytes.argtypes = []
_lib.fna_aux_bytes_peak.restype = ctypes.c_int64
_lib.fna_aux_bytes_peak.argtypes = []
_lib.fna_aux_bytes_reset_peak.restype = None
_lib.fna_aux_bytes_reset_peak.argtypes = []
_lib.fna_error_string.restype = ctypes.c_char_p
_lib.fna_error_string.argtypes = [ctypes.c_int]


def _raise_for_code(code: int) -> None:
    if code == 0:
        return
    native = _lib.fna_error_string(code)
    detail = native.decode() if native else _ERROR_MESSAGES.get(code, "unknown error")
    raise RuntimeError(f"fused_norm_act kernel error {code}: {detail}")


def dtype_code(dtype) -> int:
    name = getattr(dtype, "name", str(dtype))
    try:
        return _DTYPE_CODES[name]
    except KeyError as exc:
        raise ValueError(f"unsupported dtype {dtype!r}; expected float32 or float64") from exc


def activation_code(activation: str | int) -> int:
    if isinstance(activation, int):
        if activation not in ACTIVATION_CODES.values():
            raise ValueError(f"unknown activation code {activation}")
        return activation
    key = activation.lower()
    try:
        return ACTIVATION_CODES[key]
    except KeyError as exc:
        valid = ", ".join(sorted(ACTIVATION_CODES))
        raise ValueError(f"unknown activation {activation!r}; expected one of {valid}") from exc


def call_kernel(
    input_ptr,
    output_ptr,
    weight_ptr,
    bias_ptr,
    dtype,
    rows: int,
    cols: int,
    in_strides,
    out_strides,
    activation: int,
    eps: float,
) -> None:
    code = _lib.fna_fused_norm_act(
        input_ptr,
        output_ptr,
        weight_ptr,
        bias_ptr,
        dtype,
        rows,
        cols,
        in_strides[0],
        in_strides[1],
        out_strides[0],
        out_strides[1],
        activation,
        eps,
    )
    _raise_for_code(code)


def aux_bytes() -> int:
    return int(_lib.fna_aux_bytes())


def aux_bytes_peak() -> int:
    return int(_lib.fna_aux_bytes_peak())


def reset_aux_peak() -> None:
    _lib.fna_aux_bytes_reset_peak()


def library_path() -> str:
    return os.fspath(_candidate_library_paths()[0].resolve())

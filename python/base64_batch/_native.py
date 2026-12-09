"""ctypes binding to the zero-dependency Rust ``base64_batch`` library."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[2]

VARIANT_CODES = {"standard": 0, "url": 1}
PADDING_CODES = {"required": 0, "allow-missing": 1}
TAIL_CODES = {"strict": 0, "lenient": 1}


class Base64BatchError(RuntimeError):
    """Raised when the Rust codec rejects an input or argument."""

    def __init__(self, message: str, code: Optional[int] = None, offset: Optional[int] = None):
        super().__init__(message)
        self.code = code
        self.offset = offset


class B64Status(ctypes.Structure):
    _fields_ = [("code", ctypes.c_int32), ("offset", ctypes.c_size_t)]


_LIBRARY: Optional[ctypes.CDLL] = None
_LIBRARY_PATH: Optional[Path] = None


def candidate_library_paths() -> list[Path]:
    paths = []
    env_path = os.environ.get("BASE64_BATCH_LIB")
    if env_path:
        paths.append(Path(env_path))
    paths.extend(
        [
            ROOT / "target" / "release" / "libbase64_batch.so",
            ROOT / "target" / "debug" / "libbase64_batch.so",
            ROOT / "target" / "x86_64-unknown-linux-gnu" / "release" / "libbase64_batch.so",
            ROOT / "target" / "x86_64-unknown-linux-gnu" / "debug" / "libbase64_batch.so",
        ]
    )
    return paths


def get_library() -> ctypes.CDLL:
    global _LIBRARY, _LIBRARY_PATH
    if _LIBRARY is not None:
        return _LIBRARY

    errors = []
    for path in candidate_library_paths():
        if not path.exists():
            continue
        try:
            library = ctypes.CDLL(str(path))
        except OSError as error:  # pragma: no cover - environment-specific
            errors.append(f"{path}: {error}")
            continue

        library.b64_version.restype = ctypes.c_char_p
        library.b64_error_message.argtypes = [ctypes.c_int32]
        library.b64_error_message.restype = ctypes.c_char_p
        library.b64_encoded_len.argtypes = [ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint8]
        library.b64_encoded_len.restype = ctypes.c_size_t
        library.b64_decoded_capacity.argtypes = [ctypes.c_size_t]
        library.b64_decoded_capacity.restype = ctypes.c_size_t
        library.b64_encode.argtypes = [
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_uint8,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(B64Status),
        ]
        library.b64_encode.restype = ctypes.c_int64
        library.b64_decode.argtypes = [
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(B64Status),
        ]
        library.b64_decode.restype = ctypes.c_int64

        _LIBRARY = library
        _LIBRARY_PATH = path
        return library

    searched = "\n  ".join(str(path) for path in candidate_library_paths())
    detail = "\n".join(errors)
    raise Base64BatchError(
        "Rust Base64 native library was not found. Run `bash scripts/build.sh` or "
        "`cargo build --release --lib`.\nSearched:\n  "
        + searched
        + (f"\nLoad errors:\n{detail}" if detail else "")
    )


def library_path() -> Optional[Path]:
    if _LIBRARY_PATH is None:
        get_library()
    return _LIBRARY_PATH


def native_version() -> str:
    return get_library().b64_version().decode("ascii")


def _error_from_status(library: ctypes.CDLL, status: B64Status) -> Base64BatchError:
    message_bytes = library.b64_error_message(status.code) or b"unknown Base64 codec error"
    message = message_bytes.decode("utf-8", "replace")
    return Base64BatchError(
        f"{message} at byte offset {status.offset} (code {status.code})",
        code=status.code,
        offset=status.offset,
    )


def _as_bytes(data: bytes | bytearray | memoryview) -> bytes:
    if isinstance(data, bytes):
        return data
    return bytes(data)


def encode(
    data: bytes | bytearray | memoryview,
    variant: str = "standard",
    padded: bool = True,
) -> bytes:
    """Encode bytes with the Rust strict Base64 kernel."""
    if variant not in VARIANT_CODES:
        raise ValueError(f"variant must be 'standard' or 'url', got {variant!r}")
    payload = _as_bytes(data)
    library = get_library()
    capacity = library.b64_encoded_len(len(payload), VARIANT_CODES[variant], 1 if padded else 0)
    output = ctypes.create_string_buffer(capacity)
    status = B64Status()
    input_pointer = (
        ctypes.cast(ctypes.c_char_p(payload), ctypes.c_void_p) if payload else None
    )
    output_pointer = ctypes.cast(output, ctypes.c_void_p)
    written = library.b64_encode(
        input_pointer,
        len(payload),
        VARIANT_CODES[variant],
        1 if padded else 0,
        output_pointer,
        capacity,
        ctypes.byref(status),
    )
    if written < 0:
        raise _error_from_status(library, status)
    return ctypes.string_at(output, written)


def decode(
    data: bytes | bytearray | memoryview,
    variant: str = "standard",
    padding: str = "allow-missing",
    tail: str = "strict",
) -> bytes:
    """Decode bytes with full alphabet, padding and trailing-bit validation."""
    if variant not in VARIANT_CODES:
        raise ValueError(f"variant must be 'standard' or 'url', got {variant!r}")
    if padding not in PADDING_CODES:
        raise ValueError(f"padding must be 'required' or 'allow-missing', got {padding!r}")
    if tail not in TAIL_CODES:
        raise ValueError(f"tail must be 'strict' or 'lenient', got {tail!r}")

    payload = _as_bytes(data)
    library = get_library()
    capacity = library.b64_decoded_capacity(len(payload))
    output = ctypes.create_string_buffer(capacity)
    status = B64Status()
    input_pointer = (
        ctypes.cast(ctypes.c_char_p(payload), ctypes.c_void_p) if payload else None
    )
    output_pointer = ctypes.cast(output, ctypes.c_void_p)
    written = library.b64_decode(
        input_pointer,
        len(payload),
        VARIANT_CODES[variant],
        PADDING_CODES[padding],
        TAIL_CODES[tail],
        output_pointer,
        capacity,
        ctypes.byref(status),
    )
    if written < 0:
        raise _error_from_status(library, status)
    return ctypes.string_at(output, written)

"""Python batch entry for the Rust Base64 batch codec."""

from ._native import Base64BatchError, decode, encode, library_path, native_version

__all__ = [
    "Base64BatchError",
    "decode",
    "encode",
    "library_path",
    "native_version",
]

__version__ = "0.1.0"

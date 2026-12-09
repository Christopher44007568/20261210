"""Fast, incremental gRPC-Web response stream framer.

The package parses both raw ``application/grpc-web+proto`` frames and
base64-encoded ``application/grpc-web-text+proto`` bodies.  It preserves
message order, decompresses per-message payloads, validates the terminal
trailer/grpc-status frame, and reports offsets compatible with whole-response
parsing.
"""

from .codec import (
    COMPRESSED_FLAG,
    DATA_FRAME,
    FRAME_HEADER_SIZE,
    TRAILER_FRAME,
    compress_message,
    encode_frame,
    encode_response,
    encode_text_response,
    encode_trailer,
    encode_trailer_frame,
    percent_encode_grpc_message,
)
from .errors import (
    GrpcWebDecompressionError,
    GrpcWebFramerError,
    InvalidGrpcWebFrameError,
    InvalidGrpcWebTextError,
    InvalidGrpcWebTrailerError,
    IncompleteGrpcWebStreamError,
    MissingGrpcWebTrailerError,
)
from .framer import (
    GRPCWebFramer,
    BinaryGrpcWebFramer,
    GrpcWebFramer,
    GrpcWebResponseFramer,
    GrpcWebStreamDecoder,
    iter_grpc_web_events,
    iter_grpc_web_messages,
    parse_chunks,
    parse_grpc_web_response,
)
from .models import GrpcWebMessage, GrpcWebTrailer, ParseResult

__version__ = "1.0.0"

__all__ = [
    "COMPRESSED_FLAG",
    "DATA_FRAME",
    "FRAME_HEADER_SIZE",
    "TRAILER_FRAME",
    "GRPCWebFramer",
    "BinaryGrpcWebFramer",
    "GrpcWebFramer",
    "GrpcWebResponseFramer",
    "GrpcWebStreamDecoder",
    "GrpcWebMessage",
    "GrpcWebTrailer",
    "ParseResult",
    "GrpcWebFramerError",
    "IncompleteGrpcWebStreamError",
    "MissingGrpcWebTrailerError",
    "InvalidGrpcWebFrameError",
    "InvalidGrpcWebTrailerError",
    "InvalidGrpcWebTextError",
    "GrpcWebDecompressionError",
    "parse_grpc_web_response",
    "parse_chunks",
    "iter_grpc_web_events",
    "iter_grpc_web_messages",
    "compress_message",
    "encode_frame",
    "encode_trailer",
    "encode_trailer_frame",
    "encode_response",
    "encode_text_response",
    "percent_encode_grpc_message",
    "__version__",
]

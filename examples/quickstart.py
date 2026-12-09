from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from grpc_web_framer import GrpcWebFramer, encode_response
from grpc_web_framer.models import GrpcWebMessage


def main() -> None:
    response = encode_response(
        [b"first protobuf message", b"second protobuf message"],
        status=0,
        trailer_headers=[("x-example", "ok")],
    )

    framer = GrpcWebFramer(encoding="binary")
    messages = []
    for offset in range(0, len(response), 7):
        for event in framer.feed(response[offset:offset + 7]):
            if isinstance(event, GrpcWebMessage):
                messages.append(event)
    trailer = framer.finish()

    print("messages:", [message.content.decode() for message in messages])
    print("status:", trailer.status_code, "metadata:", trailer.metadata)


if __name__ == "__main__":
    main()

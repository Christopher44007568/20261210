from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional, Type
from urllib.parse import urlparse

from .config import KVConfig
from .errors import PagedKVError, RequestNotActiveError, UnknownRequestError
from .service import PagedKVService


class PagedKVHTTPHandler(BaseHTTPRequestHandler):
    service: PagedKVService

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            return {}
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("request body must be a JSON object")
        return value

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path == "/health":
                self._send_json(200, {"status": "ok"})
                return
            if path == "/v1/stats":
                self._send_json(200, self.service.cache_stats())
                return
            prefix = "/v1/requests/"
            if path.startswith(prefix):
                request_id = path[len(prefix):]
                if "/" not in request_id:
                    self._send_json(200, asdict(self.service.snapshot(request_id)))
                    return
            self._send_json(404, {"error": "not_found", "path": path})
        except UnknownRequestError as exc:
            self._send_json(404, {"error": "unknown_request", "message": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive HTTP boundary
            self._send_json(500, {"error": "internal", "message": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._read_json()
            if path == "/v1/requests":
                tokens = body.get("tokens")
                if tokens is None:
                    raise ValueError("tokens is required")
                snapshot = self.service.submit(
                    tokens,
                    request_id=body.get("request_id"),
                    max_new_tokens=body.get("max_new_tokens"),
                )
                self._send_json(201, asdict(snapshot))
                return

            if path == "/v1/batches/step":
                result = self.service.step(
                    request_ids=body.get("request_ids"),
                    batch_size=body.get("batch_size"),
                )
                self._send_json(200, asdict(result))
                return

            if path == "/v1/maintenance/reclaim":
                report = self.service.reclaim_fragments(
                    compact=bool(body.get("compact", True))
                )
                self._send_json(200, asdict(report))
                return

            prefix = "/v1/requests/"
            if path.startswith(prefix):
                remainder = path[len(prefix):]
                parts = remainder.split("/")
                if len(parts) == 2 and parts[1] == "step":
                    result = self.service.advance_one(parts[0])
                    self._send_json(200, asdict(result))
                    return
                if len(parts) == 2 and parts[1] == "release":
                    report = self.service.release(parts[0])
                    self._send_json(200, asdict(report))
                    return

            self._send_json(404, {"error": "not_found", "path": path})
        except UnknownRequestError as exc:
            self._send_json(404, {"error": "unknown_request", "message": str(exc)})
        except RequestNotActiveError as exc:
            self._send_json(409, {"error": "request_not_active", "message": str(exc)})
        except (ValueError, PagedKVError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": "bad_request", "message": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive HTTP boundary
            self._send_json(500, {"error": "internal", "message": str(exc)})


def create_server(
    service: PagedKVService,
    host: str = "127.0.0.1",
    port: int = 0,
) -> ThreadingHTTPServer:
    handler: Type[BaseHTTPRequestHandler] = type(
        "BoundPagedKVHTTPHandler",
        (PagedKVHTTPHandler,),
        {"service": service},
    )
    return ThreadingHTTPServer((host, port), handler)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the paged KV inference API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--page-tokens", type=int, default=KVConfig.page_tokens)
    parser.add_argument("--kv-heads", type=int, default=KVConfig.kv_heads)
    parser.add_argument("--head-dim", type=int, default=KVConfig.head_dim)
    parser.add_argument("--vocab-size", type=int, default=KVConfig.vocab_size)
    args = parser.parse_args(argv)

    config = KVConfig(
        page_tokens=args.page_tokens,
        kv_heads=args.kv_heads,
        head_dim=args.head_dim,
        vocab_size=args.vocab_size,
    )
    service = PagedKVService(config)
    server = create_server(service, args.host, args.port)
    print(f"paged-kv-service listening on http://{args.host}:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

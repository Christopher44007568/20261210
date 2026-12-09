import http.client
import json
import threading
import unittest

from paged_kv_service import KVConfig, PagedKVService
from paged_kv_service.server import create_server


class HTTPAPITests(unittest.TestCase):
    server = None
    thread = None
    port = 0

    @classmethod
    def setUpClass(cls) -> None:
        config = KVConfig(
            page_tokens=4,
            kv_heads=1,
            head_dim=4,
            vocab_size=16,
            max_new_tokens=2,
        )
        cls.service = PagedKVService(config)
        cls.server = create_server(cls.service, "127.0.0.1", 0)
        cls.port = cls.server.server_port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def request(self, method: str, path: str, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        return response.status, json.loads(raw.decode("utf-8"))

    def test_health_submit_step_batch_and_release(self) -> None:
        status, health = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")

        status, snapshot = self.request(
            "POST",
            "/v1/requests",
            {"request_id": "http-request", "tokens": [1, 2, 3, 4, 5]},
        )
        self.assertEqual(status, 201, snapshot)
        self.assertEqual(snapshot["request_id"], "http-request")
        self.assertEqual(snapshot["page_count"], 2)

        status, step = self.request("POST", "/v1/requests/http-request/step", {})
        self.assertEqual(status, 200, step)
        self.assertIn("logits", step)

        status, batch = self.request(
            "POST",
            "/v1/batches/step",
            {"request_ids": ["http-request"]},
        )
        self.assertEqual(status, 200, batch)
        self.assertEqual(batch["request_ids"], ["http-request"])
        self.assertTrue(batch["results"][0]["finished"])

        status, release = self.request("POST", "/v1/requests/http-request/release", {})
        self.assertEqual(status, 200, release)
        self.assertEqual(release["request_id"], "http-request")

        status, stats = self.request("GET", "/v1/stats")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(stats["requests_total"], 1)

        status, missing = self.request("GET", "/v1/requests/missing")
        self.assertEqual(status, 404)

    def test_batch_endpoint_without_ids_uses_active_queue(self) -> None:
        status, snapshot = self.request(
            "POST",
            "/v1/requests",
            {"request_id": "http-batch", "tokens": [2, 3, 4, 5], "max_new_tokens": 1},
        )
        self.assertEqual(status, 201, snapshot)
        status, batch = self.request("POST", "/v1/batches/step", {"batch_size": 4})
        self.assertEqual(status, 200, batch)
        self.assertIn("http-batch", batch["request_ids"])
        self.request("POST", "/v1/requests/http-batch/release", {})


if __name__ == "__main__":
    unittest.main()

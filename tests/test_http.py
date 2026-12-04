import base64
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest

from papertool.app import Desk, Handler
from papertool.auth import Auth, totp
from papertool.store import Store
from tests.test_desk import FakeBroker, ORDER, ORDER_ID


class HttpTests(unittest.TestCase):
    def test_login_and_order_flow(self):
        self.check_login_and_order_flow("")

    def test_public_https_login_and_order_flow(self):
        self.check_login_and_order_flow("https://43.198.212.135")

    def check_login_and_order_flow(self, public_origin):
        seed = b"12345678901234567890"
        with TemporaryDirectory() as temp, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            store = Store(temp + "/papertool.db")
            broker = FakeBroker()
            server.desk = Desk(broker, store)
            server.auth = Auth(store, "student", "example-password-only", base64.b32encode(seed).decode())
            server.public_origin = public_origin
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            headers = {"Content-Type": "application/json"}

            def request(method, path, body=None):
                client.request(method, path, json.dumps(body) if body is not None else None, headers)
                response = client.getresponse()
                return response.status, response.headers, response.read()

            try:
                self.assertEqual(request("GET", "/api/health")[0], 200)
                if public_origin:
                    headers["Host"] = "43.198.212.135"
                    self.assertEqual(request("GET", "/")[0], 403)
                    headers["X-Forwarded-Proto"] = "https"
                    self.assertEqual(request("GET", "/api/health")[0], 401)
                    self.assertEqual(request("POST", "/login", {})[0], 403)
                    headers["Origin"] = "https://example.invalid"
                    self.assertEqual(request("POST", "/login", {})[0], 403)
                    headers["Origin"] = public_origin
                self.assertEqual(request("GET", "/")[0], 200)
                self.assertEqual(request("GET", "/api/positions")[0], 401)
                code = totp(seed, int(time.time()) // 30)
                status, login_headers, _ = request("POST", "/login", {
                    "username": "student", "password": "example-password-only", "totp": code,
                })
                self.assertEqual(status, 200)
                self.assertIn("HttpOnly", login_headers["Set-Cookie"])
                self.assertEqual("Secure" in login_headers["Set-Cookie"], bool(public_origin))
                headers["Cookie"] = login_headers["Set-Cookie"].split(";")[0]
                self.assertEqual(request("POST", "/api/orders", {"confirm": True})[0], 400)
                status, _, payload = request("POST", "/api/orders/preview", ORDER)
                self.assertEqual(status, 200)
                self.assertFalse(broker.sent)
                preview_id = json.loads(payload)["preview_id"]
                status, _, payload = request("POST", "/api/orders", {"confirm": True, "preview_id": preview_id})
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(payload)["id"], ORDER_ID)
                status, logout_headers, _ = request("POST", "/logout", {})
                self.assertEqual(status, 200)
                self.assertEqual("Secure" in logout_headers["Set-Cookie"], bool(public_origin))
                self.assertEqual(request("GET", "/api/positions")[0], 401)
            finally:
                client.close()
                server.shutdown()
                thread.join()

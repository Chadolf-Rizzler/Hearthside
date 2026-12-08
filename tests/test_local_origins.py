"""A page on another origin cannot drive her: the one rule both servers ask before a write. DNS rebinding lets
any domain answer as 127.0.0.1, so a write must come from her own page by her own name."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from flask import Flask
from starlette.testclient import TestClient

from tests._launch import settings_path

from web import origins
from web.app import app as gateway

CHAT_PORT, BRAIN_PORT = 53999, 52999


class Page(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (settings_path(self.root)).write_text(
            json.dumps({"chat_port": CHAT_PORT, "brain_port": BRAIN_PORT}), "utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def reason(self, method, path, origin, host, scheme="http"):
        return origins.refusal(method, path, origin=origin, host=host, scheme=scheme, root=self.root)


class OriginTests(Page):
    def test_her_own_pages_are_the_ports_settings_json_names(self):
        self.assertEqual(origins.allowed_origins(self.root),
                         frozenset({f"http://localhost:{CHAT_PORT}", f"http://127.0.0.1:{CHAT_PORT}",
                                    f"http://localhost:{BRAIN_PORT}", f"http://127.0.0.1:{BRAIN_PORT}"}))
        # no settings.json at all: the ports the setup writes
        (settings_path(self.root)).unlink()
        self.assertIn("http://localhost:53000", origins.allowed_origins(self.root))

    def test_a_local_origin_is_accepted(self):
        for origin in (f"http://localhost:{CHAT_PORT}", f"http://127.0.0.1:{CHAT_PORT}", ""):
            with self.subTest(origin=origin):
                self.assertEqual(self.reason("POST", "/api/wipe", origin, f"127.0.0.1:{CHAT_PORT}"), "")

    def test_a_foreign_origin_is_refused(self):
        for origin in ("https://other.test", "http://localhost:1", "null"):
            with self.subTest(origin=origin):
                self.assertTrue(self.reason("POST", "/api/tools/config", origin, f"127.0.0.1:{CHAT_PORT}"))

    def test_an_unexpected_host_is_refused(self):
        local = f"http://127.0.0.1:{CHAT_PORT}"
        for host in ("evil.test:53999", "", "127.0.0.1.evil.test:53999"):
            with self.subTest(host=host):
                self.assertTrue(self.reason("POST", "/api/tools/config", local, host))

    def test_her_tailnet_name_is_hers_and_serve_is_same_origin(self):
        self.assertTrue(origins.allowed_host("hearthside.tailnet-1234.ts.net:8447"))
        self.assertFalse(origins.allowed_host("hearthside.tailnet-1234.ts.net.evil.test:8447"))
        # Tailscale Serve serves the page and its API from one address: the request is same-origin
        host = "hearthside.tailnet-1234.ts.net:8447"
        self.assertEqual(self.reason("POST", "/api/persona/save", f"https://{host}", host, scheme="https"), "")

    def test_her_tools_and_persona_are_guarded_even_for_a_read(self):
        host = f"127.0.0.1:{CHAT_PORT}"
        for path in ("/api/tools", "/api/tools/config", "/api/persona"):
            with self.subTest(path=path):
                self.assertTrue(self.reason("GET", path, "https://other.test", host))
        self.assertEqual(self.reason("GET", "/api/status", "https://other.test", host), "")


class BrainGuardTests(Page):
    def test_the_brain_refuses_a_foreign_origin_and_an_unexpected_host(self):
        app = Flask(__name__)

        @app.route("/api/tools/config", methods=["GET", "POST"])
        def tools_config():
            return {"ok": True}

        origins.install(app, self.root)
        client = app.test_client()
        self.assertEqual(client.post("/api/tools/config", headers={"Origin": "https://other.test"}).status_code, 403)
        self.assertEqual(client.post("/api/tools/config",
                                    headers={"Origin": f"http://localhost:{CHAT_PORT}"}).status_code, 200)
        self.assertEqual(client.get("/api/tools/config", headers={"Origin": "https://other.test"}).status_code, 403)
        self.assertEqual(client.get("/api/tools/config", environ_overrides={
            "HTTP_HOST": f"evil.test:{CHAT_PORT}"}).status_code, 403)


class GatewayGuardTests(Page):
    def test_the_gateway_refuses_a_foreign_origin_and_an_unexpected_host(self):
        client = TestClient(gateway, base_url="http://127.0.0.1:53000")
        refused = client.post("/api/wipe", headers={"Origin": "https://other.test"}, json={})
        self.assertEqual(refused.status_code, 403)
        self.assertIn("her own page", refused.json()["detail"])
        rebound = TestClient(gateway, base_url="http://evil.test:53000")
        self.assertEqual(rebound.post("/api/wipe", json={}).status_code, 403)
        self.assertIn("not one of her addresses", rebound.post("/api/wipe", json={}).json()["detail"])


if __name__ == "__main__":
    unittest.main()

"""The access code: nothing of the person's is read or changed without it, whatever the request says of itself."""

import os
import stat
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from content.loader import Content
from core.access import COOKIE, access_code
from routes import OPEN, OPEN_UNDER, create_app

REMOTE = "phone.example.ts.net"


class Access(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.data.mkdir()
        (self.data / "settings.json").write_text('{"welcomed": true, "remote": ["%s"]}' % REMOTE)
        self.app = create_app(Content(Path(tmp.name) / "content"), 4228, self.data)
        self.code = access_code(self.data)

    def client(self, base="http://127.0.0.1:4228"):
        return TestClient(self.app, base_url=base, follow_redirects=False)  # no `with`: the background loops stay off

    def test_every_route_is_closed_without_it(self):
        def routes(found):
            for r in found:
                if inner := getattr(getattr(r, "original_router", None), "routes", None):  # an included router
                    yield from routes(inner)
                elif getattr(r, "methods", None):
                    yield r
        client, seen = self.client(), 0
        for route in routes(self.app.routes):
            if route.path in OPEN or route.path.startswith(OPEN_UNDER):
                continue
            for method in route.methods:
                r = client.request(method, route.path)
                self.assertEqual(r.status_code, 401 if route.path.startswith("/api/") else 303, (method, route.path))
                seen += 1
        self.assertGreater(seen, 50)

    def test_lies_do_not_open_it(self):
        for headers in ({"host": "127.0.0.1:1/static/?"}, {"host": "127.0.0.1:1/health?"}, {"origin": "http://127.0.0.1:4228"},
                        {"x-forwarded-for": "127.0.0.1"}, {"cookie": f"{COOKIE}="}, {"cookie": f"{COOKIE}=AAAA-AAAA-AAAA-AAAA"}):
            self.assertIn(self.client().get("/api/history", headers=headers).status_code, (400, 401), headers)
        for path in ("/static/../api/history", "/static/%2e%2e/api/history", "//api/history"):
            self.assertNotEqual(self.client().get(path).status_code, 200, path)
        phone = self.client(f"https://{REMOTE}")
        phone.cookies.set(COOKIE, self.code)
        for host in (REMOTE, f"{REMOTE}:1/x?"):
            self.assertIn(phone.post("/api/tools", json={}, headers={"host": host}).status_code, (400, 403), host)

    def test_code_opens_the_page_and_the_phone(self):
        for base, secure in (("http://127.0.0.1:4228", False), (f"https://{REMOTE}", True)):
            client = self.client(base)
            self.assertEqual(client.get("/").headers["location"], "/unlock")
            self.assertEqual(client.get("/unlock").status_code, 200)
            wrong = client.post("/api/unlock", json={"code": "AAAA"})
            self.assertEqual((wrong.status_code, wrong.headers.get("set-cookie")), (403, None))
            r = client.post("/api/unlock", json={"code": self.code.lower().replace("-", " ")})
            self.assertEqual((r.status_code, r.content), (204, b""))
            cookie = r.headers["set-cookie"]
            self.assertIn("HttpOnly", cookie)
            self.assertEqual("Secure" in cookie, secure)
            self.assertEqual(client.get("/").status_code, 200)
            self.assertEqual(client.get("/api/history").status_code, 200)

    def test_kept_private_and_made_again_when_broken(self):
        self.assertEqual(access_code(self.data), self.code)
        path = self.data / "access.key"
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        path.write_bytes(b"\xff\n")
        self.assertRegex(access_code(self.data), r"^\w{4}-\w{4}-\w{4}-\w{4}$")


if __name__ == "__main__":
    unittest.main()

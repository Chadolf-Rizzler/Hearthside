"""Whole-app review: with every kind of secret set, no read returns one, and every write route refuses
another site."""
import logging
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from starlette.routing import Route

from hearthside.app import create_app
from hearthside.content import Content

PORT = 8765
SAME = f"http://127.0.0.1:{PORT}"
TOKEN = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw0"
SECRETS = ["role-key-123456", "tts-key-123456", "tool-env-123456", TOKEN, "PRIVATE KEY"]
FAKE_MCP = str(Path(__file__).parent / "fixtures" / "fake_mcp.py")


def test_no_read_returns_a_secret_and_every_write_checks_the_origin(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    client = TestClient(create_app(Content(tmp_path / "content"), PORT, tmp_path / "data"), base_url=SAME)
    with client:
        role = {"url": "http://127.0.0.1:9/v1", "model": "m", "key": "role-key-123456"}
        assert client.put("/api/settings", json={"roles": {r: role for r in ("fast", "considered", "muse", "memory", "embeddings")},
                                                 "tts": {"url": "http://127.0.0.1:9", "key": "tts-key-123456"}}).is_success
        assert client.post("/api/tools", json={"name": "t", "command": f"{sys.executable} {FAKE_MCP}",
                                               "env": {"API_KEY": "tool-env-123456"}}).is_success
        assert client.put("/api/telegram", json={"token": TOKEN, "allowed": [1]}).is_success
        client.get("/api/push")  # creates the VAPID private key
        routes = [r for r in client.app.routes if isinstance(r, Route)]
        for r in routes:
            if "GET" in r.methods and "{" not in r.path and r.path != "/api/events":
                body = client.get(r.path).text
                assert not [s for s in SECRETS if s in body], r.path
        for r in routes:
            for method in r.methods & {"POST", "PUT", "PATCH", "DELETE"}:
                path = r.path.replace("{rel:path}", "x").replace("{", "").replace("}", "")
                res = client.request(method, path, json={}, headers={"origin": "http://evil.test"})
                assert res.status_code == 403, (method, r.path)
                res = client.request(method, path, json={}, headers={"sec-fetch-site": "cross-site"})
                assert res.status_code == 403, (method, r.path)
        assert client.get("/api/events", headers={"origin": "http://evil.test"}).status_code == 403
    assert not [s for s in SECRETS if s in caplog.text]

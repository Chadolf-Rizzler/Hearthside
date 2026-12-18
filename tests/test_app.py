import json

import pytest
from fastapi.testclient import TestClient

from hearthside.app import create_app
from hearthside.content import Content

PORT = 8765
SAME = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def content(tmp_path):
    return Content(tmp_path / "content")


@pytest.fixture
def client(content, tmp_path):
    return TestClient(create_app(content, PORT, tmp_path / "data"), base_url=SAME)


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "content": {"errors": 0, "warnings": 0}}


def test_pages_are_served(client):
    for page in ("/", "/settings", "/errors", "/static/app.js"):
        assert client.get(page).status_code == 200


def test_issues_endpoint_lists_file_and_field(client, content):
    (content.content_dir / "avatars" / "default.json").write_text(json.dumps({"name": "A", "type": "gif"}))
    client.post("/api/content/reload")
    [issue] = client.get("/api/content/issues").json()
    assert issue["file"].endswith("avatars/default.json") and issue["field"] == "type"
    assert client.get("/health").json()["content"]["errors"] == 1


def test_i18n_falls_back_to_english(client):
    assert client.get("/api/i18n/fr").json()["nav.settings"] == "Réglages"
    assert client.get("/api/i18n/zz").json()["nav.settings"] == "Settings"


@pytest.mark.parametrize("headers", [
    {"origin": "http://evil.example"},
    {"origin": f"http://evil.example:{PORT}"},  # DNS rebinding
    {"origin": "http://127.0.0.1:9999"},
    {"origin": "null"},
    {"referer": "http://evil.example/page"},
    {"sec-fetch-site": "cross-site"},
])
def test_cross_site_writes_are_refused(client, headers):
    assert client.post("/api/content/reload", headers=headers).status_code == 403


@pytest.mark.parametrize("headers", [{}, {"origin": SAME}, {"origin": f"http://localhost:{PORT}"}, {"referer": f"{SAME}/settings"}])
def test_same_origin_and_cli_writes_are_allowed(client, headers):
    assert client.post("/api/content/reload", headers=headers).status_code == 200


def test_rebinding_host_is_refused_even_for_reads(client):
    assert client.get("/health", headers={"host": f"evil.example:{PORT}"}).status_code == 400


def test_style_endpoint_and_background_image(client, content, tmp_path):
    styles = content.content_dir / "styles"
    (styles / "night.json").write_text(json.dumps({
        "name": "Night", "colors": {"accent": "rgb(10, 20, 30)"}, "fonts": {"body": '"Noto Sans", serif'},
        "background": "sky.png",
    }))
    (styles / "night").mkdir()
    (styles / "night" / "sky.png").write_bytes(b"\x89PNG fake")
    content.reload()
    client.put("/api/settings", json={"style": "night"})
    s = client.get("/api/style").json()
    assert s["colors"] == {"accent": "rgb(10, 20, 30)"} and s["background_image"].startswith("/api/style/background")
    assert client.get(s["background_image"]).content == b"\x89PNG fake"
    assert "night" in client.get("/api/settings").json()["styles"]


def test_ipv6_loopback_is_accepted(client):
    r = client.post("/api/content/reload", headers={"host": f"[::1]:{PORT}", "origin": f"http://[::1]:{PORT}"})
    assert r.status_code == 200


def test_server_listens_on_loopback_only():
    from hearthside.__main__ import loopback_sockets

    sockets = loopback_sockets(0)
    try:
        assert {s.getsockname()[0] for s in sockets} <= {"127.0.0.1", "::1"} and sockets
    finally:
        for s in sockets:
            s.close()

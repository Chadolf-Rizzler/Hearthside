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

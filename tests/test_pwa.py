import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from hearthside import app as app_module
from hearthside import push as push_module
from hearthside.app import create_app
from hearthside.chat import Chat
from hearthside.content import Content
from hearthside.settings import SettingsStore

PORT = 8765
SAME = f"http://127.0.0.1:{PORT}"
SUB = {"endpoint": "https://push.example.test/send/abc", "keys": {"p256dh": "BPkey_-", "auth": "authsecret"}}


def client(tmp_path, **kw) -> TestClient:
    return TestClient(create_app(Content(tmp_path / "content"), PORT, tmp_path / "data", **kw), base_url=SAME)


def test_manifest_worker_and_offline_page(tmp_path):
    with client(tmp_path) as c:
        m = c.get("/manifest.webmanifest")
        assert m.headers["content-type"].startswith("application/manifest+json")
        data = m.json()
        assert data["display"] == "standalone" and data["start_url"] == "/" and data["name"] == "Hearthside"
        for icon in data["icons"]:
            assert c.get(icon["src"]).headers["content-type"] == "image/png"
        sw = c.get("/sw.js")
        assert sw.headers["content-type"].startswith("text/javascript") and "__VERSION__" not in sw.text
        assert "skipWaiting" in sw.text and '"apply-update"' in sw.text  # only on the person's word
        assert "Try again" in c.get("/offline").text


def test_speech_detector_files_are_served_with_their_types(tmp_path):
    ort = "/static/vendor/onnxruntime-web-1.31.1/"
    with client(tmp_path) as c:
        for path, kind in [(f"{ort}ort.wasm.min.mjs", "text/javascript"), (f"{ort}ort-wasm-simd-threaded.mjs", "text/javascript"),
                           (f"{ort}ort-wasm-simd-threaded.wasm", "application/wasm"),
                           ("/static/vendor/silero_vad-6.3.onnx", "application/octet-stream")]:
            r = c.get(path)
            assert r.status_code == 200 and r.headers["content-type"].startswith(kind), path


def test_worker_version_follows_the_web_files(tmp_path, monkeypatch):
    web = tmp_path / "web"
    web.mkdir()
    (web / "app.js").write_text("one")
    monkeypatch.setattr(app_module, "WEB_DIR", web)
    before = app_module._web_version()
    assert app_module._web_version() == before
    (web / "app.js").write_text("two!")
    assert app_module._web_version() != before


def test_private_network_name_is_allowed_only_when_given(tmp_path):
    name = "box.tail1234.ts.net"
    with client(tmp_path) as c:
        assert c.get("/health", headers={"host": name}).status_code == 400
    with client(tmp_path / "remote", remote=[name]) as c:
        assert c.get("/health", headers={"host": name}).status_code == 200
        ok = c.post("/api/page", json={"visible": True}, headers={"host": name, "origin": f"https://{name}"})
        assert ok.status_code == 200
        plain = c.post("/api/page", json={"visible": True}, headers={"host": name, "origin": f"http://{name}"})
        assert plain.status_code == 403  # the proxy serves https: plain http is someone else
        assert c.get("/health", headers={"host": "evil.test"}).status_code == 400


def test_push_subscription_api(tmp_path, monkeypatch):
    pytest.importorskip("pywebpush")
    with client(tmp_path) as c:
        status = c.get("/api/push").json()
        assert status["installed"] and len(status["key"]) == 87 and status["devices"] == 0  # 65 bytes, base64url
        assert c.post("/api/push", json={**SUB, "endpoint": "http://push.example.test/x"}).status_code == 422
        assert c.post("/api/push", json=SUB, headers={"origin": "http://evil.test"}).status_code == 403
        assert c.post("/api/push", json=SUB).json()["devices"] == 1
        assert c.post("/api/push", json=SUB).json()["devices"] == 1  # the same device once
        saved = (tmp_path / "data" / "push.json").read_text()
        assert "PRIVATE KEY" in saved and "PRIVATE" not in json.dumps(c.get("/api/push").json())
        assert c.request("DELETE", "/api/push", json={"endpoint": SUB["endpoint"]}).json()["devices"] == 0
        monkeypatch.setattr(push_module, "installed", lambda: False)
        assert c.post("/api/push", json=SUB).status_code == 409
        assert c.app.state.chat.push.available() is False


def test_reminder_goes_by_push_when_no_page_is_seen_with_hidden_text(tmp_path, monkeypatch):
    pytest.importorskip("pywebpush")
    settings = SettingsStore(tmp_path / "data" / "settings.json")
    settings.update({"timezone": "Europe/Paris", "notify_hide_text": True})
    chat = Chat(Content(tmp_path / "content"), settings, httpx.AsyncClient(), tmp_path / "data")
    sent = []
    monkeypatch.setattr(chat.push, "_send", lambda sub, payload: sent.append(json.loads(payload)) or True)
    now = datetime.now(timezone.utc)

    async def run():
        chat.push.subscribe(push_module.Subscription.model_validate(SUB))
        rem = chat.reminders
        due = (now + timedelta(minutes=1)).astimezone(rem.store.tz).replace(tzinfo=None, second=0, microsecond=0)
        rem.store.add("my secret appointment", due)
        await rem.tick(now + timedelta(minutes=2))  # no page open at all
        assert rem.store.data.outbox == [] and rem._to_speak == []

    asyncio.run(run())
    assert len(sent) == 1 and "secret" not in json.dumps(sent[0])
    assert sent[0]["body"] == "You have a reminder." and sent[0]["tag"].startswith("reminder-")


def test_gone_device_is_forgotten(tmp_path, monkeypatch):
    settings = SettingsStore(tmp_path / "data" / "settings.json")
    chat = Chat(Content(tmp_path / "content"), settings, httpx.AsyncClient(), tmp_path / "data")
    chat.push.subscribe(push_module.Subscription.model_validate(SUB))
    monkeypatch.setattr(chat.push, "_send", lambda sub, payload: False)  # 404/410 from the push service
    assert asyncio.run(chat.push.notify("t", "b", "x")) == 0
    assert chat.push.data.subscriptions == []

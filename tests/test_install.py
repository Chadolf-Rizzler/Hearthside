import hashlib
import json

import httpx
import pytest

from hearthside import install
from hearthside.install import InstallError, Installer, download, file_state
from hearthside.launch import load_config
from hearthside.settings import SettingsStore

BODY = bytes(range(256)) * 400  # 100 KB
DIGEST = hashlib.sha256(BODY).hexdigest()


def server(body=BODY, honour_range=True, cut_after=None, log=None):
    def handler(request: httpx.Request) -> httpx.Response:
        rng = request.headers.get("range")
        (log if log is not None else []).append(rng)
        start = int(rng[6:-1]) if rng and honour_range else 0
        data = body[start:]

        def chunks():
            for i in range(0, len(data), 10_000):
                if cut_after is not None and i >= cut_after:
                    raise httpx.ReadError("connection lost")
                yield data[i:i + 10_000]

        return httpx.Response(206 if start else 200, content=chunks())
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_cut_download_resumes_from_the_part_file(tmp_path):
    dest = tmp_path / "m" / "model.bin"
    with pytest.raises(InstallError, match="run the installer again"):
        download(server(cut_after=30_000), "https://x.test/model.bin", dest, len(BODY), DIGEST)
    part = dest.with_name("model.bin.part")
    assert not dest.exists() and part.stat().st_size == 30_000 and file_state(dest, len(BODY), DIGEST) == "partial"
    log = []
    download(server(log=log), "https://x.test/model.bin", dest, len(BODY), DIGEST)
    assert log == ["bytes=30000-"] and dest.read_bytes() == BODY and not part.exists()
    download(server(log=log), "https://x.test/model.bin", dest, len(BODY), DIGEST)
    assert log == ["bytes=30000-"]  # already complete and verified: nothing fetched


def test_server_without_range_starts_over(tmp_path):
    dest = tmp_path / "model.bin"
    dest.with_name("model.bin.part").write_bytes(BODY[:5000])
    download(server(honour_range=False), "https://x.test/m", dest, len(BODY), DIGEST)
    assert dest.read_bytes() == BODY


def test_wrong_file_is_refused_and_never_kept(tmp_path):
    dest = tmp_path / "model.bin"
    bad = BODY[:-1] + b"\x00"
    with pytest.raises(InstallError, match="checksum"):
        download(server(body=bad), "https://x.test/m", dest, len(BODY), DIGEST)
    assert not dest.exists() and not dest.with_name("model.bin.part").exists()
    dest.write_bytes(bad)
    assert file_state(dest, len(BODY), DIGEST) == "corrupt"
    download(server(), "https://x.test/m", dest, len(BODY), DIGEST)  # a corrupt file is fetched again
    assert dest.read_bytes() == BODY


def test_check_only_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setitem(install.MODELS, "whisper", {"repo": "r", "revision": "v", "files": {"model.bin": (len(BODY), DIGEST)}})
    data = tmp_path / "data"
    out = []
    inst = Installer(tmp_path, data, tmp_path / "fish", ["voice"], check=True, cpu=True, yes=True,
                     http=server(log=(calls := [])), out=out.append)
    assert inst.go() is False
    assert calls == [] and not data.exists()
    assert any("model.bin: missing" in line for line in out)


def test_voice_install_then_rerun_and_the_persons_choices_kept(tmp_path, monkeypatch):
    monkeypatch.setitem(install.MODELS, "whisper", {"repo": "r", "revision": "v", "files": {"model.bin": (len(BODY), DIGEST)}})
    monkeypatch.setattr(Installer, "core", lambda self: None)  # no uv sync in tests
    data = tmp_path / "data"
    calls = []
    inst = Installer(tmp_path, data, tmp_path / "fish", ["voice"], check=False, cpu=True, yes=True,
                     http=server(log=calls), out=lambda _: None)
    assert inst.go()
    assert SettingsStore(data / "settings.json").value.stt_model == str(data / "models" / "faster-whisper-small")
    SettingsStore(data / "settings.json").update({"stt_model": "medium"})  # the person's own choice
    assert Installer(tmp_path, data, tmp_path / "fish", ["voice"], check=False, cpu=True, yes=True,
                     http=server(log=calls), out=lambda _: None).go()
    assert len(calls) == 1 and SettingsStore(data / "settings.json").value.stt_model == "medium"


def test_speech_server_entry_for_the_launcher_is_valid_and_replaced(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "launcher.json").write_text(json.dumps({"services": [{"name": "llm", "command": ["llama-server"]},
                                                                {"name": "tts", "command": ["old"]}]}))
    inst = Installer(tmp_path, data, tmp_path / "fish", ["tts"], check=False, cpu=True, yes=True, out=lambda _: None)
    inst.service({"name": "tts", "command": ["new"], "health": "http://127.0.0.1:8080/v1/health", "optional": True})
    services = load_config(data).services
    assert [(s.name, s.command) for s in services] == [("llm", ["llama-server"]), ("tts", ["new"])]

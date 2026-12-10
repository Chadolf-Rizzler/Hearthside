"""scripts/install.py: the decisions it makes and the files it writes, without installing anything. Offline."""
import contextlib
from tests._launch import settings_path, voice_install
import io
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.install as core
from scripts import install_voice
from scripts import install as scripts_steps

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def checkout(tmp_path, monkeypatch):
    """scripts/install.py looking at an empty checkout (the shipped templates only)."""
    for rel in ("config/settings.example.json", "config/messengers.example.json", "requirements.txt", "requirements-tts.txt"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    shutil.copytree(ROOT / "brain" / "persona_default", tmp_path / "brain" / "persona_default")
    monkeypatch.setattr(core, "ROOT", tmp_path)
    monkeypatch.setattr(core, "ENVS", tmp_path / "envs")
    install_voice.ROWS.clear()
    return tmp_path


def rows():
    return {name: (mark.strip(), detail) for mark, name, detail in install_voice.ROWS}


def test_gpu_line_parsing():
    assert core.parse_gpu("NVIDIA GeForce RTX 5080, 16303\n") == ("NVIDIA GeForce RTX 5080", 16303)
    assert core.parse_gpu("NVIDIA GeForce RTX 3060, 12288\nNVIDIA GeForce GT 710, 2048\n") == ("NVIDIA GeForce RTX 3060", 12288)
    assert core.parse_gpu("") is None and core.parse_gpu("No devices were found") is None


def test_a_gpu_that_shares_the_system_memory_is_a_gpu(tmp_path, monkeypatch):
    """A DGX Spark's GB10 has no memory of its own to report: nvidia-smi answers [N/A]. It used to be read as "no
    NVIDIA GPU", and setup installed the CPU builds. Its size is the machine's RAM."""
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       127540704 kB\nMemFree:        20512340 kB\n", encoding="ascii")
    assert core.system_ram_mib(meminfo) == 124551
    assert core.system_ram_mib(tmp_path / "absent") == 0
    monkeypatch.setattr(core, "system_ram_mib", lambda: 124551)
    gpu = core.parse_gpu("NVIDIA GB10, [N/A]\n")
    assert gpu == ("NVIDIA GB10", 124551)
    # where the system's memory cannot be read this way (Windows, macOS) the line stays what it was: no GPU found,
    # never "a GPU with 0 GB" that would bring the CUDA builds; and a later line with a size is still taken
    monkeypatch.setattr(core, "system_ram_mib", lambda: 0)
    assert core.parse_gpu("NVIDIA GB10, [N/A]\n") is None
    assert core.parse_gpu("Some GPU, [N/A]\nNVIDIA GeForce RTX 5090, 32607\n") == ("NVIDIA GeForce RTX 5090", 32607)


def test_settings_point_at_the_one_environment(checkout):
    cfg = core.settings_from_example("cuda")
    assert Path(cfg["app_python"]).parts == ("envs", "app", "bin", "python")
    assert cfg["stt"] == {"device": "cuda:0", "model": "large-v3-turbo", "compute_type": "float16"}
    assert cfg["tts"] == {"port": 8002}       # her one voice pack in data/voice/ needs no id
    assert cfg["embedder"]["model"] == "BAAI/bge-m3" and cfg["embedder"]["device"] == "cuda"
    assert "python" not in cfg["embedder"]      # the embedder runs with app_python too
    assert "services" not in cfg                # the launcher builds her voice server from "tts"
    cpu = core.settings_from_example("cpu")
    assert cpu["stt"] == {"device": "cpu", "model": "small", "compute_type": "int8"}
    assert cpu["embedder"]["device"] == "cpu"


def test_the_voice_server_comes_from_the_tts_section(checkout):
    """settings.json has no "services" block any more: the launcher builds her voice server from "tts" (its port)
    and the interpreter scripts/install_voice.py made in envs/tts."""
    cfg = core.settings_from_example("cuda")
    assert cfg["tts"] == {"port": 8002}
    assert "services" not in cfg


def test_an_environment_is_used_through_its_bin_python(checkout):
    (checkout / "envs" / "app" / "bin").mkdir(parents=True)
    (checkout / "envs" / "app" / "bin" / "python").write_bytes(b"")
    assert scripts_steps.env_python(checkout / "envs" / "app") == checkout / "envs" / "app" / "bin" / "python"
    assert core.settings_from_example("cuda")["app_python"] == str(Path("envs/app/bin/python"))


def make_envs(checkout, *names):
    for name in names:
        exe = scripts_steps.env_python(checkout / "envs" / name)
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b"")


def test_settings_json_is_created_once_and_never_changed(checkout):
    args = core.argparse.Namespace(check=False)
    core.ensure_settings("cuda", args)
    path = settings_path(checkout)
    assert rows()["settings.json"][0] == "OK" and "created" in rows()["settings.json"][1]
    install_voice.ROWS.clear()
    core.ensure_settings("cuda", args)           # its environments are not made yet: their own rows say why
    mark, detail = rows()["settings.json"]
    assert mark == "--" and "not made yet" in detail and f"see the {core.ROW_NAMES['app']} row" in detail
    make_envs(checkout, "app")
    before = path.read_bytes()
    install_voice.ROWS.clear()
    core.ensure_settings("cpu", args)                                    # other choices: the file stays as it is
    assert path.read_bytes() == before and rows()["settings.json"] == ("OK", "existing, not changed (its interpreters exist)")


def test_the_setup_creates_data_model_data_voice_and_data_rag_with_a_readme(checkout):
    """A fresh user gets all three folders, and a README.txt in each says what goes there (nothing is shipped)."""
    args = core.argparse.Namespace(check=False)
    core.ensure_asset_dirs(args)
    for name in ("model", "voice", "rag"):
        folder = checkout / "data" / name
        assert folder.is_dir() and (folder / "README.txt").is_file()
        assert "data/%s/" % name in folder.joinpath("README.txt").read_text("utf-8")
    assert "model3.json" in (checkout / "data" / "model" / "README.txt").read_text("utf-8")
    assert "character.json" in (checkout / "data" / "voice" / "README.txt").read_text("utf-8")
    assert "inbox/" in (checkout / "data" / "rag" / "README.txt").read_text("utf-8")
    # a README you edited is left as it is, and a re-run stays quiet
    (checkout / "data" / "model" / "README.txt").write_text("mine", "utf-8")
    install_voice.ROWS.clear()
    core.ensure_asset_dirs(args)
    assert (checkout / "data" / "model" / "README.txt").read_text("utf-8") == "mine"
    assert rows()["data folders"][0] == "OK"


def test_check_never_creates_the_data_folders(checkout):
    with pytest.raises(install_voice.SetupError, match="run this script without --check"):
        core.ensure_asset_dirs(core.argparse.Namespace(check=True))
    assert not (checkout / "data").exists()


def test_an_interpreter_outside_envs_that_is_gone_names_the_environment_to_use(checkout):
    cfg = core.settings_from_example("cuda")
    cfg["app_python"] = str(checkout / "elsewhere" / "python.exe")
    (settings_path(checkout)).write_text(json.dumps(cfg), "utf-8")
    make_envs(checkout, "app")
    with pytest.raises(install_voice.SetupError) as caught:
        core.ensure_settings("cuda", core.argparse.Namespace(check=False))
    message = str(caught.value)
    assert "as app_python, which does not exist" in message
    assert f"point app_python at {core.rel(scripts_steps.env_python(checkout / 'envs' / 'app'))}" in message


def test_a_rerun_after_an_interrupted_first_run_ends_with_ok_settings(checkout, monkeypatch):
    """The first run made settings.json, then stopped (Ctrl+C during the environment's torch download); the re-run
    makes the environment and its summary has no !! row for settings.json."""
    made = []

    def make_env(key, base_py, device, args):               # stands in for venv + torch + pip
        folder = core.ENV_SPECS[key][0]
        make_envs(checkout, folder)
        made.append(folder)
        exe = scripts_steps.env_python(core.ENVS / folder)
        install_voice.row("OK ", core.ROW_NAMES[key], f"{core.rel(exe)} (existing)")
        return exe

    monkeypatch.setattr(core, "ensure_env", make_env)
    monkeypatch.setattr(install_voice, "find_base_python", lambda explicit: (["py", "-3.11"], (3, 11, 9)))
    monkeypatch.setattr(core, "gpu_info", lambda: ("NVIDIA GeForce RTX 5080", 16303))
    monkeypatch.setattr(core, "ensure_speech_model", lambda vpy, device, args: install_voice.row("OK ", "speech model", "verified"))
    monkeypatch.setattr(core, "ensure_hf_model", lambda label, vpy, folder, repo, *rest: install_voice.row("OK ", label, repo))
    make_envs(checkout, "app")
    (settings_path(checkout)).write_text(json.dumps(core.settings_from_example("cuda")), "utf-8")
    with contextlib.redirect_stdout(io.StringIO()) as out:
        rc = core.core_setup([])
    got = rows()
    assert rc == 0, out.getvalue()
    assert made == ["app"]
    assert got["settings.json"][0] == "OK" and not any(mark == "!!" for mark, _ in got.values())
    assert list(got)[-3:] == ["settings.json", "Text her (Telegram)", "Hermes Agent"]   # then her channels
    assert "./hearthside.sh" in out.getvalue()


def test_the_embedder_model_named_in_settings_json_is_the_one_fetched(checkout):
    assert core.chosen_embedder_model() == "BAAI/bge-m3"
    cfg = core.settings_from_example("cuda")
    cfg["embedder"]["model"] = "intfloat/multilingual-e5-large"
    (settings_path(checkout)).write_text(json.dumps(cfg), "utf-8")
    assert core.chosen_embedder_model() == "intfloat/multilingual-e5-large"


def test_a_damaged_package_is_installed_again_but_never_torch_or_a_too_long_path():
    found = {"bad": {"cv2": "ImportError: DLL load failed while importing cv2: The specified module could not be found.",
                     "torch": "OSError: [WinError 126] fbgemm.dll", "PIL": "ImportError: cannot import name '_imaging'",
                     "resampy": "ImportError: DLL load failed while importing _box: The filename or extension is too long."},
             "broken": {"cv2": ["opencv-python==4.12.0.88"], "torch": ["torch==2.10.0+cu128"], "PIL": ["pillow==12.0.0"],
                        "resampy": ["resampy==0.4.3"]}}
    assert scripts_steps.damaged_dists(found) == ["opencv-python==4.12.0.88", "pillow==12.0.0"]
    assert scripts_steps.damaged_dists({"bad": {"faster_whisper": "ModuleNotFoundError"}, "broken": {}}) == []


def test_check_on_an_empty_checkout_lists_everything_and_changes_nothing(checkout, monkeypatch):
    monkeypatch.setattr(core, "gpu_info", lambda: ("NVIDIA GeForce RTX 5080", 16303))
    monkeypatch.setattr(scripts_steps, "hf_cached", lambda repo: None)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        rc = core.core_setup(["--check"])
    got = rows()
    assert rc == 1
    app_row = core.ROW_NAMES["app"]
    assert got[app_row][0] == "!!" and "not created yet" in got[app_row][1]
    assert got["settings.json"][0] == "!!"
    # the models are fetched by her environment's Python, so they wait for that environment to exist
    assert got["speech model"][0] == "--" and f"skipped: needs {app_row}" in got["speech model"][1]
    assert got["memory model"][0] == "--" and f"skipped: needs {app_row}" in got["memory model"][1]
    assert "Not ready: run this script without --check" in out.getvalue()
    assert sorted(p.name for p in checkout.iterdir()) == ["brain", "config", "requirements-tts.txt",
                                                          "requirements.txt"]


def load_setup():
    """scripts/install.py at the root, the one entry point of the setup on Windows and on Linux."""
    return core


def test_the_one_entry_point_runs_the_environments_then_her_voice():
    text = (ROOT / "scripts" / "install.py").read_text("utf-8")
    assert text.index("core_setup(core_arguments") < text.index("install_voice.main(voice_arguments")   # then her voice
    assert "HEARTHSIDE_SETUP_CHAIN" in text                              # one summary, not one per part
    for gone in ("scripts/setup_windows.ps1", "scripts/setup_linux.sh", "scripts/hearthside_python.sh"):
        assert not (ROOT / gone).exists(), gone


def test_the_setup_prefers_the_tested_versions_then_accepts_any_3_11_plus(monkeypatch):
    """The QA's hard "3.11 or 3.12" gate is gone: 3.13+ runs her app, with a warning; only <3.11 is refused."""
    setup = load_setup()
    monkeypatch.setattr(setup.shutil, "which",            # restored after the test: it is the global shutil module
                        lambda name: f"/usr/bin/{name}" if name in ("python3.12", "python3") else None)
    monkeypatch.setattr(setup, "version_of",
                        lambda command: {"python3.12": (3, 12), "python3": (3, 13),
                                         "python3.10": (3, 10)}.get(Path(command[0]).name))
    assert setup.SUPPORTED == ((3, 11), (3, 12))          # the versions tested end to end
    assert setup.find_base() == ["/usr/bin/python3.12"]  # 3.11 was not found, the tested 3.12 is used
    assert setup.find_base("python3") == ["python3"]      # 3.13 runs her app; her voice looks for its own 3.12
    assert setup.find_base("python3.12") == ["python3.12"]
    assert setup.find_base("python3.10") is None          # below the minimum


def test_the_version_rule_is_a_minimum_with_a_warning():
    setup = load_setup()
    assert setup.supported((3, 11)) and setup.supported((3, 12))
    assert setup.supported((3, 13)) and setup.supported((3, 14))
    assert not setup.supported((3, 10)) and not setup.supported(None)
    assert setup.is_tested((3, 11)) and setup.is_tested((3, 12)) and not setup.is_tested((3, 13))
    assert "newer" in setup.PYTHON_NEEDED or "3.11 or newer" in setup.PYTHON_NEEDED


# ---- the window it runs in: the ZIP's nested folder, another folder, another shell ---------------------------------
def test_the_inner_folder_of_a_github_zip_is_recognised():
    for name in ("Hearthside-main", "Hearthside-1.0.0", "hearthside-MAIN", "Hearthside-v1.2"):
        inner = Path("C:/Users/me/Downloads") / name / name
        assert scripts_steps.zip_outer(inner) == inner.parent, name
    assert scripts_steps.zip_outer(Path("C:/Hearthside")) is None
    assert scripts_steps.zip_outer(Path("C:/Users/me/Downloads/Hearthside-main")) is None          # unpacked "here": one level
    assert scripts_steps.zip_outer(Path("D:/Hearthside/Hearthside")) is None                        # a clone inside a clone's name


def test_the_cd_line_suits_the_posix_shell():
    root = Path("D:/Tools/Hearthside")
    expected = f'cd "{root}"'
    assert scripts_steps.cd_command(root, "powershell") == expected
    assert scripts_steps.cd_command(root, "cmd") == expected
    assert scripts_steps.cd_command(root, "bash") == expected


def test_caller_shell_is_the_posix_shell(monkeypatch):
    assert scripts_steps.caller_shell() == "bash"
    monkeypatch.setenv("HEARTHSIDE_CALLER_SHELL", "powershell.exe")
    monkeypatch.setenv("MSYSTEM", "MINGW64")
    assert scripts_steps.caller_shell() == "bash"


def test_a_window_outside_her_folder_gets_the_exact_cd_line(tmp_path):
    outer = tmp_path / "Hearthside-main"
    inner = outer / "Hearthside-main"
    inner.mkdir(parents=True)
    notes, cd = scripts_steps.folder_notes(inner, inner, "powershell")
    assert cd == f'cd "{inner}"' and notes == []                  # in the inner folder: fine, cd shown as a reminder
    notes, cd = scripts_steps.folder_notes(inner, outer, "powershell")
    assert cd == f'cd "{inner}"' and "outer folder of the ZIP" in notes[0] and cd in notes[0]
    system32 = tmp_path / "Windows" / "System32"
    system32.mkdir(parents=True)
    notes, cd = scripts_steps.folder_notes(inner, system32, "cmd")
    assert cd == f'cd "{inner}"' and str(system32) in notes[0]
    clone = tmp_path / "Hearthside"
    clone.mkdir()
    assert scripts_steps.folder_notes(clone, clone, "powershell") == ([], "")
    assert scripts_steps.folder_notes(clone, clone, "bash") == ([], "")


def test_the_summary_ends_with_the_cd_line_when_the_window_is_elsewhere(checkout, monkeypatch, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("HEARTHSIDE_CALLER_DIR", str(elsewhere))
    monkeypatch.delenv("MSYSTEM", raising=False)
    monkeypatch.setenv("HEARTHSIDE_CALLER_SHELL", "powershell.exe")
    monkeypatch.setattr(core, "gpu_info", lambda: None)
    monkeypatch.setattr(scripts_steps, "hf_cached", lambda repo: None)
    monkeypatch.setattr(core, "ensure_speech_model", lambda vpy, device, args: None)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        core.core_setup(["--check"])
    text = out.getvalue()
    assert f'cd "{checkout}"' in text and str(elsewhere) in text


# ---- the Hugging Face token ---------------------------------------------------------------------------------------
@pytest.fixture()
def no_token(tmp_path, monkeypatch):
    for var in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HF_HUB_DISABLE_IMPLICIT_TOKEN"):
        monkeypatch.setenv(var, "-")        # recorded first, so the HF_TOKEN the code sets is removed afterwards
        monkeypatch.delenv(var)
    saved = tmp_path / "hf" / "token"
    monkeypatch.setenv("HF_TOKEN_PATH", str(saved))
    return saved


def ns(**kw):
    import argparse
    return argparse.Namespace(**{"check": False, "no_token_prompt": False, **kw})


def test_a_token_already_set_is_used_without_asking(no_token, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_" + "x" * 30)
    mark, note = core.ask_hf_token(ns(), ask=lambda prompt: pytest.fail("asked"))
    assert mark.strip() == "OK" and "HF_TOKEN" in note and "x" * 30 not in note


def test_no_console_or_check_never_asks(no_token, monkeypatch):
    monkeypatch.setattr(core, "console_input", lambda: False)
    mark, note = core.ask_hf_token(ns(), ask=lambda prompt: pytest.fail("asked"))
    assert mark.strip() == "--" and "huggingface.co/settings/tokens" in note
    monkeypatch.setattr(core, "console_input", lambda: True)
    assert core.ask_hf_token(ns(check=True), ask=lambda prompt: pytest.fail("asked"))[0].strip() == "--"
    assert core.ask_hf_token(ns(no_token_prompt=True), ask=lambda prompt: pytest.fail("asked"))[0].strip() == "--"


def test_a_pasted_token_is_checked_set_and_saved_like_hf_auth_login(no_token, monkeypatch):
    monkeypatch.setattr(core, "console_input", lambda: True)
    token = "hf_" + "AbCd" * 8 + "wxyz"
    with contextlib.redirect_stdout(io.StringIO()) as out:
        mark, note = core.ask_hf_token(ns(), ask=lambda prompt: f"  {token} \n", check=lambda t: t == token)
    assert mark.strip() == "OK" and "...wxyz" in note and token not in note and token not in out.getvalue()
    assert "huggingface.co/settings/tokens" in out.getvalue()
    assert core.os.environ["HF_TOKEN"] == token
    assert no_token.read_text("utf-8") == token
    assert voice_install.hf_token(None)[0] == token                      # setup_tts.py finds it from now on
    del core.os.environ["HF_TOKEN"]
    assert voice_install.hf_token(None) == (token, "`hf auth login`")    # also in a new window (the saved file)


def test_enter_skips_and_a_wrong_token_is_not_kept(no_token, monkeypatch):
    monkeypatch.setattr(core, "console_input", lambda: True)
    with contextlib.redirect_stdout(io.StringIO()):
        assert core.ask_hf_token(ns(), ask=lambda prompt: "")[0].strip() == "--"
        mark, note = core.ask_hf_token(ns(), ask=lambda prompt: "hf_" + "z" * 30, check=lambda t: False)
        assert mark.strip() == "--" and "did not accept" in note
        mark, note = core.ask_hf_token(ns(), ask=lambda prompt: "my password", check=lambda t: True)
        assert mark.strip() == "--" and "start with hf_" in note
    assert not no_token.exists() and "HF_TOKEN" not in core.os.environ


# ---- Python 3.11 / 3.12 / 3.13 ------------------------------------------------------------------------------------
def test_python_3_11_and_3_12_are_allowed_3_13_is_not():
    ok = voice_install.ok_version
    assert ok((3, 11, 9)) and ok((3, 12, 7))
    assert not ok((3, 10, 14)) and not ok((3, 13, 1)) and not ok((3, 14, 0)) and not ok(None)
    assert "3.11" in core.PYTHON_NEEDED and "3.13" in core.PYTHON_NEEDED and "voice server" in core.PYTHON_NEEDED


def test_the_voice_half_is_skipped_with_a_reason_instead_of_failing_the_whole_setup(monkeypatch):
    """Python 3.13+: her app is installed, her voice is named as unavailable (numpy 1.26.4 stops at 3.12)."""
    monkeypatch.setattr(install_voice, "venv_python", lambda: Path("/nonexistent/envs/tts/bin/python"))

    def no_base(explicit):
        raise install_voice.SetupError("the voice engine needs Python 3.11 or 3.12")

    monkeypatch.setattr(install_voice, "find_base_python", no_base)
    assert install_voice.voice_available() is False
    monkeypatch.setattr(install_voice, "find_base_python", lambda explicit: (["python3.12"], (3, 12, 0)))
    assert install_voice.voice_available() is True
    text = (ROOT / "scripts" / "install.py").read_text("utf-8")
    assert "if install_voice.voice_available(args.python):" in text
    assert "Her app is installed and she answers in text" in text


def test_the_base_python_prefers_3_11_then_takes_3_12_and_refuses_3_13(monkeypatch):
    base = voice_install
    monkeypatch.setattr(shutil, "which", lambda name: None)
    def versions(table):
        monkeypatch.setattr(install_voice, "py_version", lambda cmd: table.get(" ".join(cmd[1:]) if cmd[0] == "py" else "self"))
    versions({"self": (3, 12, 7), "-3.11": (3, 11, 9), "-3.12": (3, 12, 7)})
    versions({"self": (3, 12, 7)})
    with contextlib.redirect_stdout(io.StringIO()) as out:
        cmd, v = base.find_base_python(None)
    assert v == (3, 12, 7) and "only 3.11 is tested" in out.getvalue()
    versions({"self": (3, 13, 1)})
    with pytest.raises(install_voice.SetupError, match="numpy"):
        base.find_base_python(None)


def test_check_says_when_an_update_changed_the_app_extra(checkout):
    import argparse
    py = scripts_steps.env_python(core.ENVS / "app")
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")
    (core.ENVS / "app" / "hearthside-requirements.sha256").write_text("an older extra", "utf-8")
    with pytest.raises(install_voice.SetupError, match="changed since it was installed"):
        core.ensure_env("app", [], "cpu", argparse.Namespace(check=True, reinstall=False))


# ---- the Hugging Face models: their weights fetched here, resumable ----------------------------------------------
def test_the_weight_files_are_the_ones_a_loader_reads():
    def f(name, size=10):
        return {"rfilename": name, "size": size, "lfs": {"sha256": "ab" * 32, "size": size}}
    bin_only = [f("pytorch_model.bin"), f("onnx/model.onnx_data"), {"rfilename": "config.json", "size": 5}]
    assert [w[0] for w in scripts_steps.weight_files(bin_only)] == ["pytorch_model.bin"]
    both = [f("model.safetensors"), f("pytorch_model.bin"), f("tokenizer.json")]
    assert [w[0] for w in scripts_steps.weight_files(both)] == ["model.safetensors"]
    sharded = [f("model-00001-of-00002.safetensors"), f("model-00002-of-00002.safetensors")]
    assert len(scripts_steps.weight_files(sharded)) == 2
    assert scripts_steps.weight_files([f("onnx/model.onnx")]) == []


def test_an_interrupted_weight_download_continues_where_it_stopped(tmp_path, monkeypatch):
    import hashlib
    import http.server
    import threading
    import urllib.parse
    data = bytes(range(256)) * 4096                      # 1 MB of weights
    sha = hashlib.sha256(data).hexdigest()
    commit = "c0ffee" * 6 + "abcd"
    ranges = []

    class Hub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/api/models/org/model/revision/main":
                body = json.dumps({"sha": commit, "siblings": [
                    {"rfilename": "config.json", "size": 2},
                    {"rfilename": "model.safetensors", "size": len(data), "lfs": {"sha256": sha, "size": len(data)}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
            assert path == f"/org/model/resolve/{commit}/model.safetensors", path
            start = 0
            if self.headers.get("Range"):
                start = int(self.headers["Range"].split("=")[1].split("-")[0])
                ranges.append(start)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            else:
                self.send_response(200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            self.wfile.write(data[start:])

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(install_voice, "HF", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setattr(scripts_steps, "HF", f"http://127.0.0.1:{server.server_address[1]}")   # prefetch lives here now
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setenv("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
    for var in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    target = tmp_path / "hub" / "models--org--model" / "snapshots" / commit / "model.safetensors"
    target.parent.mkdir(parents=True)
    (target.parent / "model.safetensors.part").write_bytes(data[:300_000])      # an earlier run stopped here
    env = tmp_path / "envs" / "app"
    env.mkdir(parents=True)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            note = scripts_steps.prefetch_weights("org/model", env)
            again = scripts_steps.prefetch_weights("org/model", env)
    finally:
        server.shutdown()
    assert target.read_bytes() == data and ranges == [300_000]
    assert "continuing at" in out.getvalue()
    assert "downloaded and checked" in note and "in place and checked" in again and ranges == [300_000]


def test_progress_lines_show_speed_and_what_is_left():
    line = voice_install.progress_line("model.safetensors", 1_000_000_000, 4_000_000_000, 10e6)
    assert "1,000 / 4,000 MB (25%)" in line and "10.0 MB/s" in line and "3.0 GB left" in line and "about 5 min" in line
    assert "50 KB/s" in voice_install.progress_line("x", 1, 10_000_000, 50e3)


def test_the_setup_ships_the_telegram_config_off_and_never_overwrites_it(checkout):
    """Text her exists after an install: config/messengers.json is created from its example, off, and an existing one
    (the page's save, a hand edit) is left exactly as it is."""
    core.ensure_messengers_config(SimpleNamespace(check=False))
    path = checkout / "config" / "messengers.json"
    doc = json.loads(path.read_text("utf-8"))
    assert doc["enabled"] is False and doc["telegram"]["enabled"] is False
    assert doc["telegram"]["allowed_user_ids"] == []
    assert rows()["Text her (Telegram)"][0] == "OK" and "off" in rows()["Text her (Telegram)"][1]
    path.write_text(json.dumps({"enabled": True, "telegram": {"enabled": True, "allowed_user_ids": [7]}}), "utf-8")
    install_voice.ROWS.clear()
    core.ensure_messengers_config(SimpleNamespace(check=False))
    assert json.loads(path.read_text("utf-8"))["enabled"] is True
    assert rows()["Text her (Telegram)"][0] == "OK" and "not changed" in rows()["Text her (Telegram)"][1]


def test_check_never_creates_the_telegram_config(checkout):
    with pytest.raises(install_voice.SetupError, match="run this script without --check"):
        core.ensure_messengers_config(SimpleNamespace(check=True))
    assert not (checkout / "config" / "messengers.json").exists()


def test_the_setup_configures_hermes_from_its_own_env(checkout, monkeypatch):
    """Hermes Agent installed: the setup writes its mcp_servers.json entry, key and all, and switches it on."""
    shutil.copyfile(ROOT / "config" / "mcp_servers.example.json", checkout / "config" / "mcp_servers.example.json")
    home = checkout / "Hermes home"
    home.mkdir()
    (home / ".env").write_text("API_SERVER_ENABLED=true\nAPI_SERVER_KEY=0123456789abcdef0123456789abcdef\n", "utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    core.ensure_hermes_agent(SimpleNamespace(check=False))
    doc = json.loads((checkout / "config" / "mcp_servers.json").read_text("utf-8"))
    entry = doc["mcpServers"]["hermes"]
    assert entry["enabled"] is True and entry["kind"] == "agent"
    assert entry["env"]["HERMES_API_KEY"] == "0123456789abcdef0123456789abcdef"
    assert entry["args"] == ["-m", "servers.hermes"] and entry["cwd"] == "."
    assert entry["autostart"]["args"] == ["gateway"] and entry["autostart"]["cwd"] == str(home)
    assert Path(entry["autostart"]["command"]).name in ("hermes", "hermes.exe")
    assert rows()["Hermes Agent"][0] == "OK"


def test_the_setup_leaves_hermes_alone_when_it_is_not_installed(checkout, monkeypatch):
    for name in ("LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HERMES_HOME", str(checkout / "nowhere"))       # Hermes's own override: no .env there
    core.ensure_hermes_agent(SimpleNamespace(check=False))
    assert not (checkout / "config" / "mcp_servers.json").exists()
    assert rows()["Hermes Agent"][0] == "--"
    assert voice_install.progress_line("x", 5_000_000, 0, 2e6) == "x: 5 MB so far, 2.0 MB/s"

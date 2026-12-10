"""Hearthside's setup (`python -m scripts.install [--check] [--reinstall] [--self-test] [--cpu]`): her environment,
models, settings.json and the config of her channels and documents, then her voice server. Safe to re-run;
scripts/install_voice.py holds the shared helpers."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import http.client
import importlib
import json
import logging
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from scripts import install_voice
from scripts.install_voice import (
    HF,
    OPENER,
    PY_RANGE,
    ROWS,
    UA,
    SetupError,
    Steps,
    Verified,
    disk_free_gb,
    extras,
    fetch,
    find_base_python,
    hf_token,
    log,
    ok_version,
    pip,
    pip_works,
    py_version,
    row,
    run,
    token_goes_to,
)


# ── What an environment really has: the import probe, the torch pins, settings.json.
# The one torch of the app environment (the voice server pins its own): the build tested with faster-whisper and silero-vad.
TORCH_VERSION = "2.10.0"
TORCH_PINS = {"torch": TORCH_VERSION, "torchaudio": "2.10.0"}
TORCH_INDEX = {"cuda": "https://download.pytorch.org/whl/cu128", "cpu": "https://download.pytorch.org/whl/cpu"}
TORCH_LOCAL = {"cuda": "+cu128", "cpu": "+cpu"}
TORCH_DISTS = ("torch", "torchaudio")   # installed from the PyTorch index only (ensure_torch)

PROBE = r"""
import importlib, json, logging, sys
out, bad, broken = {}, {}, {}
for name in sys.argv[1:]:
    try:
        mod = importlib.import_module(name)
        out[name] = str(getattr(mod, "__version__", "ok"))
    except Exception as e:
        bad[name] = (type(e).__name__ + ": " + str(e))[:200]
if bad:
    # installed but not importable (a damaged install that pip calls satisfied): which distributions hold the module,
    # as name==version, so exactly those files can be put in place again
    try:
        import importlib.metadata as md
        for dist in md.distributions():
            files = {str(f).replace("\\", "/") for f in (dist.files or [])}
            for name in bad:
                stem = name.replace(".", "/")
                if stem + "/__init__.py" in files or any(f.startswith(stem + ".") and "/" not in f[len(stem):]
                                                         for f in files):
                    broken.setdefault(name, []).append(dist.metadata["Name"] + "==" + dist.version)
    except Exception:
        logging.getLogger(__name__).debug("could not look up the broken modules' distributions", exc_info=True)
if "torch" in out:
    import torch
    out["_cuda"] = torch.version.cuda or ""
    out["_cuda_ok"] = bool(torch.cuda.is_available())
    out["_gpu"] = torch.cuda.get_device_name(0) if torch.cuda.is_available() else ""
print("PROBE " + json.dumps({"ok": out, "bad": bad, "broken": broken}))
"""


def env_python(folder: Path) -> Path:
    """The interpreter of an environment folder: bin/python."""
    return folder / "bin" / "python"


def probe(vpy: Path, modules: list[str]) -> dict:
    try:
        p = subprocess.run([str(vpy), "-I", "-c", PROBE, *modules], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": {}, "bad": {"python": f"{type(e).__name__}: {e}"}}
    line = next((ln for ln in reversed(p.stdout.splitlines()) if ln.startswith("PROBE ")), "")
    if not line:
        return {"ok": {}, "bad": {"python": (p.stderr.strip().splitlines() or [f"exit code {p.returncode}"])[-1][:300]}}
    return json.loads(line[len("PROBE "):])


def damaged_dists(found: dict) -> list[str]:
    """name==version of the distributions whose modules are installed but do not import (damaged files that pip calls
    satisfied), except the torch family (ensure_torch reinstalls those from the PyTorch index)."""
    out: list[str] = []
    for name, dists in (found.get("broken") or {}).items():
        if "too long" in str((found.get("bad") or {}).get(name, "")).lower():
            continue                     # a path too long for Windows: installing it again cannot fix that
        out += [d for d in dists if d.split("==")[0].lower() not in TORCH_DISTS and d not in out]
    return out


def torch_note(found: dict) -> str:
    if "torch" not in found["ok"]:
        return ""
    gpu = found["ok"].get("_gpu")
    return f"; torch {found['ok']['torch']}, " + (f"CUDA OK on {gpu}" if gpu else "CPU")


def digest(*parts) -> str:
    """SHA-256 of what pip installs: requirements.txt (the list of pinned specs, as text) and the
    constraints file that holds torch, in order."""
    h = hashlib.sha256()
    for part in parts:
        h.update(part.encode("utf-8") if isinstance(part, str) else part.read_bytes())
    return h.hexdigest()


# ── The Hugging Face side of the setup: the optional token, the cache, the model downloads.
HF_TOKEN_PAGE = "https://huggingface.co/settings/tokens"


def hf_token_file() -> Path:
    """Where `hf auth login` keeps the token: HF_TOKEN_PATH, else "token" in HF_HOME (~/.cache/huggingface)."""
    home = os.environ.get("HF_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "huggingface")
    return Path(os.environ.get("HF_TOKEN_PATH") or os.path.join(home, "token"))


def check_hf_token(token: str) -> Optional[bool]:
    """Does huggingface.co accept the token? True, False (HTTP 401/403), or None when it cannot be asked."""
    req = urllib.request.Request("https://huggingface.co/api/whoami-v2",
                                 headers={**UA, "Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except urllib.error.HTTPError as e:
        return False if e.code in (401, 403) else None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def hub_cache() -> Path:
    """The Hugging Face hub cache: HF_HUB_CACHE, else "hub" in HF_HOME (by default ~/.cache/huggingface/hub)."""
    home = os.environ.get("HF_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "huggingface")
    return Path(os.environ.get("HF_HUB_CACHE") or os.path.join(home, "hub"))


def hf_cached(repo: str) -> Optional[Path]:
    """The snapshot folder of a Hugging Face model in the local cache, or None (a plain file check)."""
    snaps = hub_cache() / f"models--{repo.replace('/', '--')}" / "snapshots"
    found = [s for s in snaps.glob("*") if (s / "config.json").is_file()] if snaps.is_dir() else []
    return found[0] if found else None


def hf_main_files(repo: str, token: Optional[str]) -> tuple[str, list[dict]]:
    """(commit, files) of the repository's main revision from the Hub API (a mirror's when HF_ENDPOINT names one):
    each file with its size and, for a large (LFS) file, its SHA-256."""
    url = f"{HF}/api/models/{repo}/revision/main?blobs=true"
    req = urllib.request.Request(url, headers=dict(UA))
    if token and token_goes_to(url):
        req.add_unredirected_header("Authorization", "Bearer " + token)
    with OPENER.open(req, timeout=60) as r:
        data = json.loads(r.read().decode("utf-8"))
    return str(data["sha"]), list(data.get("siblings") or [])


def weight_files(files: list[dict]) -> list[tuple[str, int, str]]:
    """(name, size, sha256) of the weight files a transformers loader reads from the repository's top folder: its
    .safetensors files when it has any (transformers prefers them), else its pytorch_model*.bin."""
    top = [f for f in files if "/" not in str(f.get("rfilename", "")) and (f.get("lfs") or {}).get("sha256")]
    safe = [f for f in top if f["rfilename"].endswith(".safetensors")]
    pick = safe or [f for f in top if re.fullmatch(r"pytorch_model(-\d+-of-\d+)?\.bin", f["rfilename"])]
    return [(str(f["rfilename"]), int(f["lfs"]["size"]), str(f["lfs"]["sha256"])) for f in pick]


def prefetch_weights(repo: str, folder: Path) -> str:
    """Prefetch the model's weight files into the Hugging Face cache as a resumable .part, checked against the Hub's
    SHA-256 (huggingface_hub restarts an interrupted file); '' when the Hub cannot be listed."""
    token = hf_token(None)[0]
    try:
        commit, files = hf_main_files(repo, token)
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError, KeyError, TypeError) as e:
        log(f"could not list the files of {repo} ({type(e).__name__}: {e}); its loader downloads them instead")
        return ""
    weights = weight_files(files)
    if not weights:
        return ""
    snap = hub_cache() / f"models--{repo.replace('/', '--')}" / "snapshots" / commit
    ver = Verified(folder / "hearthside-verified.json")
    got = []
    for name, size, sha in weights:
        url = f"{HF}/{repo}/resolve/{commit}/{name}"
        got.append(fetch(url, snap / name, size, sha, ver, label=f"{repo}: {name}",
                         auth=token if token and token_goes_to(url) else None))
    total = sum(size for _, size, _ in weights)
    return (f"{', '.join(n for n, _, _ in weights)} ({total / 1e9:.1f} GB) "
            + ("downloaded and checked" if "downloaded" in got else "in place and checked"))




EMBED_MODEL_DEFAULT = "BAAI/bge-m3"
# The speech recogniser's model per device (settings.json "stt" overrides it; see speech_asr in hearthside/config.py).
SPEECH_MODELS = {"gpu": "large-v3-turbo", "cpu": "small"}
# settings.json interpreter -> (the envs\ folder this script makes for it, the summary row of that environment)
SETTINGS_ENVS = {"app_python": ("app", "app (brain, speech, memory)")}


def rel_to(root: Path, path: Path) -> str:
    """A path as settings.json and the messages write it: relative to this folder when it is inside it."""
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _settings_from_example(root: Path, envs: Path, device: str) -> dict:
    """config/settings.example.json with this machine's interpreter (envs/app) and device (CPU without an NVIDIA GPU)."""
    cfg = json.loads((root / "config" / "settings.example.json").read_text(encoding="utf-8-sig"))
    cfg["app_python"] = rel_to(root, env_python(envs / "app"))
    if device == "cpu":
        cfg["stt"].update(device="cpu", model=SPEECH_MODELS["cpu"], compute_type="int8")
        cfg["embedder"].update(device="cpu")     # the launcher reads fp32 from it (hearthside/config.py)
    return cfg


def _read_settings(root: Path) -> dict:
    """settings.json as a dict ({} when it is missing or cannot be read)."""
    try:
        cfg = json.loads((root / "config" / "settings.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def _chosen_embedder_model(root: Path) -> str:
    """The embedder model an existing settings.json names, else config/settings.example.json's."""
    cfg = _read_settings(root)
    emb = (cfg.get("embedder") or {}).get("model") if isinstance(cfg.get("embedder"), dict) else None
    return str(emb or EMBED_MODEL_DEFAULT)


def _ensure_settings(root: Path, envs: Path, device: str, args) -> None:
    """settings.json: created from config/settings.example.json, or an existing one checked; an interpreter under envs\\
    that is not there yet is left to that environment's own row."""
    path = root / "config" / "settings.json"
    if not path.is_file():
        if args.check:
            raise SetupError("settings.json is not created yet: run this script without --check")
        cfg = _settings_from_example(root, envs, device)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        row("OK ", "settings.json", f"created from config/settings.example.json (her environment in envs\\, speech on "
                                    f"{cfg['stt']['device']})")
        return
    try:
        cfg = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(cfg, dict):
            raise ValueError("not a JSON object")
    except (OSError, ValueError) as e:
        raise SetupError(f"settings.json cannot be read ({e}): fix it, or delete it and run this script again (it is "
                         "created again from config/settings.example.json)") from e
    if not isinstance(cfg.get("app_python"), str) or not cfg["app_python"].strip():
        raise SetupError("settings.json names no app_python: point it at "
                         f"{rel_to(root, env_python(envs / 'app'))} (the environment this script makes), or delete "
                         "settings.json and run this script again")
    named = [("app_python", cfg.get("app_python"))]
    missing, waiting = [], []
    for key, value in named:
        if not value or not isinstance(value, str):
            continue
        given = Path(value) if Path(value).is_absolute() else root / value
        if given.is_file():
            continue
        folder, row_name = SETTINGS_ENVS[key]
        made = env_python(envs / folder)
        inside = given.resolve().is_relative_to(envs.resolve())
        if inside and not made.is_file():
            waiting.append(f"{value} (see the {row_name} row)")   # not made yet: that environment's row says why
        else:
            missing.append((key, value, made))
    if missing:
        key, value, made = missing[0]
        raise SetupError(f"settings.json names {value} as {key}, which does not exist" +
                         (f" (and {len(missing) - 1} more)" if len(missing) > 1 else "") +
                         f": point {key} at {rel_to(root, made)}" +
                         (", the environment this script made" if made.is_file() else "") +
                         ", or delete settings.json and run this script again (it is created again)")
    if waiting:
        row("-- ", "settings.json", f"existing, not changed; it names {', '.join(waiting)}, which is not made yet")
        return
    row("OK ", "settings.json", "existing, not changed (its interpreters exist)")


# ── The window the setup runs in: which shell, which folder, and can someone answer in it.
# GitHub's "Download ZIP" unpacks into a folder of that name inside a folder of that name.
ZIP_FOLDER = re.compile(r"Hearthside-(main|master|v?\d+(\.\d+)*[\w.+-]*)", re.IGNORECASE)


def same_folder(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))
    except OSError:
        return os.path.normcase(str(a)) == os.path.normcase(str(b))


def zip_outer(root: Path) -> Optional[Path]:
    """The outer folder when root is the inner folder of an unpacked GitHub ZIP, else None."""
    if ZIP_FOLDER.fullmatch(root.name) and root.parent.name.lower() == root.name.lower():
        return root.parent
    return None


def caller_dir() -> Path:
    """The folder of the window that started the setup (HEARTHSIDE_CALLER_DIR), else the current folder."""
    given = os.environ.get("HEARTHSIDE_CALLER_DIR", "").strip()
    return Path(given) if given else Path.cwd()


def caller_shell() -> str:
    """Which form of cd the summary prints: the POSIX shell."""
    return "bash"


def cd_command(root: Path, shell: str) -> str:
    """The cd line that takes a window into root."""
    return f'cd "{str(root).replace(chr(92), "/")}"'


def folder_notes(root: Path, caller: Path, shell: str) -> tuple[list[str], str]:
    """(notes, cd line) about the window that runs the setup: the next commands are relative to root, so a window
    elsewhere gets the exact cd line."""
    notes: list[str] = []
    outer = zip_outer(root)
    cd = ""
    if not same_folder(caller, root):
        cd = cd_command(root, shell)
        if outer is not None and same_folder(caller, outer):
            notes.append(f"Your window is in {outer}, the outer folder of the ZIP. Hearthside is the folder of the same "
                         f"name inside it: run {cd} before the next commands.")
        else:
            notes.append(f"Your window is in {caller}, not in the Hearthside folder: run {cd} before the next commands.")
    elif outer is not None:
        cd = cd_command(root, shell)
    return notes, cd


def console_input() -> bool:
    """True when a person can answer here (a real console): a pipe, a file or /dev/null never hangs an unattended run."""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError, OSError):
        return False
    except Exception:
        return False

# ── Her environment, the models, config/settings.json.
ROOT = Path(__file__).resolve().parent.parent
ENVS = ROOT / "envs"
# name, folder under envs/, extra in pyproject.toml, torch packages, modules that must import. One environment for
# the whole stack; her voice server keeps its own (envs/tts), as Fish Speech pins its own torch and numpy.
ENV_SPECS = {
    "app": ("app", "app", ("torch", "torchaudio"),
            ["flask", "flask_cors", "flask_socketio", "socketio", "requests", "dotenv", "numpy",
             "tzdata", "torch", "torchaudio", "soundfile", "fastapi", "uvicorn", "faster_whisper", "ctranslate2",
             "silero_vad", "aiohttp", "multipart", "sentence_transformers", "transformers", "huggingface_hub"]),
}
ROW_NAMES = {"app": "app (brain, speech, memory)"}


# ---- small helpers ----------------------------------------------------------------------------------------------
def rel(path: Path) -> str:
    """A path as settings.json and the messages write it: relative to this folder when it is inside it."""
    return rel_to(ROOT, path)


def gpu_info() -> Optional[tuple[str, int]]:
    """(name, total MiB) of the first NVIDIA GPU, from nvidia-smi; None without one (or without its driver)."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        p = subprocess.run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"], capture_output=True,
                           text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_gpu(p.stdout) if p.returncode == 0 else None


def parse_gpu(text: str) -> Optional[tuple[str, int]]:
    for line in text.splitlines():
        name, _, mib = line.rpartition(",")
        if name.strip() and mib.strip().isdigit():
            return name.strip(), int(mib.strip())
        if name.strip() and mib.strip() == "[N/A]":     # unified memory (a DGX Spark's GB10): the GPU shares the RAM
            ram = system_ram_mib()
            if ram:                                     # known on Linux only: elsewhere the line means what it meant
                return name.strip(), ram
    return None


def system_ram_mib(meminfo: Path = Path("/proc/meminfo")) -> int:
    """Total system RAM in MiB (Linux), 0 when unknown."""
    try:
        for line in meminfo.read_text(encoding="ascii").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


# ---- the Hugging Face token -------------------------------------------------------------------------------------
def ask_hf_token(args: argparse.Namespace, ask=None, check=None) -> tuple[str, str]:
    """(mark, note) for the summary: a token already set is used as it is, otherwise a console is asked for one
    (optional); a pasted one is checked, set as HF_TOKEN and saved where `hf auth login` saves it."""
    token, where = hf_token(None)
    if token:
        return "OK ", f"from {where}: the model downloads run at full speed"
    if args.check or args.no_token_prompt or not console_input():
        return "-- ", (f"none (optional: Hugging Face may throttle the downloads without one; make a free Read token at "
                       f"{HF_TOKEN_PAGE} and set $env:HF_TOKEN = \"hf_...\" before the setup)")
    print("\n[setup] Optional: a free Hugging Face token makes the model downloads much faster (without one,\n"
          "        Hugging Face can slow them to about 50 KB/s). Make one at " + HF_TOKEN_PAGE + "\n"
          "        (Create new token, type Read), copy it, paste it here (right-click or Ctrl+V: it stays hidden)\n"
          "        and press Enter. Or just press Enter to go on without one.", flush=True)
    try:
        token = ((ask or getpass.getpass)("[setup] Hugging Face token (Enter skips): ") or "").strip()
    except EOFError:
        print(flush=True)
        token = ""
    if not token:
        return "-- ", "skipped (the downloads may be slow; run this again with a token if they crawl)"
    if not token.startswith("hf_") or len(token) < 20:
        return "-- ", "that was not a Hugging Face token (they start with hf_): going on without one"
    accepted = (check or check_hf_token)(token)
    if accepted is False:
        return "-- ", "Hugging Face did not accept that token (HTTP 401): going on without one"
    os.environ["HF_TOKEN"] = token
    saved = hf_token_file()
    try:
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(token, encoding="utf-8")
        kept = f"saved in {saved}, where `hf auth login` keeps it (delete that file to forget it)"
    except OSError as e:
        kept = f"used for this run only (it could not be saved in {saved}: {e})"
    return "OK ", (f"...{token[-4:]} {'accepted by Hugging Face' if accepted else 'set (Hugging Face did not answer the check)'}"
                   f"; {kept}")


# ---- environments -----------------------------------------------------------------------------------------------
def make_env(folder: Path, base_py: list[str]) -> tuple[Path, str]:
    """An environment at folder (created, repaired or reused); returns (python, how)."""
    vpy = env_python(folder)
    if vpy.is_file():
        v = py_version([str(vpy)])
        if v is not None and not ok_version(v):
            raise SetupError(f"{rel(folder)} uses Python {'.'.join(map(str, v))}; Hearthside needs {PY_RANGE}: "
                             f"delete the folder {rel(folder)} and run this script again")
        if v is not None and pip_works(vpy):
            kind = "conda environment" if (folder / "conda-meta").is_dir() else "existing"
            return vpy, f"Python {'.'.join(map(str, v))}, {kind}"
        if (folder / "conda-meta").is_dir():
            raise SetupError(f"{rel(folder)} is a conda environment whose Python does not start or has no pip: delete "
                             "the folder and run this script again (it makes a venv)")
        log(f"{rel(folder)} is incomplete; creating it again")
        clear = True
    else:
        clear = folder.is_dir() and any(folder.iterdir())
    folder.parent.mkdir(parents=True, exist_ok=True)
    run(base_py + ["-m", "venv", *(["--clear"] if clear else []), str(folder)])
    vpy = env_python(folder)
    if not pip_works(vpy):
        raise SetupError(f"{rel(folder)} was created without pip" +
                         (" (Debian/Ubuntu: sudo apt install python3.11-venv)" if sys.platform.startswith("linux") else ""))
    run([str(vpy), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-U", "pip", "wheel"])
    v = py_version([str(vpy)]) or (0, 0, 0)
    return vpy, f"Python {'.'.join(map(str, v))}, {'created again' if clear else 'created'}"


def ensure_torch(vpy: Path, folder: Path, packages: tuple[str, ...], device: str, reinstall: bool) -> Optional[Path]:
    """torch (and torchaudio) at TORCH_PINS for this device, held by a constraints file; None when the
    environment needs no torch."""
    if not packages:
        return None
    want = {p: f"{TORCH_PINS[p]}{TORCH_LOCAL[device]}" for p in packages}
    found = probe(vpy, list(packages))
    have = found["ok"]
    good = all(have.get(p, "").split("+")[0] == TORCH_PINS[p] for p in packages)
    if device == "cuda":
        good = good and str(have.get("_cuda") or "").startswith("12.8")
    elif device == "cpu":
        good = good and not have.get("_cuda")
    damaged = [p for p in packages if p in found.get("broken", {})]
    if not good or reinstall:
        log(f"installing {' + '.join(f'{p} {want[p]}' for p in packages)} into {rel(folder)} "
            f"({'CUDA 12.8' if device == 'cuda' else device}; about 3 GB, downloaded once for every environment)")
        idx = ["--index-url", TORCH_INDEX[device]]
        pip(vpy, *idx, *(f"{p}=={want[p]}" for p in packages))
        # installed but damaged, or --reinstall: pip calls the build satisfied, so put the same files in place again
        redo = list(dict.fromkeys(damaged + ([p for p in packages if p in have] if reinstall else [])))
        if redo:
            pip(vpy, *idx, "--force-reinstall", "--no-deps", *(f"{p}=={want[p]}" for p in redo))
    cons = folder / "hearthside-constraints.txt"
    cons.write_text("".join(f"{p}=={want[p]}\n" for p in packages), encoding="utf-8")
    return cons


def ensure_env(key: str, base_py: list[str], device: str, args: argparse.Namespace) -> Path:
    """One environment: venv, torch, requirements.txt (pip only when it changed), then its imports."""
    name, group, torch_pkgs, modules = ENV_SPECS[key]
    specs = extras(group)
    folder = ENVS / name
    if args.check:
        vpy = env_python(folder)
        if not vpy.is_file():
            raise SetupError(f"{rel(folder)} is not created yet: run this script without --check")
        how = "existing"
    else:
        vpy, how = make_env(folder, base_py)
    if args.check:      # the constraints file the last install wrote (torch pins), to compare the stamp with
        cons = folder / "hearthside-constraints.txt" if torch_pkgs and (folder / "hearthside-constraints.txt").is_file() else None
    else:
        cons = ensure_torch(vpy, folder, torch_pkgs, device, args.reinstall)
    stamp = folder / "hearthside-requirements.sha256"
    want = digest("\n".join(specs), *([cons] if cons else []))
    fresh = stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == want
    if args.check and stamp.is_file() and not fresh:
        # an update (git pull) changed the extra since it was installed: the imports may still pass
        raise SetupError(f"the {group!r} requirements file changed since it was installed into {rel(folder)}: run this "
                         "script without --check")
    found = probe(vpy, modules)
    if not args.check and (args.reinstall or not fresh or found["bad"]):
        req = folder / "hearthside-requirements.txt"    # what pip installs, written from pyproject.toml
        req.write_text("\n".join(specs) + "\n", encoding="utf-8")
        log(f"installing the {group!r} requirements file into {rel(folder)}" +
            (" (torch stays pinned)" if cons else ""))
        pip(vpy, "-r", str(req), *(["-c", str(cons)] if cons else []))
        stamp.write_text(want, encoding="utf-8")
        found = probe(vpy, modules)
        how += f"; {group} extra installed"
        redo = damaged_dists(found)
        if redo:
            log(f"installing {', '.join(redo)} into {rel(folder)} again: installed, but it does not import (damaged files)")
            pip(vpy, "--force-reinstall", "--no-deps", *redo, *(["-c", str(cons)] if cons else []))
            found = probe(vpy, modules)
            how += f"; {', '.join(d.split('==')[0] for d in redo)} installed again"
    if found["bad"]:
        names = ", ".join(f"{k} ({v})" for k, v in list(found["bad"].items())[:3])
        raise SetupError(f"{rel(vpy)}: these do not import: {names}. "
                         + ("Run this script without --check" if args.check else
                            "Run this script again with --reinstall; if it repeats, see the pip output above"))
    if device == "cuda" and "torch" in torch_pkgs and not found["ok"].get("_cuda_ok"):
        raise SetupError(f"{rel(vpy)}: torch {found['ok'].get('torch')} does not see the GPU (CUDA): update the NVIDIA "
                         "driver (https://www.nvidia.com/drivers), then run this script again; or run it with --cpu")
    row("OK ", ROW_NAMES[key], f"{rel(vpy)} ({how}{torch_note(found)})")
    return vpy


# ---- the folders for the assets you supply: both are licensed, so nothing is downloaded or bundled ----------------
MODEL_README = """\
Put a Live2D Cubism 3/4 model in this folder (data/model/). Its files are yours to add.

The documented layout puts a model's own files directly here, with one *.model3.json at the top:
  data/model/Monika.model3.json
  data/model/Monika.moc3
  data/model/texture_00.png
  data/model/Monika.physics3.json
  data/model/motions/idle.motion3.json

One folder per model works too, each with its *.model3.json at its top:
  data/model/Monika/Monika.model3.json

The model3.json names its textures, motions, physics and pose files as paths relative to itself: they must all be
present. No Live2D model is shipped with Hearthside (models are licensed by their authors, and Cubism has its own
terms), so add your own. When no model is found, the page and `./hearthside.sh check` say where the files go.
"""

VOICE_README = """\
Put a Fish Speech voice pack in this folder (data/voice/). Its files are yours to add.

  data/voice/character.json
  data/voice/references/emotions.json
  data/voice/references/<clip>.wav     one short reference clip per emotion tag, with its transcript

One pack per subfolder works too (data/voice/<name>/character.json). No voice pack is shipped with Hearthside:
voices are licensed by their owners. `./hearthside.sh check` reports what is missing; see docs/INSTALL.md.
"""

RAG_README = """\
This folder holds her index, not your documents: they stay where they are.

  data/rag/inbox/notes.md              a file added from the page, in collection "general"
  data/rag/inbox/<collection>/<file>   an upload; one folder under inbox/ is one collection
  data/rag/index.json                  her index (made by the brain; do not edit)
  data/rag/vectors.f32                 their vectors (made by the brain; do not edit)

Settings -> Her documents switches the knowledge base on and names the folders to read: absolute paths such as
/home/you/Documents, scanned in place (nothing is copied, moved or mounted). Each folder is one collection.
The setup only makes this folder: the documents are yours.
"""


def _ensure_asset_dirs(root: Path, args) -> None:
    """data/model/ and data/voice/, each with a README.txt that says what goes there (an existing one is kept)."""
    made, there = [], []
    for name, text in (("model", MODEL_README), ("voice", VOICE_README), ("rag", RAG_README)):
        folder = root / "data" / name
        readme = folder / "README.txt"
        if folder.is_dir() and readme.is_file():
            there.append(f"data/{name}/")
            continue
        if args.check:
            raise SetupError(f"data/{name}/ is not created yet: run this script without --check")
        folder.mkdir(parents=True, exist_ok=True)
        if not readme.exists():
            readme.write_text(text, encoding="utf-8")
        made.append(f"data/{name}/")
    if made:
        row("OK ", "data folders", f"created {', '.join(made)}, with a README.txt that says what goes there")
    else:
        row("OK ", "data folders", f"{', '.join(there)} already there")


# ---- models -----------------------------------------------------------------------------------------------------
def chosen_speech_model(device: str) -> str:
    """The speech model an existing settings.json names ("stt" model), else the default for this machine's device."""
    cfg = read_settings()
    stt = cfg.get("stt") if isinstance(cfg.get("stt"), dict) else {}
    name = stt.get("model")
    return str(name) if isinstance(name, str) and name else SPEECH_MODELS["gpu" if device == "cuda" else "cpu"]


def ensure_speech_model(vpy: Path, device: str, args: argparse.Namespace) -> None:
    """The faster-whisper model into the Hugging Face cache, fetched by install_voice.py's --speech-model mode in the
    speech environment (the only one with faster-whisper installed)."""
    model = chosen_speech_model(device)
    cmd = [str(vpy), "-X", "utf8", "-m", "scripts.install_voice", "--speech-model", model,
           *(["--verify"] if args.check else [])]
    p = subprocess.run(cmd, cwd=str(ROOT), capture_output=args.check, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise SetupError(f"the speech model {model} is not in the Hugging Face cache" + (
            ": run this script without --check" if args.check else
            f" (see the lines above): check the internet connection and run this script again, or {rel(vpy)} "
            f"python -m scripts.install_voice --speech-model {model}"))
    row("OK ", "speech model", f"{model} in the Hugging Face cache")


def ensure_hf_model(label: str, vpy: Path, folder: Path, repo: str, cmd: list[str], size: str,
                    args: argparse.Namespace) -> None:
    """A model the service downloads into the Hugging Face cache on its first start, fetched now instead: the
    service's own loader runs once with --download. A marker in the environment folder records that it finished."""
    marker = folder / "hearthside-model.json"
    try:
        done = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        done = {}
    if Path(repo).expanduser().is_dir():           # settings.json names a model folder on this PC: nothing to fetch
        row("OK ", label, f"{repo} (a folder on this PC)")
        return
    snap = hf_cached(repo)
    if snap is not None and (done.get("model") == repo or args.check):
        row("OK ", label, f"{repo} in the Hugging Face cache ({snap.parent.parent})")
        return
    if args.check:
        raise SetupError(f"{repo} ({size}) is not downloaded yet: run this script without --check (otherwise the first "
                         "start downloads it)")
    log(f"downloading {repo} ({size}) into the Hugging Face cache (a public model; a Hugging Face token only makes it "
        "faster)")
    try:
        weights = prefetch_weights(repo, folder)
    except SetupError as e:
        raise SetupError(f"{repo} could not be downloaded: {e}. Run this script again: the download continues where it "
                         "stopped") from e
    # HF_HUB_VERBOSITY=error: the "unauthenticated requests" notice is not a problem. DISABLE_SAFETENSORS_CONVERSION:
    # without it, a .bin-only model (BAAI/bge-m3) also fetches a converted 2.3 GB model.safetensors.
    env = {**os.environ, "HF_HUB_VERBOSITY": os.environ.get("HF_HUB_VERBOSITY") or "error",
           "DISABLE_SAFETENSORS_CONVERSION": "1"}
    p = subprocess.run([str(vpy), "-X", "utf8", *cmd], cwd=str(ROOT), text=True, encoding="utf-8", errors="replace",
                       env=env)
    snap = hf_cached(repo)
    if p.returncode != 0 or snap is None:
        raise SetupError(f"{repo} could not be downloaded (see the lines above): check the internet connection and "
                         "run this script again (finished files are kept)")
    marker.write_text(json.dumps({"model": repo, "snapshot": str(snap), "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}),
                      encoding="utf-8")
    row("OK ", label, f"{repo} in the Hugging Face cache ({snap.parent.parent}, downloaded"
                      + (f"; {weights}" if weights else "") + ")")


# config/settings.json
def read_settings() -> dict:
    """settings.json as a dict ({} when it is missing or cannot be read)."""
    return _read_settings(ROOT)


def chosen_embedder_model() -> str:
    """The embedder model an existing settings.json names, else settings.example.json's."""
    return _chosen_embedder_model(ROOT)


def settings_from_example(device: str) -> dict:
    """settings.example.json with this machine's environment and device."""
    return _settings_from_example(ROOT, ENVS, device)


def ensure_settings(device: str, args: argparse.Namespace) -> None:
    """settings.json: created from settings.example.json, or an existing one checked."""
    return _ensure_settings(ROOT, ENVS, device, args)


def ensure_asset_dirs(args: argparse.Namespace) -> None:
    """data/model/, data/voice/ and data/rag/: the folders her Live2D model, her voice pack and her documents go in."""
    return _ensure_asset_dirs(ROOT, args)


# ---- her persona: brain/persona_default/ ships, brain/persona/ is the personal copy ---------------------------
PERSONA_FILES = ("deep.txt", "surface.txt", "thinking.txt")


def _ensure_persona(root: Path, args) -> None:
    """brain/persona/ (the personal copy, git-ignored): each missing template and shared fragment is copied from
    brain/persona_default/, the one that ships. An existing file is never overwritten: that folder is where she is
    edited, from the page or by hand."""
    source = root / "brain" / "persona_default"
    target = root / "brain" / "persona"
    copies = [(name, source / name, target / name) for name in PERSONA_FILES]
    shared = source / "shared"
    if shared.is_dir():
        copies += [(f"shared/{frag.name}", frag, target / "shared" / frag.name) for frag in sorted(shared.glob("*.txt"))]
    copied, missing = [], []
    for label, src, dst in copies:
        if dst.is_file():
            continue                      # hers already: this script never touches the personal copy
        if args.check:
            missing.append(label)
            continue
        if not src.is_file():
            raise SetupError(f"{rel_to(root, src)} is missing: the default persona does not ship (reinstall Hearthside)")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        copied.append(label)
    if missing:
        raise SetupError(f"brain/persona/ is missing {', '.join(missing)}: run this script without --check (the default "
                         "persona is copied in)")
    if copied:
        row("OK ", "persona", f"copied {', '.join(copied)} into brain/persona/ (yours to edit; git ignores it)")
    else:
        row("OK ", "persona", "brain/persona/ already there, not changed (your copy)")


def ensure_persona(args: argparse.Namespace) -> None:
    """Her persona: the shipped default copied into brain/persona/, the personal copy git ignores."""
    return _ensure_persona(ROOT, args)


# config/mcp_servers.json
HERMES_KEY_MIN = 16       # Hermes refuses to open its API server with a shorter API_SERVER_KEY


def ensure_hermes_agent(args) -> None:
    """config/mcp_servers.json: switch Hermes on for the tool layer, its key taken from Hermes's own .env."""
    return _ensure_hermes_agent(ROOT, args)


def _hermes_home() -> Optional[Path]:
    """The folder whose .env holds API_SERVER_KEY: HERMES_HOME when set, else Hermes's own homes by platform."""
    if os.environ.get("HERMES_HOME"):
        homes = [Path(os.environ["HERMES_HOME"])]        # Hermes's own override: nothing else is looked at
    else:
        homes = []
        if os.environ.get("LOCALAPPDATA"):
            homes.append(Path(os.environ["LOCALAPPDATA"]) / "hermes")      # Windows
        homes.append(Path.home() / ".hermes")                            # Linux and macOS
        homes.append(Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "hermes")
    return next((home for home in homes if (home / ".env").is_file()), None)


def _hermes_autostart(home: Optional[Path]) -> dict:
    """`hermes gateway` on this machine: the binary Hermes installed, else the name on the PATH."""
    exe = (home / "bin" / ("hermes.exe" if os.name == "nt" else "hermes")) if home else None
    command = str(exe) if exe is not None and exe.is_file() else (shutil.which("hermes") or "")
    if not command:
        fallback = Path.home() / ".local" / "bin" / "hermes"
        command = str(fallback) if fallback.is_file() else "hermes"
    auto = {"command": command, "args": ["gateway"]}
    if home is not None:
        auto["cwd"] = str(home)
    return auto


def _env_key(path: Path, name: str) -> str:
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, value = line.strip().partition("=")
            if key.strip() == name:
                return value.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def _ensure_hermes_agent(root: Path, args) -> None:
    home = _hermes_home()
    key = _env_key(home / ".env", "API_SERVER_KEY") if home else ""
    if len(key) < HERMES_KEY_MIN or key.lower().startswith(("your_", "paste", "changeme")):
        row("-- ", "Hermes Agent", "not configured: no API_SERVER_KEY in its .env (install Hermes Agent, or set "
                                    "HERMES_HOME; then run this script again)")
        return
    config_dir = root / "config"
    path = config_dir / "mcp_servers.json"
    example_path = config_dir / "mcp_servers.example.json"
    if not example_path.is_file():
        row("-- ", "Hermes Agent", f"not configured: {example_path} is missing")
        return
    example = json.loads(example_path.read_text(encoding="utf-8"))["mcpServers"]["hermes"]
    servers = {}
    if path.is_file():
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            raise SetupError(f"config/mcp_servers.json cannot be read ({error}): fix it, or delete it and run this "
                             "script again") from error
        if not isinstance(doc, dict) or not isinstance(doc.get("mcpServers"), dict):
            raise SetupError('config/mcp_servers.json must hold one object with "mcpServers"')
        servers = doc["mcpServers"]
    current = servers.get("hermes") if isinstance(servers.get("hermes"), dict) else {}
    entry = {**example, **current, "enabled": True, "kind": "agent"}
    entry["env"] = {**(entry.get("env") or {}), "HERMES_API_KEY": key}
    old_auto = current.get("autostart") if isinstance(current.get("autostart"), dict) else None
    generic = old_auto is not None and str(old_auto.get("command") or "") == "hermes" and not old_auto.get("cwd")
    if old_auto is None or generic or ("%LOCALAPPDATA%" in str(old_auto.get("command") or "") and os.name != "nt"):
        entry["autostart"] = _hermes_autostart(home)      # the path installed here, not a Windows-only one
    where = f"{home}/.env"
    if current == entry:
        row("OK ", "Hermes Agent", f"already configured in config/mcp_servers.json (key from {where})")
        return
    if args.check:
        row("-- ", "Hermes Agent", f"would be configured in config/mcp_servers.json (key from {where})")
        return
    servers["hermes"] = entry
    config_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mcpServers": servers}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    row("OK ", "Hermes Agent", f"configured in config/mcp_servers.json (key from {where}, switched on)")


# ---- her channels: the messengers' config, shipped off -------------------------------------------------------
def ensure_messengers_config(args) -> None:
    """config/messengers.json: created from its example, off, so Text her (Telegram) is there after an install."""
    return _ensure_messengers_config(ROOT, args)


def _ensure_messengers_config(root: Path, args) -> None:
    """The Telegram channel's document, from config/messengers.example.json; an existing one is never changed.
    Nothing secret is in it (the Telethon login lives in settings.json, written by python -m messengers.login)."""
    path = root / "config" / "messengers.json"
    example = root / "config" / "messengers.example.json"
    if path.is_file():
        row("OK ", "Text her (Telegram)", "existing, not changed (config/messengers.json)")
        return
    if not example.is_file():
        row("-- ", "Text her (Telegram)", f"not created: {rel_to(root, example)} is missing")
        return
    if args.check:
        raise SetupError("config/messengers.json is not created yet: run this script without --check")
    doc = json.loads(example.read_text(encoding="utf-8-sig"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)                    # no secret in it, but settings.json's neighbours are all 0600
    except OSError:
        pass
    row("OK ", "Text her (Telegram)", "created from config/messengers.example.json (off until you run "
                                       "python -m messengers.login and switch it on)")


# ---- main -------------------------------------------------------------------------------------------------------
def _parse_args(argv):
    ap = argparse.ArgumentParser(description="Set up Hearthside's brain, ears and memory (her voice and Live2D model: "
                                             "scripts/install.py)")
    ap.add_argument("--cpu", action="store_true", help="no NVIDIA GPU: CPU builds of torch; speech and memory run on the CPU")
    ap.add_argument("--python", default=None, help="the Python 3.11 to make the environments from (default: this one, "
                                                     "py -3.11, python3.11; then 3.12)")
    ap.add_argument("--check", action="store_true", help="report what is installed and what is missing; change nothing")
    ap.add_argument("--reinstall", action="store_true", help="run every pip step again")
    ap.add_argument("--no-token-prompt", action="store_true",
                    help="do not ask for a Hugging Face token (one in HF_TOKEN or a saved login is still used)")
    return ap.parse_args(argv)


def _quiet_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:  # never die on a cp1252 console or a redirected log
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            logging.getLogger(__name__).debug("could not reconfigure a console stream", exc_info=True)


def _introduce(args):
    """(notes, cd): the header, and the folder notes this run will repeat in the summary."""
    ROWS.clear()
    log(f"Hearthside setup -> {ROOT}{'  (--check: nothing is changed)' if args.check else ''}  "
        f"({platform.system()} {platform.machine()}, Python {platform.python_version()})")
    notes, cd = folder_notes(ROOT, caller_dir(), caller_shell())
    for note in notes:
        log(f"NOTE: {note}")
    return notes, cd


def _warn(args) -> None:
    if args.check:
        return
    free = disk_free_gb(ROOT)
    if free is not None and free < 40:
        log(f"WARNING: only {free:.0f} GB free; Hearthside with her voice takes about 29 GB (`pip cache purge` "
            "afterwards gives back about 6 GB)")


def _toolchain(args, steps):
    """(base_py, device): the Python 3.11 to build from, and what she runs on."""
    base_py = []
    if not args.check:
        try:
            base_py, version = find_base_python(args.python)
            row("OK ", "Python", f"{'.'.join(map(str, version))} ({' '.join(base_py)})")
        except SetupError as error:
            row("!! ", "Python", str(error) if args.python else PYTHON_NEEDED)
            steps.failed.append("Python")
    gpu = None if args.cpu else gpu_info()
    device = "cuda" if gpu else "cpu"
    if gpu:
        row("OK ", "GPU", f"{gpu[0]}, {gpu[1] / 1024:.0f} GB: CUDA 12.8 builds")
    else:
        row("-- ", "GPU", "CPU builds (--cpu): speech recognition and memory run on the CPU, slower" if args.cpu else
            "no NVIDIA GPU found (nvidia-smi): CPU builds, so speech recognition and memory run on the CPU, slower. "
            "With an NVIDIA card, install its driver and run this script again")
    return base_py, device


def _install(args) -> int:
    """Every step, in order; Ctrl-C keeps what finished."""
    rc = 0
    steps = Steps()
    try:
        mark, note = ask_hf_token(args)
        row(mark, "Hugging Face token", note)
        base_py, device = _toolchain(args, steps)
        needs = () if args.check else ("Python",)
        emb_model = chosen_embedder_model()            # an existing settings.json may name another model
        app = steps.run(ROW_NAMES["app"], ensure_env, "app", base_py, device, args, needs=needs)
        steps.run("speech model", ensure_speech_model, app, device, args, needs=(ROW_NAMES["app"],))
        steps.run("memory model", ensure_hf_model, "memory model", app, ENVS / "app", emb_model,
                  ["-m", "memory.embed_server", "--download", "--model", emb_model],
                  "~2.3 GB" if emb_model == EMBED_MODEL_DEFAULT else "size depends on the model", args,
                  needs=(ROW_NAMES["app"],))
        steps.run("data folders", ensure_asset_dirs, args)
        steps.run("persona", ensure_persona, args)
        # last: settings.json names the environments made above (a run stopped before them leaves none behind, and
        # a re-run after a failed step finds its own environments instead of a !! row for them)
        steps.run("settings.json", ensure_settings, device, args)
        steps.run("Text her (Telegram)", ensure_messengers_config, args)
        steps.run("Hermes Agent", ensure_hermes_agent, args)
    except KeyboardInterrupt:
        row("!! ", "interrupted", "Ctrl-C (run this script again to resume; finished steps are kept)")
        rc = 130
    return rc


def _report(args, notes, cd, rc, t0) -> int:
    width = max((len(n) for _, n, _ in ROWS), default=10)
    print("\n" + "=" * 78)
    print(f"Hearthside setup summary ({time.time() - t0:.0f} s)")
    for mark, name, detail in ROWS:
        print(f"  {mark}{name.ljust(width)}  {detail}")
    bad = rc != 0 or any(m.strip() == "!!" for m, _, _ in ROWS)
    print("=" * 78)
    for note in notes:
        print(note)
    if bad:
        print("Fix the !! lines above and run this script again (finished steps are skipped)." if not args.check else
              "Not ready: run this script without --check to install what is missing.")
        if cd:
            print(f"  (from her folder: {cd})")
    elif args.check:
        print("Her brain, ears and memory are installed.")
    elif os.environ.get("HEARTHSIDE_SETUP_CHAIN"):
        pass                    # scripts/install.py runs her voice next and prints the final line
    else:
        start = "./hearthside.sh"
        print("Done. Her voice and her Live2D model: run  python -m scripts.install  without --check to install them")
        print(f"too, or skip her voice for now and start her:  {start}")
    return rc or (1 if bad else 0)


def core_setup(argv: Optional[list[str]] = None) -> int:
    args = _parse_args(argv)
    _quiet_console()
    t0 = time.time()
    notes, cd = _introduce(args)
    _warn(args)
    rc = _install(args)
    return _report(args, notes, cd, rc, t0)

# ── The command line: every step of the first half of the setup.
# Her app environment runs on any Python 3.11+ (3.11 and 3.12 are the tested ones; 3.13 and 3.14 run the whole
# offline suite). Her voice server is the one part that cannot: Fish Speech pins numpy 1.26.4, whose wheels stop at 3.12.
PYTHON_MIN = (3, 11)
PYTHON_TESTED = ((3, 11), (3, 12))
SUPPORTED = PYTHON_TESTED                 # the versions that were tested end to end
# setuptools' own commands: pyproject.toml holds the dependencies, but this folder is not a distribution
BUILD_COMMANDS = {"egg_info", "dist_info", "bdist_wheel", "editable_wheel", "prepare_metadata_for_build_wheel",
                  "prepare_metadata_for_build_editable", "build", "sdist"}
PYTHON_NEEDED = """[setup] Hearthside needs Python 3.11 or newer (3.11 and 3.12 are the tested ones).
          Her voice server needs 3.11 or 3.12: it pins numpy 1.26.4, which has no wheels for 3.13 or newer.
          Install Python with your package manager, or with uv:  uv python install 3.12
          Then open a NEW terminal in this folder and run  python -m scripts.install  again."""


def supported(version) -> bool:
    """Whether the app environment can run on this (major, minor): 3.11 and newer."""
    return version is not None and tuple(version)[:2] >= PYTHON_MIN


def is_tested(version) -> bool:
    return version is not None and tuple(version)[:2] in PYTHON_TESTED


def version_of(command: list[str]):
    """(major, minor) a Python command runs, or None when it is not one (a Microsoft Store placeholder prints
    nothing, a missing program raises)."""
    try:
        out = subprocess.run([*command, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
                             capture_output=True, text=True, timeout=60).stdout.split()
        return int(out[0]), int(out[1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def base_candidates():
    """The commands that may run a supported Python, in the order the setup tries them: the tested versions first,
    then whatever else on the PATH (python3.x / python3 / python)."""
    seen = set()
    wanted = (*PYTHON_TESTED, (3, 14), (3, 13), (3, 12), (3, 11))
    for major, minor in wanted:
        for name in (f"python{major}.{minor}", "python3", "python"):
            path = shutil.which(name)
            if path and path not in seen:
                seen.add(path)
                yield [path]


def find_base(explicit: str | None = None) -> list[str] | None:
    """The command of a supported Python (3.11+). `--python` names one; below 3.11 it is refused, and an untested
    newer version is used with a warning rather than refused."""
    if explicit:
        command = shlex.split(explicit)
        version = version_of(command)
        if not supported(version):
            return None
        if not is_tested(version):
            print(f"[setup] {explicit} is Python {version[0]}.{version[1]}, newer than the tested 3.11/3.12: "
                  f"continuing (her voice server needs a 3.11 or 3.12 of its own)", flush=True)
        return command
    fallback = None
    for command in base_candidates():
        version = version_of(command)
        if not supported(version):
            continue
        if is_tested(version):
            return command
        fallback = fallback or (command, version)
    if fallback is not None:
        command, version = fallback
        print(f"[setup] using {' '.join(command)} (Python {version[0]}.{version[1]}), newer than the tested "
              f"3.11/3.12: continuing (her voice server needs a 3.11 or 3.12 of its own)", flush=True)
        return command
    return None


def remember_caller():
    """The folder (and the shell) this setup was started from, for the summary's exact `cd` line: the parts run after
    scripts/install.py changes into her folder."""
    os.environ.setdefault("HEARTHSIDE_CALLER_DIR", os.getcwd())
    if os.environ.get("HEARTHSIDE_CALLER_SHELL"):
        return
    try:
        from hearthside import platform_compat as compat
        parent = next((p for p in compat.list_processes() if p.get("pid") == os.getppid()), None)
        if parent and parent.get("name"):
            os.environ["HEARTHSIDE_CALLER_SHELL"] = str(parent["name"])
    except Exception:  # (the shell is only a hint)
        pass


def report_platform_notes():
    """What the system has to have besides Python (reported, never installed here)."""
    missing = []
    if not shutil.which("ffmpeg"):
        missing.append("ffmpeg (her voice's Opus output; WAV works without it)")
    libsndfile = shutil.which("ldconfig") and "libsndfile" in subprocess.run(
        ["ldconfig", "-p"], capture_output=True, text=True, errors="replace").stdout
    if not libsndfile:
        missing.append("libsndfile (soundfile, her microphone and audio)")
    try:
        importlib.import_module("tkinter")
    except Exception:  # (no Tk at all, or an X server is missing)
        missing.append("tk (only the removed settings page used it)")
    if missing:
        print("[setup] optional system packages that are not installed:", flush=True)
        for item in missing:
            print(f"          - {item}", flush=True)
        print("          sudo pacman -S ffmpeg libsndfile tk", flush=True)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Set up Hearthside: her environments and models, then her voice server")
    ap.add_argument("--cpu", action="store_true", help="no NVIDIA GPU: CPU builds of torch (speech and memory run "
                                                       "on the CPU, slower)")
    ap.add_argument("--python", default=None, help="the Python 3.11+ to run the setup with (default: the first one "
                                                   "found, 3.11 and 3.12 preferred: py -3.11, python3.11, python); "
                                                   "her voice server still needs 3.11 or 3.12")
    ap.add_argument("--check", action="store_true", help="report what is installed and what is missing; change nothing")
    ap.add_argument("--reinstall", action="store_true", help="run every pip step again")
    ap.add_argument("--no-token-prompt", action="store_true",
                    help="do not ask for a Hugging Face token (one in HF_TOKEN or a saved login is still used)")
    ap.add_argument("--keep-downloads", action="store_true", help="keep the downloaded archives in downloads/")
    ap.add_argument("--self-test", action="store_true", help="start the voice server once and synthesize a line")
    return ap.parse_args(argv)


def core_arguments(args) -> list[str]:
    out = []
    for flag in ("cpu", "python", "check", "reinstall", "no_token_prompt"):
        if getattr(args, flag, None):
            out.append("--" + flag.replace("_", "-"))
            if flag == "python":
                out.append(args.python)
    return out


def voice_arguments(args) -> list[str]:
    out = []
    for flag in ("cpu", "python", "reinstall", "keep_downloads", "self_test"):
        if getattr(args, flag, None):
            out.append("--" + flag.replace("_", "-"))
            if flag == "python":
                out.append(args.python)
    if args.check:
        out.append("--verify")
    return out


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:  # never die on a cp1252 console or a redirected log
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            logging.getLogger(__name__).debug("could not reconfigure a console stream", exc_info=True)
    if BUILD_COMMANDS & set(sys.argv[1:] if argv is None else argv):
        print("scripts/install.py is Hearthside's setup, not a packaging script: nothing is published, the dependencies are "
              "requirements.txt and requirements-tts.txt, and `python -m scripts.install` installs them.", file=sys.stderr)
        return 1
    args = parse_args(argv)
    remember_caller()
    version = tuple(sys.version_info[:2])
    if not supported(version):
        python = find_base(args.python)
        if python is None:
            print(PYTHON_NEEDED, file=sys.stderr)
            return 1
        print(f"[setup] using {' '.join(python)}", flush=True)
        forwarded = list(sys.argv[1:] if argv is None else argv)
        return subprocess.run([*python, "-X", "utf8", "-m", "scripts.install", *forwarded], cwd=str(ROOT)).returncode
    if not is_tested(version):
        print(f"[setup] Python {version[0]}.{version[1]} is newer than the tested 3.11/3.12: her app is installed "
              f"as usual, and her voice server will look for a 3.11 or 3.12 of its own.", flush=True)
    report_platform_notes()
    os.environ["HEARTHSIDE_SETUP_CHAIN"] = "1"       # the parts do not print their own "next" lines mid-chain
    print(f"Hearthside setup 1/2: her brain, her ears and her memory  ({platform.system()} {platform.machine()}, "
          f"Python {platform.python_version()})" + ("  (--check: nothing is changed)" if args.check else ""),
          flush=True)
    rc = core_setup(core_arguments(args))
    print("\nHearthside setup 2/2: her voice server", flush=True)
    if install_voice.voice_available(args.python):
        rc = install_voice.main(voice_arguments(args)) or rc
    else:
        # Her app is complete; only her voice cannot be built on this interpreter. Do not throw the whole setup
        # away for it: say so, and how to add it from a compatible Python.
        print("[setup] her voice server needs Python 3.11 or 3.12 (numpy 1.26.4 has no wheels for 3.13+): not "
              "installed with this interpreter. Her app is installed and she answers in text; for her voice, "
              "install Python 3.12 and run:  python3.12 -m scripts.install_voice", flush=True)
    if rc:
        print("Fix the !! lines above and run  python -m scripts.install  again (finished steps are skipped).")
    elif args.check:
        print("Everything is set up.")
    else:
        print("Done. Start her:  ./hearthside.sh")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
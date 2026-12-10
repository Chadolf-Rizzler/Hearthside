"""Install the Hearthside voice server (Fish Speech v1.5.0, ffmpeg) into envs/tts/ and vendor/tts-engine/; it never
installs a voice: the pack is whatever sits in data/voice/. Re-runs repair what is missing (see docs/INSTALL.md)."""

from __future__ import annotations

import argparse
import errno
import hashlib
import http.client
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional


# ── Paths, pins and sizes of her voice server and her files.
ROOT = Path(__file__).resolve().parent.parent     # the project folder

TTS_VENV = ROOT / "envs" / "tts"                  # her voice server's environment (this script makes it)

SOURCE_ENGINE = ROOT / "vendor" / "tts-engine"


UA = {"User-Agent": "Hearthside-voice-setup/1.0"}

# ---- pins -------------------------------------------------------------------------------------
FISH_SPEECH_GIT = "https://github.com/fishaudio/fish-speech.git"

FISH_SPEECH_TAG = "v1.5.0"

FISH_SPEECH_COMMIT = "7902e408c85b37193ce3f3c2361ca3c76be0d533"   # what tag v1.5.0 points at

# the files voice/voice_server/__main__.py imports; a checkout that lacks one is not the pinned one
FISH_SPEECH_FILES = ("tools/inference_engine/__init__.py", "tools/llama/generate.py", "tools/vqgan/inference.py",
                     "fish_speech/configs/firefly_gan_vq.yaml")

FISH_WEIGHTS_REPO, FISH_WEIGHTS_REV = "fishaudio/fish-speech-1.5", "275a984d33c33659e39eed41ff5bcd6e67517f4c"

FISH_CHECKPOINT = "fish-speech/checkpoints/fish-speech-1.5"   # under vendor/tts-engine, where voice/voice_server/ looks for it


def torch_build(machine: str = platform.machine()) -> tuple[str, str]:
    """(torch and torchaudio version, CUDA tag) to install here. Linux on ARM (no torchaudio 2.9.1+cu128 wheel,
    nvrtc refuses its GB10) takes the nearest pair with both wheels, on CUDA 13.0."""
    return ("2.10.0", "cu130") if machine == "aarch64" else ("2.9.1", "cu128")


TORCH_VERSION, TORCH_CUDA = torch_build()

TORCH_CUDA_NAME = f"CUDA {TORCH_CUDA[2:-1]}.{TORCH_CUDA[-1]}"

TORCH_INDEX = {"cuda": f"https://download.pytorch.org/whl/{TORCH_CUDA}", "cpu": "https://download.pytorch.org/whl/cpu"}

TORCH_LOCAL = {"cuda": f"+{TORCH_CUDA}", "cpu": "+cpu"}

# scipy 1.17.1 needs 3.11+; numpy<2 (Fish Speech's pin) has no wheels for 3.13
PY_MIN, PY_MAX, PY_TESTED = (3, 11), (3, 12), (3, 11)

GLIBC_MIN = (2, 28)               # torch 2.9.1 and soundfile 0.14.0: manylinux_2_28 wheels only

HF_SITE = "https://huggingface.co"                         # the pages people open (license, model card)

HF = (os.environ.get("HF_ENDPOINT") or HF_SITE).rstrip("/")  # where files come from; HF_ENDPOINT picks a mirror, as

                                                             # in huggingface_hub (every file is pinned by SHA-256)
TOKEN_HOSTS = ("huggingface.co",)   # a Hugging Face token goes to these hosts (and their subdomains) only: never to a

                                    # mirror that HF_ENDPOINT names (a mirror serves public files and needs none)
FISH_WEIGHTS = [  # path in fishaudio/fish-speech-1.5 == path under checkpoints/fish-speech-1.5, size, sha256
    ("model.pth", 1275908030, "918dc960372cc1b77bbafb14c48ef7a1634ecf75d4eb85b78607223b780d6001"),
    ("firefly-gan-vq-fsq-8x1024-21hz-generator.pth", 188518579,
     "01b81dbf753224a156c3fe139b88bf0b9a0f54b11bee864f95e66511c3ccd754"),
    ("config.json", 697, "a664db2371b8d3eb1e8caba60b3c4e13c6b82f1192df3f7fa8089141124e521b"),
    ("special_tokens.json", 30964, "4f6b025025ef68186422ce5646a4a7c1bf34f22a61c5bf78c5d501e425932dc4"),
    ("tokenizer.tiktoken", 1698810, "065011318f0534795a6479fb9640d05ae308eae6a4b590c7c48f71e472bc8dbc"),
]

# BtbN's static Linux builds are re-published daily under the release tag "latest"; its asset list (GitHub API) gives
# each file's size and SHA-256. The newest release branch is taken (ffmpeg-nX.Y-latest-linux64-gpl-X.Y.tar.xz).
FFMPEG_LINUX_RELEASE = "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/tags/latest"

FFMPEG_LINUX_ASSET = re.compile(r"ffmpeg-n(\d+)\.(\d+)-latest-linux64-gpl-\1\.\2\.tar\.xz")

ROWS: list[tuple[str, str, str]] = []   # (mark, name, detail) for the final summary

RETRY_HTTP = (408, 425, 429, 500, 502, 503, 504)   # worth asking again; any other HTTP error fails at once

PY_RANGE = f"{PY_MIN[0]}.{PY_MIN[1]} or {PY_MAX[0]}.{PY_MAX[1]}"

# ---- verification -------------------------------------------------------------------------------
IMPORT_PROBE = r"""
import json, importlib, logging, sys
mods = ["torch", "torchaudio", "transformers", "numpy", "scipy", "librosa", "soundfile", "resampy", "natsort",
        "tqdm", "loguru", "hydra", "omegaconf", "click", "tiktoken", "vector_quantize_pytorch", "einx", "einops",
        "zstandard", "pydantic", "rich", "yaml", "psutil", "lightning", "pytorch_lightning", "loralib",
        "safetensors", "opencc", "cn2an", "pypinyin", "socketio", "aiohttp"]
out, bad, dists = {}, {}, {}
for m in mods:
    try:
        mod = importlib.import_module(m)
        out[m] = getattr(mod, "__version__", "ok")
    except Exception as e:
        bad[m] = f"{type(e).__name__}: {e}"[:200]
if bad:                  # installed but not importable: the distributions (name==version) to put in place again
    try:
        import importlib.metadata as md
        for dist in md.distributions():
            files = {str(f).replace("\\", "/") for f in (dist.files or [])}
            for m in bad:
                if m + "/__init__.py" in files or any(f.startswith(m + ".") and "/" not in f[len(m):] for f in files):
                    dists.setdefault(m, []).append(dist.metadata["Name"] + "==" + dist.version)
    except Exception:
        logging.getLogger(__name__).debug("could not look up the broken modules' distributions", exc_info=True)
cuda = False
out["gpu"] = ""
if "torch" in out:
    import torch
    cuda = torch.cuda.is_available()      # called: the function itself is not JSON serializable
    out["gpu"] = torch.cuda.get_device_name(0) if cuda else ""
out["cuda"] = cuda
print(json.dumps({"ok": out, "bad": bad, "dists": dists}))
"""

SELF_TEST = r"""
import asyncio, os, socket, subprocess, sys, time, urllib.request, uuid
import socketio
engine, py, root = sys.argv[1], sys.argv[2], sys.argv[3]
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
os.makedirs(os.path.join(engine, "cache"), exist_ok=True)
log = open(os.path.join(engine, "cache", "self-test.log"), "wb")
proc = subprocess.Popen([py, "-m", "voice.voice_server", "--port", str(port)], cwd=root, stdout=log, stderr=subprocess.STDOUT)
t0 = time.time()
try:
    while time.time() - t0 < 600:
        try:
            if urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=3).status == 200: break
        except Exception: pass
        if proc.poll() is not None: sys.exit(f"server exited ({proc.returncode}); see cache/self-test.log")
        time.sleep(1)
    else: sys.exit("server did not become ready in 10 min")
    ready = time.time() - t0
    async def go():
        sio = socketio.AsyncClient()
        done, out = asyncio.Event(), {}
        @sio.on("audio_ready")
        async def _a(d):
            out.setdefault("audio", b""); out["audio"] += d["audio"]; out["meta"] = d
            if d.get("is_final"): done.set()
        @sio.on("error")
        async def _e(d): out["error"] = d.get("error"); done.set()
        await sio.connect(f"http://127.0.0.1:{port}", transports=["websocket"])
        t = time.time()
        await sio.emit("tts_request_gateway", {"task_id": str(uuid.uuid4()), "turn_id": "self-test-0",
            "text": "Welcome back. You worked hard today too.",
            "audio_format": "wav", "language": "English"})
        await asyncio.wait_for(done.wait(), 120)
        await sio.disconnect()
        return out, time.time() - t
    out, dt = asyncio.run(go())
    if "error" in out: sys.exit("synthesis error: " + str(out["error"]))
    m = out["meta"]
    path = os.path.join(engine, "cache", "self-test.wav")
    open(path, "wb").write(out["audio"])
    print(f"ready after {ready:.0f} s; {m['audio_duration']:.2f} s of audio in {dt:.2f} s -> {path}")
finally:
    proc.terminate()
"""


# ── The setup's own errors: a step that cannot be done, and why.
class SetupError(RuntimeError):
    pass


class IntegrityError(SetupError):
    """A complete download does not match its pinned hash: downloading it again will not help."""


class HTTPStatusError(SetupError):
    """A download the server refused with an HTTP status that asking again will not change (401, 403, 404, ...).
    error_code is Hugging Face's X-Error-Code header (RepoNotFound, GatedRepo, EntryNotFound, ...) when present."""

    def __init__(self, url: str, code: int, reason: str, error_code: str = "") -> None:
        super().__init__(f"{url}: HTTP {code} {reason}")
        self.url, self.code, self.error_code = url, code, error_code


# ── One line per step, and the processes the setup runs.
def log(msg: str) -> None:
    print(f"[setup] {msg}", flush=True)


def row(mark: str, name: str, detail: str) -> None:
    ROWS.append((mark, name, detail))


REQUIREMENTS = {"app": "requirements.txt", "tts": "requirements-tts.txt"}


def extras(group: str) -> list[str]:
    """The pinned packages of one requirements file: "app" (envs/app) or "tts" (this voice server)."""
    path = ROOT / REQUIREMENTS.get(group, f"requirements-{group}.txt")
    try:
        specs = [line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8").splitlines()]
        specs = [spec for spec in specs if spec]
    except OSError as e:
        raise SetupError(f"{path} could not be read ({type(e).__name__}: {e}); restore it (git checkout -- "
                         f"{path.name}) and run this script again") from e
    if not specs:
        raise SetupError(f"{path} is empty")
    return specs


# ---- small helpers ------------------------------------------------------------------------------
def run(cmd: list[str], *, cwd: Optional[Path] = None, env: Optional[dict] = None, check: bool = True,
        capture: bool = False) -> subprocess.CompletedProcess:
    shown = " ".join(c if " " not in c else f'"{c}"' for c in cmd)
    if not capture:
        log(f"$ {shown}")
    p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env, text=True, encoding="utf-8", errors="replace",
                       capture_output=capture)
    if check and p.returncode != 0:
        tail = (p.stdout or "")[-1500:] + (p.stderr or "")[-1500:] if capture else ""
        raise SetupError(f"command failed ({p.returncode}): {shown}\n{tail}".rstrip())
    return p

# ── Downloads that resume, and what a download verifies.
class SameHostAuthRedirect(urllib.request.HTTPRedirectHandler):
    """urllib's redirects, except that an Authorization header goes along to the same host only. Hugging Face answers
    a file of a private repository with a redirect to its CDN (another host), which must never see the token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        auth = req.get_header("Authorization")
        if new is not None and auth and \
                urllib.parse.urlsplit(newurl).netloc == urllib.parse.urlsplit(req.full_url).netloc:
            new.add_unredirected_header("Authorization", auth)
        return new


OPENER = urllib.request.build_opener(SameHostAuthRedirect)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(8 << 20), b""):
            h.update(block)
    return h.hexdigest()


def token_goes_to(url: str) -> bool:
    """True when a Hugging Face token may be sent to url's host: huggingface.co itself (TOKEN_HOSTS), not a mirror."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in TOKEN_HOSTS)


def hf_token(explicit: Optional[str]) -> tuple[Optional[str], str]:
    """(token, where it came from): --hf-token, HF_TOKEN, else the file `hf auth login` saves; (None, "") when there is
    none. It goes to huggingface.co only (see token_goes_to), never to a CDN or mirror, and is never printed."""
    if explicit and explicit.strip():
        return explicit.strip(), "--hf-token"
    if os.environ.get("HF_TOKEN", "").strip():
        return os.environ["HF_TOKEN"].strip(), "HF_TOKEN"
    if os.environ.get("HF_HUB_DISABLE_IMPLICIT_TOKEN", "").strip().lower() in ("1", "true", "yes", "on"):
        return None, ""
    home = os.environ.get("HF_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "huggingface")
    try:
        saved = Path(os.environ.get("HF_TOKEN_PATH") or os.path.join(home, "token")).read_text(encoding="utf-8").strip()
    except OSError:
        return None, ""
    return (saved, "`hf auth login`") if saved else (None, "")


class Verified:
    """Remembers files already hashed (by size + mtime) so a re-run does not re-hash gigabytes."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def ok(self, f: Path, size: int, sha: str) -> bool:
        if not f.is_file() or f.stat().st_size != size:
            return False
        return self.sha256(f) == sha

    def sha256(self, f: Path) -> str:
        """The file's SHA-256, hashed again only when its size or modification time changed."""
        st = f.stat()
        rec = self.data.get(str(f))
        if rec and rec.get("mtime_ns") == st.st_mtime_ns and rec.get("size") == st.st_size and rec.get("sha256"):
            return str(rec["sha256"])
        got = sha256_file(f)
        self.record(f, st.st_size, got)
        return got

    def record(self, f: Path, size: int, sha: str) -> None:
        self.data[str(f)] = {"sha256": sha, "size": size, "mtime_ns": f.stat().st_mtime_ns}
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=1), encoding="utf-8")


def progress_line(name: str, done: int, total: int, rate: float) -> str:
    """One progress line of a download: 'model.pt: 412 / 937 MB (43%), 8.1 MB/s, 525 MB left, about 1 min' (without a
    known total: what arrived so far and the speed)."""
    speed = f"{rate / 1e6:.1f} MB/s" if rate >= 1e5 else f"{rate / 1e3:.0f} KB/s"
    if not total:
        return f"{name}: {done / 1e6:,.0f} MB so far, {speed}"
    left = max(0, total - done)
    left_text = f"{left / 1e9:.1f} GB" if left >= 1e9 else f"{left / 1e6:,.0f} MB"
    when = ""
    if rate > 0 and left:
        eta = left / rate
        when = f", about {eta / 3600:.1f} h" if eta >= 5400 else f", about {max(1, round(eta / 60))} min"
    return f"{name}: {done / 1e6:,.0f} / {total / 1e6:,.0f} MB ({done * 100 // total}%), {speed}, {left_text} left{when}"


def remote_size(r: Any, have: int) -> Optional[int]:
    """Full size of the file behind a response: the total of a 206's Content-Range, else Content-Length."""
    total = (r.headers.get("Content-Range") or "").rpartition("/")[2].strip()
    if r.status == 206 and total.isdigit():
        return int(total)
    length = (r.headers.get("Content-Length") or "").strip()
    return int(length) + (have if r.status == 206 else 0) if length.isdigit() else None


def fetch(url: str, dest: Path, size: Optional[int], sha: Optional[str], ver: Optional[Verified] = None,
          headers: Optional[dict] = None, retries: int = 4, label: Optional[str] = None, resume: bool = True,
          auth: Optional[str] = None) -> str:
    """Download url -> dest through a resumable .part file, then check size and SHA-256; returns 'present' or
    'downloaded'. Network errors and 408/425/429/5xx are retried, a size or hash mismatch raises IntegrityError at once."""
    if sha and size and ver is not None and ver.ok(dest, size, sha):
        return "present"
    if label or (size and size > 50e6):
        log(f"downloading {label or dest.name}" + (f" ({size / 1e6:,.0f} MB)" if size else ""))
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    fresh_start_left = True
    attempt = 0
    while True:
        attempt += 1
        try:
            if not resume:                       # every try starts from the first byte
                part.unlink(missing_ok=True)
            have = part_size(part, size)
            resumed = have > 0
            if not (size and have == size):      # a complete .part from an interrupted run needs no request
                have, resumed = fetch_into_part(url, part, dest, size, have, headers, auth)
            check_size(dest, part, size, url)
            if hash_mismatch(dest, part, sha, url, resumed, fresh_start_left):
                fresh_start_left = False
                attempt -= 1             # a fresh start is not a failed try
                continue
            os.replace(part, dest)
            if sha and size and ver is not None:
                ver.record(dest, size, sha)      # just hashed above
            return "downloaded"
        except IntegrityError:
            raise
        except urllib.error.HTTPError as e:
            if e.code == 416:                    # a stale .part the server cannot continue: start over
                part.unlink(missing_ok=True)
            elif e.code not in RETRY_HTTP:
                raise HTTPStatusError(url, e.code, str(e.reason), (e.headers or {}).get("X-Error-Code") or "") from e
            err: Exception = e
        except (urllib.error.URLError, http.client.HTTPException, OSError, SetupError) as e:
            if isinstance(e, OSError) and e.errno == errno.ENOSPC:
                raise SetupError(f"{dest.parent}: the disk is full") from e
            err = e
        if attempt >= retries:
            raise SetupError(f"download failed after {retries} tries: {url}: {err}") from err
        log(f"  {dest.name}: {err} (retrying in {3 * attempt} s)")
        time.sleep(3 * attempt)


def check_size(dest: Path, part: Path, size: Optional[int], url: str) -> None:
    """A .part that is shorter than the pinned file is retried; one that is longer is not the pinned file."""
    got_size = part.stat().st_size
    if size and got_size < size:         # the connection ended early: retried, resuming
        raise SetupError(f"{dest.name}: got {got_size:,} of {size:,} bytes")
    if size and got_size > size:
        part.unlink()
        raise IntegrityError(f"{dest.name}: got {got_size:,} bytes from {url}, the pinned file has {size:,}")


def part_size(part: Path, size: Optional[int]) -> int:
    """The bytes already in the .part file (0 when it is not there, or longer than the pinned file)."""
    have = part.stat().st_size if part.exists() else 0
    if size and have > size:
        part.unlink()
        have = 0
    return have


def fetch_into_part(url: str, part: Path, dest: Path, size: Optional[int], have: int,
                    headers: Optional[dict], auth: Optional[str]) -> tuple[int, bool]:
    """Continue the .part file from `have` bytes (0: from the start); (bytes it now holds, did it continue?)."""
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    if auth:
        req.add_unredirected_header("Authorization", "Bearer " + auth)
    if have:
        req.add_header("Range", f"bytes={have}-")
    with OPENER.open(req, timeout=60) as r:
        if have and r.status != 206:             # server ignored the range: start over
            have = 0
        resumed = have > 0
        announced = remote_size(r, have)
        if size and announced is not None and announced != size:
            part.unlink(missing_ok=True)
            raise IntegrityError(f"{dest.name}: {url} serves {announced:,} bytes, the pinned file has "
                                 f"{size:,}. The file at that address is not the pinned one.")
        if resumed:
            log(f"  {dest.name}: continuing at {have / 1e6:,.0f} MB (an earlier run stopped there)")
        with open(part, "ab" if have else "wb") as f:
            copy_body(r, f, dest.name, size or announced or 0, url, auth)
            return f.tell(), resumed


def copy_body(r, f, name: str, total: int, url: str, auth: Optional[str]) -> None:
    """Write the response body to f, a progress line every 10 s (and a hint when Hugging Face throttles)."""
    t_last = time.time()
    done = done_last = f.tell()
    hinted = False
    while True:
        block = r.read(1 << 20)
        if not block:
            return
        f.write(block)
        done += len(block)
        if time.time() - t_last > 10:
            rate = (done - done_last) / max(1e-6, time.time() - t_last)
            line = progress_line(name, done, total, rate)
            if not hinted and not auth and rate < 300e3 and token_goes_to(url):
                hinted = True     # Hugging Face throttles anonymous downloads
                line += ("; slow: Hugging Face throttles downloads without a token (free at "
                         "https://huggingface.co/settings/tokens; set HF_TOKEN and run this again, it continues here)")
            log("  " + line)
            t_last, done_last = time.time(), done


def hash_mismatch(dest: Path, part: Path, sha: Optional[str], url: str, resumed: bool, fresh_start_left: bool) -> bool:
    """True when a download that continued a stale .part must start over; raises IntegrityError otherwise."""
    if not sha:
        return False
    got = sha256_file(part)
    if got == sha:
        return False
    part.unlink()
    if resumed and fresh_start_left:
        log(f"  {dest.name}: SHA-256 mismatch after continuing an earlier partial download; downloading it once more "
            "from the start")
        return True
    raise IntegrityError(f"{dest.name}: SHA-256 mismatch (got {got[:16]}…, expected {sha[:16]}…) "
                         f"for {url}. The file at that address is not the pinned one.")


def disk_free_gb(path: Path) -> Optional[float]:
    p = path
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return shutil.disk_usage(p).free / 1e9
    except OSError:
        return None


# ── Her voice server's environment: Python, torch, requirements.
# ---- python + venv ------------------------------------------------------------------------------
def py_version(cmd: list[str]) -> Optional[tuple[int, int, int]]:
    try:
        p = subprocess.run(cmd + ["-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"],
                           capture_output=True, text=True, timeout=30)
        if p.returncode == 0:
            return tuple(int(x) for x in p.stdout.strip().split("."))  # type: ignore[return-value]
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    return None


def ok_version(v: Optional[tuple]) -> bool:
    return v is not None and PY_MIN <= v[:2] <= PY_MAX


def find_base_python(explicit: Optional[str]) -> tuple[list[str], tuple[int, int, int]]:
    """The interpreter the venv is made from: --python if given, else the first Python 3.11 found (this one, then
    `py -3.11` / python3.11), else the first 3.12. Only 3.11 and 3.12 are possible: numpy 1.26.4 stops there."""
    if explicit:
        v = py_version([explicit])
        if not ok_version(v):
            raise SetupError(f"--python {explicit} is {'Python ' + '.'.join(map(str, v)) if v else 'not a working Python'}; "
                             f"the voice engine needs Python {PY_RANGE}")
        return [explicit], v  # type: ignore[return-value]
    cands: list[list[str]] = [[sys.executable]]
    cands += [[n] for n in ("python3.11", "python3.12") if shutil.which(n)]
    if shutil.which("py"):                     # Windows' launcher: `python3.11` is not a command there
        cands += [["py", "-3.11"], ["py", "-3.12"]]
    usable: list[tuple[list[str], tuple[int, int, int]]] = []
    for c in cands:
        v = py_version(c)
        if ok_version(v):
            if v[:2] == PY_TESTED:  # type: ignore[index]
                return c, v  # type: ignore[return-value]
            usable.append((c, v))  # type: ignore[arg-type]
    if usable:
        c, v = usable[0]
        log(f"no Python 3.11 found; using {' '.join(c)} (Python {v[0]}.{v[1]}: it should work, but only 3.11 is tested)")
        return c, v
    raise SetupError(f"the voice engine needs Python {PY_RANGE} (3.11 recommended): scipy at the pinned version "
                     "needs 3.11+, and Fish Speech pins numpy<2, which has no wheels for 3.13+. Install "
                     "Python 3.11 (python.org; Debian/Ubuntu: python3.11 and python3.11-venv) and re-run, or pass "
                     "--python <path>.")


def venv_python() -> Path:
    """envs/tts's interpreter: bin/python, or Scripts\\python.exe on Windows."""
    try:
        from hearthside import platform_compat as compat
        return compat.venv_python(TTS_VENV)
    except Exception:                          # run as a plain script from scripts/: no package on the path
        return TTS_VENV / "bin" / "python"


def voice_available(explicit: Optional[str] = None) -> bool:
    """Whether her voice can be built here: the existing envs/tts on 3.11/3.12, or an interpreter of that range.

    scripts/install.py asks this before the voice half, so a Python 3.13+ run installs her whole app and says her
    voice is unavailable (with how to add it) instead of failing the setup.
    """
    vpy = venv_python()
    if vpy.exists() and ok_version(py_version([str(vpy)])):
        return True
    try:
        find_base_python(explicit)
    except SetupError:
        return False
    return True


def pip_works(vpy: Path) -> bool:
    try:
        return subprocess.run([str(vpy), "-m", "pip", "--version"], capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ensure_venv(explicit_python: Optional[str]) -> Path:
    venv = TTS_VENV
    vpy = venv_python()
    clear = False
    if vpy.exists():
        v = py_version([str(vpy)])
        if v is not None and not ok_version(v):
            raise SetupError(f"{venv} uses Python {'.'.join(map(str, v))}; the voice engine needs {PY_RANGE}. "
                             "Delete that folder and re-run")
        if v is not None and pip_works(vpy):
            row("OK ", "venv", f"{vpy} (Python {'.'.join(map(str, v))}, existing)")
            return vpy
        # a venv an earlier run did not finish (Debian/Ubuntu without pythonX.Y-venv leaves one without pip)
        log(f"{venv} is incomplete ({'its Python does not start' if v is None else 'it has no pip'}); creating it again")
        clear = True
    elif venv.is_dir() and any(venv.iterdir()):
        clear = True
    base, v = find_base_python(explicit_python)
    log(f"creating {venv} with Python {'.'.join(map(str, v))} ({' '.join(base)})")
    try:
        run(base + ["-m", "venv", *(["--clear"] if clear else []), str(venv)])
    except SetupError as e:
        hint = f" (Debian/Ubuntu: sudo apt install python{v[0]}.{v[1]}-venv)"
        raise SetupError(f"{e}{hint}") from e
    if not pip_works(vpy):
        raise SetupError(f"{venv} was created without pip" +
                         f" (Debian/Ubuntu: sudo apt install python{v[0]}.{v[1]}-venv)")
    run([str(vpy), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-U", "pip", "wheel"])
    row("OK ", "venv", f"{vpy} (Python {'.'.join(map(str, v))}, {'created again' if clear else 'created'})")
    return vpy


def pip(vpy: Path, *args: str) -> None:
    extra = [] if sys.stdout.isatty() else ["--progress-bar", "off"]
    run([str(vpy), "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--timeout", "60",
         "--retries", "5", *extra, *args])


def has_nvidia_gpu() -> bool:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return False
    try:
        p = subprocess.run([exe, "-L"], capture_output=True, text=True, timeout=30)
        return p.returncode == 0 and "GPU" in p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def pick_device(args: argparse.Namespace) -> str:
    if args.cpu or args.device == "cpu":
        return "cpu"
    if args.device == "cuda":
        return "cuda"
    return "cuda" if has_nvidia_gpu() else "cpu"


def version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text)[:2])


def check_platform(vpy: Path) -> None:
    """Fail early, with the reason, where the pinned packages have no wheels (pip would fail on a source build)."""
    lib, ver = platform.libc_ver()
    if lib == "glibc" and ver and version_tuple(ver) < GLIBC_MIN:
        raise SetupError(f"glibc {ver} is too old: torch 2.9.1 and soundfile 0.14.0 have Linux wheels for glibc "
                         f"{GLIBC_MIN[0]}.{GLIBC_MIN[1]}+ only (Arch, Ubuntu 20.04+, Debian 10+, "
                         "RHEL / Rocky 8+). Hearthside itself still runs without her voice server; she then answers in "
                         "text only.")


def ensure_torch(vpy: Path, device: str, reinstall: bool) -> Path:
    check_platform(vpy)
    local = TORCH_LOCAL[device]
    want = f"{TORCH_VERSION}{local}"
    probe = ("import importlib.metadata as md, json\n"
             "out = {}\n"
             "try:\n"
             "    out['installed'] = md.version('torch')\n"
             "except Exception:\n"
             "    pass\n"
             "try:\n"
             "    import torch, torchaudio\n"
             "    out.update(torch=torch.__version__, torchaudio=torchaudio.__version__, cuda=torch.version.cuda)\n"
             "except Exception as e:\n"
             "    out['error'] = (type(e).__name__ + ': ' + str(e))[:300]\n"
             "print(json.dumps(out))")
    p = subprocess.run([str(vpy), "-c", probe], capture_output=True, text=True)
    try:
        cur = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        cur = {}
    good = cur.get("torch", "").split("+")[0] == TORCH_VERSION and cur.get("torchaudio", "").split("+")[0] == TORCH_VERSION
    if device == "cuda":
        good = good and str(cur.get("cuda") or "").startswith("12.8")
    elif device == "cpu":
        good = good and not cur.get("cuda")
    # installed (pip calls it satisfied) but it does not import: damaged files
    damaged = bool(cur.get("installed") and cur.get("error"))
    if good and not reinstall:
        row("OK ", "torch", f"torch {cur['torch']} / torchaudio {cur['torchaudio']} (CUDA {cur.get('cuda') or '-'}, existing)")
    else:
        log(f"installing torch {want} + torchaudio {want} ({TORCH_CUDA_NAME if device == 'cuda' else device})")
        idx = ["--index-url", TORCH_INDEX[device]]
        pip(vpy, *idx, f"torch=={want}", f"torchaudio=={want}")            # what is missing, or another build
        again = reinstall or damaged
        if again:      # --reinstall, or a damaged pair: put the same files in place again
            pip(vpy, *idx, "--force-reinstall", "--no-deps", f"torch=={want}", f"torchaudio=={want}")
        row("OK ", "torch", f"torch {want} / torchaudio {want} ({'installed again' if again else 'installed'})")
    cons = vpy.parent.parent / "hearthside-constraints.txt"
    cons.write_text(f"torch=={want}\ntorchaudio=={want}\n", encoding="utf-8")
    return cons


def ensure_requirements(vpy: Path, cons: Path, reinstall: bool) -> None:
    specs = extras("tts")
    stamp = vpy.parent.parent / "hearthside-requirements.sha256"
    digest = hashlib.sha256("\n".join(specs).encode("utf-8") + cons.read_bytes()).hexdigest()
    if not reinstall and stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == digest:
        row("OK ", "packages", "requirements-tts.txt (unchanged since last install)")
        return
    log(f"installing requirements-tts.txt (the torch pair stays pinned by {cons.name})")
    pip(vpy, *specs, "-c", str(cons))
    stamp.write_text(digest, encoding="utf-8")
    row("OK ", "packages", "requirements-tts.txt (installed)")

# ── The Fish Speech checkout under the voice server, its weights and ffmpeg.
# ---- upstream checkout + models -----------------------------------------------------------------
def git(*args: str, cwd: Path, capture: bool = False, check: bool = True) -> subprocess.CompletedProcess:
    return run(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", "-c", "advice.detachedHead=false", *args],
               cwd=cwd, capture=capture, check=check)


def check_fish_checkout(fish: Path) -> None:
    """The checkout has the files voice/voice_server/__main__.py imports (a moved or partly deleted clone does not)."""
    missing = [rel for rel in FISH_SPEECH_FILES if not (fish / rel).is_file()]
    if missing:
        raise IntegrityError(f"{fish}: {missing[0]} is missing; it is not a Fish Speech {FISH_SPEECH_TAG} checkout")


def pinned_tag(fish: Path) -> None:
    """Record the tag this checkout was installed from (voice/voice_server/__main__.py and --verify read it)."""
    (fish / ".hearthside-tag").write_text(FISH_SPEECH_TAG, encoding="utf-8")


def ensure_tools_package(fish: Path) -> None:
    """Upstream ships tools/ as a namespace package, but Hearthside has its own top-level tools/ package, which
    would shadow it; this marker keeps the checkout's tools/ importable (never overwrite an existing one)."""
    shim = fish / "tools" / "__init__.py"
    if not shim.exists():
        shim.parent.mkdir(parents=True, exist_ok=True)
        shim.write_text("# Hearthside: make this checkout's tools/ win over the project's own tools package.\n",
                        encoding="utf-8")


def ensure_fish_speech(engine: Path) -> Path:
    """Clone fishaudio/fish-speech at pin v1.5.0 (git is required: it is how upstream documents the install)."""
    fish = engine / "fish-speech"
    if not shutil.which("git"):
        raise SetupError("git is not on PATH: it is needed to clone Fish Speech "
                         f"{FISH_SPEECH_TAG}; install git and run this script again")
    if (fish / ".git").exists():
        p = git("rev-parse", "HEAD", cwd=fish, capture=True, check=False)
        head = p.stdout.strip() if p.returncode == 0 else ""
        if head == FISH_SPEECH_COMMIT:
            try:
                check_fish_checkout(fish)
            except IntegrityError as e:
                raise IntegrityError(f"{e}; move {fish} away and re-run") from e
            pinned_tag(fish)
            ensure_tools_package(fish)
            row("OK ", "Fish Speech", f"{fish} @ {FISH_SPEECH_TAG} ({FISH_SPEECH_COMMIT[:10]}, existing)")
            return fish
        origin = git("remote", "get-url", "origin", cwd=fish, capture=True, check=False).stdout.strip()
        if origin != FISH_SPEECH_GIT:
            raise SetupError(f"{fish} is a git checkout of {origin or 'no origin'}, not {FISH_SPEECH_GIT}; move it "
                             "away and re-run")
        log(f"Fish Speech is at {head[:10] or 'nothing yet'}; fetching {FISH_SPEECH_TAG}")
        git("fetch", "--depth", "1", "origin", FISH_SPEECH_TAG, cwd=fish)
        git("checkout", "--force", FISH_SPEECH_COMMIT, cwd=fish)
        check_fish_checkout(fish)
        pinned_tag(fish)
        ensure_tools_package(fish)
        row("OK ", "Fish Speech", f"{fish} @ {FISH_SPEECH_TAG} ({FISH_SPEECH_COMMIT[:10]}, updated)")
        return fish
    if fish.exists() and any(fish.iterdir()):
        raise SetupError(f"{fish} exists but is not a Fish Speech checkout; move it away and re-run")
    fish.parent.mkdir(parents=True, exist_ok=True)
    run(["git", "clone", "--depth", "1", "--branch", FISH_SPEECH_TAG, FISH_SPEECH_GIT, str(fish)])
    head = git("rev-parse", "HEAD", cwd=fish, capture=True).stdout.strip()
    if head != FISH_SPEECH_COMMIT:
        raise IntegrityError(f"{fish}: tag {FISH_SPEECH_TAG} is at {head[:10] or 'an unknown commit'}, the pinned "
                             f"commit is {FISH_SPEECH_COMMIT[:10]}; update Hearthside (git pull) and run this script "
                             "again")
    check_fish_checkout(fish)
    pinned_tag(fish)
    ensure_tools_package(fish)
    row("OK ", "Fish Speech", f"{fish} @ {FISH_SPEECH_TAG} ({FISH_SPEECH_COMMIT[:10]}, downloaded, git, shallow)")
    return fish


def ensure_fish_weights(engine: Path, ver: Verified) -> None:
    """The 1.5 model and its Firefly decoder into fish-speech/checkpoints/fish-speech-1.5, each pinned by size and
    SHA-256."""
    dest = engine / FISH_CHECKPOINT
    states = []
    for rel, size, sha in FISH_WEIGHTS:
        url = f"{HF}/{FISH_WEIGHTS_REPO}/resolve/{FISH_WEIGHTS_REV}/{rel}"
        states.append(fetch(url, dest / rel, size, sha, ver, label=rel if size > 50e6 else None))
    total = sum(s for _, s, _ in FISH_WEIGHTS) / 1e9
    row("OK ", "Fish Speech weights", f"model + Firefly decoder + tokenizer ({total:.2f} GB, "
        f"{'downloaded' if 'downloaded' in states else 'verified'}) from {FISH_WEIGHTS_REPO}@{FISH_WEIGHTS_REV[:7]}")


# ---- ffmpeg -------------------------------------------------------------------------------------
def ffmpeg_info(exe: str) -> Optional[str]:
    try:
        p = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30,
                           errors="replace")
        v = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=30, errors="replace")
        if p.returncode == 0 and v.returncode == 0:
            first = v.stdout.splitlines()[0] if v.stdout else "ffmpeg"
            return first + ("" if "libopus" in p.stdout else "  (WARNING: no libopus encoder)")
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def linux_ffmpeg_asset(engine: Path) -> tuple[str, str, int, str]:
    """(file name, URL, size, SHA-256) of the newest release branch's static linux64 build in BtbN's "latest"
    release, from GitHub's asset list (one request instead of a separate checksum file)."""
    listing = engine / "downloads" / "ffmpeg-release.json"
    fetch(FFMPEG_LINUX_RELEASE, listing, None, None, headers={"Accept": "application/vnd.github+json"}, resume=False)
    try:
        assets = json.loads(listing.read_text(encoding="utf-8")).get("assets") or []
    except ValueError as e:
        raise SetupError(f"{FFMPEG_LINUX_RELEASE} did not return JSON: {e}") from e
    finally:
        listing.unlink(missing_ok=True)
    best: Optional[tuple[tuple[int, int], dict]] = None
    for a in assets:
        m = FFMPEG_LINUX_ASSET.fullmatch(str(a.get("name") or ""))
        if m and (best is None or (int(m[1]), int(m[2])) > best[0]):
            best = ((int(m[1]), int(m[2])), a)
    if best is None:
        raise SetupError(f"no ffmpeg-nX.Y-latest-linux64-gpl-X.Y.tar.xz in {FFMPEG_LINUX_RELEASE}")
    a = best[1]
    digest = str(a.get("digest") or "")
    if not digest.startswith("sha256:") or not str(a.get("size") or "").isdigit():
        raise SetupError(f"the release listing gives no SHA-256 for {a['name']}; install ffmpeg with your package "
                         "manager instead")
    return str(a["name"]), str(a["browser_download_url"]), int(a["size"]), digest.split(":", 1)[1].lower()


def download_ffmpeg(engine: Path, dest: Path, ver: Verified) -> Path:
    """Fetch and unpack the ffmpeg static build for Linux x86_64 into dest; returns the archive."""
    arc: Optional[Path] = None
    for listing in (1, 2):
        name, url, size, sha = linux_ffmpeg_asset(engine)
        arc = engine / "downloads" / name
        log(f"ffmpeg static build {name} (BtbN, rolling release; checked against the SHA-256 GitHub lists for it)")
        try:
            fetch(url, arc, size, sha, label=name)
            break
        except IntegrityError:
            # BtbN re-publishes the release daily: between the listing and the download the file was replaced
            if listing == 2:
                raise
            log("  the build was re-published while downloading; reading the release listing again")
    assert arc is not None
    with tarfile.open(arc, "r:xz") as t:
        for m in t.getmembers():
            leaf = m.name.rsplit("/", 1)[-1]
            if m.isfile() and leaf in ("ffmpeg", "ffprobe") and "/bin/" in m.name:
                f = t.extractfile(m)
                if f is None:
                    raise SetupError(f"cannot read {m.name} from {arc.name}")
                (dest / leaf).write_bytes(f.read())
                (dest / leaf).chmod(0o755)
    return arc


def ensure_ffmpeg(engine: Path, ver: Verified, keep: bool) -> None:
    dest = engine / "ffmpeg"
    exe = dest / "ffmpeg"
    if exe.is_file() and (info := ffmpeg_info(str(exe))):
        row("OK ", "ffmpeg", f"{exe} ({info.split(' Copyright')[0]})")
        return
    system = shutil.which("ffmpeg")
    if system and (info := ffmpeg_info(system)) and "WARNING" not in info:
        row("OK ", "ffmpeg", f"{system} (system; {info.split(' Copyright')[0]})")
        return
    if not (sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64")):
        row("-- ", "ffmpeg", "not found: install ffmpeg with your package manager (only needed for Opus; WAV output "
                            "works without it)")
        return
    dest.mkdir(parents=True, exist_ok=True)
    try:
        arc = download_ffmpeg(engine, dest, ver)
    except SetupError:
        raise
    except Exception as e:  # (a broken archive or disk error: report it like any other ffmpeg failure)
        raise SetupError(f"ffmpeg download / unpack failed: {type(e).__name__}: {e}") from e
    if not keep:
        arc.unlink(missing_ok=True)
    info = ffmpeg_info(str(exe))
    if not info:
        raise SetupError(f"{exe} does not run")
    row("OK ", "ffmpeg", f"{exe} ({info.split(' Copyright')[0]}, downloaded)")


def verify_imports(vpy: Path) -> dict:
    p = subprocess.run([str(vpy), "-I", "-c", IMPORT_PROBE], capture_output=True, text=True, errors="replace")
    try:
        res = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise SetupError(f"import check failed:\n{p.stderr[-1500:]}") from None
    bad = dict(res["bad"])
    if bad:
        detail = "; ".join(f"{k}: {v}" for k, v in bad.items())
        # installed but damaged (pip calls them satisfied); torch and torchaudio come from the PyTorch index (--reinstall)
        redo = sorted({d for k in bad for d in (res.get("dists") or {}).get(k, [])
                       if not d.lower().startswith(("torch==", "torchaudio=="))})
        if redo:
            detail += (f" — installed but damaged: {vpy} -m pip install --force-reinstall --no-deps {' '.join(redo)}, "
                       "then run this script again")
        else:
            detail += " — run this script again with --reinstall; if it repeats, see the pip output above"
        row("!! ", "imports", detail)
    else:
        ok = res["ok"]
        gpu = f"CUDA OK on {ok['gpu']}" if ok.get("cuda") else "no CUDA (CPU)"
        row("OK ", "imports", f"{len(ok) - 2} packages import; torch {ok.get('torch')}; {gpu}")
    return res


def self_test(engine: Path, vpy: Path) -> None:
    (engine / "cache").mkdir(exist_ok=True)
    p = subprocess.run([str(vpy), "-I", "-c", SELF_TEST, str(engine), str(vpy), str(ROOT)], capture_output=True, text=True,
                       errors="replace")
    msg = (p.stdout.strip() or p.stderr.strip()[-600:]).splitlines()[-1] if (p.stdout or p.stderr) else "no output"
    row("OK " if p.returncode == 0 else "!! ", "self-test", msg)


# ---- main ---------------------------------------------------------------------------------------
# ── Her voice server: its files, its launcher check, its install record.
def check_launcher(engine: Path) -> None:
    """Report whether settings.json points the launcher here (its environment, "tts" port 8002 when missing);
    settings.json is never edited."""
    settings = ROOT / "config" / "settings.json"
    if not settings.is_file():
        core_setup = "python -m scripts.install"
        row("-- ", "launcher", f"settings.json not found yet: the setup ({core_setup}) creates it from "
            "settings.example.json, whose \"tts\" section sets where and with which voice this server runs")
        return
    try:
        cfg = json.loads(settings.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        row("!! ", "launcher", f"settings.json cannot be read ({e})")
        return
    problems = []
    if not venv_python().is_file():
        problems.append(f"{venv_python()} is missing: the launcher runs this server with it")
    tts = cfg.get("tts") if isinstance(cfg.get("tts"), dict) else {}
    port = tts.get("port")
    if port is not None and not (isinstance(port, int) and not isinstance(port, bool) and 1024 <= port <= 65535):
        problems.append(f"'tts' port is {port!r}, not a port from 1024 to 65535")
    if problems:
        row("-- ", "launcher", "; ".join(problems) + ".")
    else:
        row("OK ", "launcher", f"the launcher starts this server on port {port or 8002}")


def write_install_json(engine: Path, vpy: Path, device: str, probe: dict, args: argparse.Namespace) -> None:
    """install.json: what this install holds (commits, torch build, Python) and when it was written."""
    info = {
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "complete": not any(m.strip() == "!!" for m, _, _ in ROWS),   # every step so far succeeded
        "fish_speech": {"repo": FISH_SPEECH_GIT, "tag": FISH_SPEECH_TAG, "commit": FISH_SPEECH_COMMIT},
        "torch": {"version": TORCH_VERSION, "variant": device, "cuda_available": bool(probe.get("ok", {}).get("cuda"))},
        "python": ".".join(map(str, py_version([str(vpy)]) or ())),
        "weights": {"repo": FISH_WEIGHTS_REPO, "revision": FISH_WEIGHTS_REV},
    }
    (engine / "install.json").write_text(json.dumps(info, indent=2), encoding="utf-8")


def verify_engine(engine: Path, ver: Verified) -> None:
    """--verify: the voice server's own files, without installing anything: its venv, the Fish Speech checkout at its
    tag, and its weights by size and SHA-256 (hashes are cached, so a second check is quick)."""
    problems = []
    vpy = venv_python()
    if not vpy.is_file():
        problems.append(f"{vpy} is missing")
    fish = engine / "fish-speech"
    try:
        check_fish_checkout(fish)
        marker = fish / ".hearthside-tag"
        if not (marker.is_file() and marker.read_text(encoding="utf-8").strip() == FISH_SPEECH_TAG):
            problems.append(f"Fish Speech is not the pinned {FISH_SPEECH_TAG}")
    except IntegrityError:
        problems.append(f"Fish Speech is missing or not the pinned {FISH_SPEECH_TAG}")
    weights = [(engine / FISH_CHECKPOINT / rel, size, sha) for rel, size, sha in FISH_WEIGHTS]
    bad = [f.name for f, size, sha in weights if not ver.ok(f, size, sha)]
    if bad:
        problems.append(f"{len(bad)} weight file(s) missing or changed ({', '.join(bad[:3])}{' ...' if len(bad) > 3 else ''})")
    if problems:
        raise SetupError(f"{engine}: " + "; ".join(problems) + ". Run this script without --verify to install or repair it")
    row("OK ", "voice server", f"{engine} (venv {TTS_VENV}, Fish Speech {FISH_SPEECH_COMMIT[:10]}, "
                              f"{len(weights)} weight files verified)")


class Steps:
    """Runs the install steps one by one. A step that raises (or reports a !! row itself) is marked failed and
    the run goes on; a later step that needs a failed one is skipped with a -- row instead of running."""

    def __init__(self) -> None:
        self.failed: list[str] = []

    def run(self, name: str, fn: Callable[..., Any], *args: Any, needs: tuple[str, ...] = ()) -> Any:
        blocked = [n for n in needs if n in self.failed]
        if blocked:
            row("-- ", name, f"skipped: needs {', '.join(blocked)}, which did not finish (see above)")
            self.failed.append(name)
            return None
        rows_before = len(ROWS)
        try:
            result = fn(*args)
        except SetupError as e:
            row("!! ", name, str(e))
        except Exception as e:  # (an unexpected failure is reported like any other)
            traceback.print_exc()
            row("!! ", name, f"unexpected {type(e).__name__}: {e} (traceback above)")
        else:
            if any(m.strip() == "!!" for m, _, _ in ROWS[rows_before:]):
                self.failed.append(name)
            return result
        self.failed.append(name)
        return None


def optional_ffmpeg(engine: Path, ver: Verified, keep: bool) -> None:
    try:
        ensure_ffmpeg(engine, ver, keep)
    except Exception as e:  # (optional component: report it, keep going)
        row("-- ", "ffmpeg", f"{e} (only needed for Opus output; WAV works without it)")


# ── Her ears' speech-recognition model, in the Hugging Face cache.
def download_whisper_model(model: str, verify: bool = False) -> int:
    """Download (with verify, only check) a faster-whisper model into the Hugging Face cache where its loader finds it;
    0 when it is in place, 1 when it could not be. Run it with envs/app's Python (only it has faster-whisper)."""
    print(f"faster-whisper {model} -> the Hugging Face cache", flush=True)
    try:
        from faster_whisper.utils import download_model    # imported here: the rest of the setup needs no package
        path = download_model(model, local_files_only=verify)
    except Exception as error:  # (offline, not cached, a bad name: all one clear message)
        if verify:
            print(f"  !!  {model} is not in the Hugging Face cache ({type(error).__name__}: {error})")
        else:
            print(f"  !!  {model} could not be downloaded ({type(error).__name__}: {error})")
        print("      run this again without --verify (finished files are kept), or run python -m scripts.install")
        return 1
    print(f"  ok  {model} in place ({path})")
    return 0


# ── The command line: every step of the voice half of the setup.
def build_parser() -> argparse.ArgumentParser:
    """The command line of the voice half of the setup."""
    ap = argparse.ArgumentParser(description="Install the Hearthside voice server (Fish Speech v1.5.0)")
    ap.add_argument("--engine-dir", type=Path, default=SOURCE_ENGINE, help="default: vendor/tts-engine")
    ap.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto",
                    help=f"torch build: auto = {TORCH_CUDA_NAME} when an NVIDIA GPU is visible (Linux), else CPU")
    ap.add_argument("--cpu", action="store_true", help="same as --device cpu")
    ap.add_argument("--python", default=None, help="Python 3.11 or 3.12 interpreter for the venv (default: the first "
                                                     "3.11 found: this one, py -3.11, python3.11; then 3.12). "
                                                     "3.13+ cannot run it: numpy 1.26.4 has no wheels there")
    ap.add_argument("--verify", action="store_true",
                    help="check the voice server's files (size + SHA-256); download and install nothing")
    ap.add_argument("--skip-ffmpeg", action="store_true")
    ap.add_argument("--reinstall", action="store_true", help="re-run the pip steps even if nothing changed")
    ap.add_argument("--keep-downloads", action="store_true", help="keep the archives in downloads/")
    ap.add_argument("--self-test", action="store_true", help="start the server once and synthesize a line")
    ap.add_argument("--speech-model", default=None, metavar="MODEL",
                    help="download (or with --verify, only check) a faster-whisper model in the Hugging Face cache, then "
                         "exit; run it with envs/app's Python, the only one that has faster-whisper")
    return ap



def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:  # file names and messages can be non-ASCII; never die on a cp1252 console or log file
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            logging.getLogger(__name__).debug("could not reconfigure a console stream", exc_info=True)
    if args.speech_model:
        return download_whisper_model(args.speech_model, args.verify)
    ROWS.clear()
    engine = args.engine_dir.expanduser().resolve()
    announce(args, engine)
    t0 = time.time()
    rc = 0
    steps = Steps()
    try:
        run_steps(args, engine, steps)
    except KeyboardInterrupt:
        row("!! ", "interrupted", "Ctrl-C (run this script again to resume; finished downloads are kept)")
        rc = 130
    return summary(args, t0, rc, engine)


def announce(args: argparse.Namespace, engine: Path) -> None:
    """Say what this run is about to do, and what this machine had better have."""
    mode = " (--verify: nothing is installed)" if args.verify else ""
    log(f"Hearthside voice setup -> {engine}{mode}  ({platform.system()} {platform.machine()}, Python {platform.python_version()})")
    free = disk_free_gb(engine)
    if not args.verify and free is not None and free < 8:
        log(f"WARNING: only {free:.0f} GB free; a full install needs about 6 GB")


def run_steps(args: argparse.Namespace, engine: Path, steps: Steps) -> None:
    """Every step of the install: the voice server's environment, or with --verify only its check."""
    ver = Verified(engine / ".hearthside-verified.json")
    if args.verify:
        steps.run("voice server", verify_engine, engine, ver)
        check_launcher(engine)
        return
    install_engine(args, engine, steps, ver)


def install_engine(args: argparse.Namespace, engine: Path, steps: Steps, ver: Verified) -> None:
    """The voice server itself: its venv, torch, its packages, Fish Speech, ffmpeg, and the install record."""
    device = pick_device(args)
    log(f"torch build: {TORCH_CUDA_NAME if device == 'cuda' else 'CPU'}")
    # the venv chain: each step needs the one before it
    vpy = steps.run("venv", ensure_venv, args.python)
    cons = steps.run("torch", ensure_torch, vpy, device, args.reinstall, needs=("venv",))
    steps.run("packages", ensure_requirements, vpy, cons, args.reinstall, needs=("engine files", "venv", "torch"))
    # downloads that only need the standard library: they run even when the venv chain failed
    steps.run("Fish Speech", ensure_fish_speech, engine)
    steps.run("Fish Speech weights", ensure_fish_weights, engine, ver, needs=("Fish Speech",))
    if args.skip_ffmpeg:
        row("-- ", "ffmpeg", "skipped (--skip-ffmpeg; WAV output works without it)")
    else:
        optional_ffmpeg(engine, ver, args.keep_downloads)
    probe = steps.run("imports", verify_imports, vpy, needs=("venv", "torch", "packages"))
    if vpy is not None:
        steps.run("install record", write_install_json, engine, vpy, device, probe or {}, args)
    check_launcher(engine)
    if args.self_test:
        if any(m.strip() == "!!" for m, _, _ in ROWS):
            row("-- ", "self-test", "skipped: fix the !! lines first")
        else:
            steps.run("self-test", self_test, engine, vpy)


def summary(args: argparse.Namespace, t0: float, rc: int, engine: Path) -> int:
    """The OK / -- / !! table of every step, then one line saying what to do next."""
    width = max((len(n) for _, n, _ in ROWS), default=10)
    print("\n" + "=" * 78)
    print(f"Hearthside voice setup summary ({time.time() - t0:.0f} s)")
    for mark, name, detail in ROWS:
        print(f"  {mark}{name.ljust(width)}  {detail}")
    bad = rc != 0 or any(m.strip() == "!!" for m, _, _ in ROWS)
    print("=" * 78)
    check = "./hearthside.sh check"
    if bad:
        print("Fix the !! lines above and run this script again (finished steps are skipped)." if not args.verify else
              "Fix the !! lines above: run this script without --verify (finished files are kept).")
    elif args.verify:
        print("Verified: the voice server is complete.")
    elif os.environ.get("HEARTHSIDE_SETUP_CHAIN"):
        pass                    # scripts/install.py prints the final line
    else:
        start = "./hearthside.sh"
        print(f"Done. Next:  {start}   (or double-click it: her voice server starts with the rest; the page opens at "
              "http://localhost:53000)")
        print(f"Check everything first, without starting anything:  {check}")
    if not bad and not args.verify:
        print(f"Run the voice server alone:  {venv_python()} -m voice.voice_server --port 8002")
    return rc or (1 if bad else 0)


if __name__ == "__main__":
    raise SystemExit(main())

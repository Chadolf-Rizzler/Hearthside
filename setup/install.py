"""Guided installer, started by ./setup/install.sh (which brings uv):

  ./setup/install.sh [--check] [--cpu] [--only core,voice,tts,push,embeddings,documents] [--yes]
                     [--whisper small|medium|large-v3-turbo] [--tts-engine fish-speech|gpt-sovits]

  --check       verify only: what is there, missing, partial or corrupt; writes nothing (exit 1 if incomplete)
  --cpu         no graphics card: CPU builds of torch, recognition and speech on the processor
  --only        a partial install: some components only (default: all)
  --whisper     the recognition model, without asking (default: the one recommended for the card)
  --tts-engine  the speech server, without asking (default: fish-speech)

Without them, it asks, recommending from the NVIDIA card's memory: 8 GB or more, all on the card (faster-whisper
large-v3-turbo); 4 GB, the speech server on the card and faster-whisper medium on the processor (int8); less or
none, all on the processor (small). With --yes or no terminal it takes the recommendations.

Components: core (the app's environment), voice (speech recognition: faster-whisper and its model),
tts (the speech server: fish-speech 1.5 or GPT-SoVITS v2, and its weights), push (phone notifications),
embeddings (fastembed, search by meaning without a server, and reranking; models downloaded on first use),
documents (pypdfium2 and RapidOCR: PDFs and scanned pages without poppler or tesseract).

Safe to run again: each step looks at what is there first and only does what is missing. Model files
are pinned (revision and sha256 below), downloaded to `<file>.part` (resumed after a cut with an HTTP
Range request), checked, then renamed: a file under its final name is always complete and verified.
"""

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import httpx

from core.atomic import atomic_write
from core.paths import DATA_DIR, PROJECT

HF = "https://huggingface.co/{repo}/resolve/{revision}/{name}"
# Pinned: a file is accepted only if its sha256 matches.
MODELS = {
    "whisper-small": {
        "repo": "Systran/faster-whisper-small", "revision": "536b0662742c02347bc0e980a01041f333bce120",
        "files": {
            "config.json": (2370, "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
            "model.bin": (483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"),
            "tokenizer.json": (2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
            "vocabulary.txt": (459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
        },
    },
    "whisper-medium": {
        "repo": "Systran/faster-whisper-medium", "revision": "08e178d48790749d25932bbc082711ddcfdfbc4f",
        "files": {
            "config.json": (2257, "3622a2ddc41ec0e0fd4e68c13c6830f03b90c38d89aaad184de02c8c642cf807"),
            "model.bin": (1527906378, "9b45e1009dcc4ab601eff815b61d80e60ce3fd8c74c1a14f4a282258286b51ae"),
            "tokenizer.json": (2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
            "vocabulary.txt": (459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
        },
    },
    "whisper-large-v3-turbo": {  # the name faster-whisper itself uses; the repository moved from mobiuslabsgmbh
        "repo": "dropbox-dash/faster-whisper-large-v3-turbo", "revision": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        "files": {
            "config.json": (2263, "b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e"),
            "preprocessor_config.json": (340, "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),  # 128 mel bins
            "model.bin": (1617884929, "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"),
            "tokenizer.json": (2710337, "297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd"),
            "vocabulary.json": (1068114, "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"),
        },
    },
    "fish": {
        "repo": "fishaudio/fish-speech-1.5", "revision": "275a984d33c33659e39eed41ff5bcd6e67517f4c",
        "files": {
            "config.json": (697, "a664db2371b8d3eb1e8caba60b3c4e13c6b82f1192df3f7fa8089141124e521b"),
            "special_tokens.json": (30964, "4f6b025025ef68186422ce5646a4a7c1bf34f22a61c5bf78c5d501e425932dc4"),
            "tokenizer.tiktoken": (1698810, "065011318f0534795a6479fb9640d05ae308eae6a4b590c7c48f71e472bc8dbc"),
            "model.pth": (1275908030, "918dc960372cc1b77bbafb14c48ef7a1634ecf75d4eb85b78607223b780d6001"),
            "firefly-gan-vq-fsq-8x1024-21hz-generator.pth":
                (188518579, "01b81dbf753224a156c3fe139b88bf0b9a0f54b11bee864f95e66511c3ccd754"),
        },
    },
}
SOVITS_HF = "lj1995/GPT-SoVITS", "8f8857563c040d542de108a2c18b0425abd6c9c5"
MODELS["sovits"] = {  # the v2 set only, under the names GPT-SoVITS's tts_infer.yaml expects
    "repo": SOVITS_HF[0], "revision": SOVITS_HF[1],
    "files": {
        "chinese-hubert-base/config.json": (1449, "c3e5060a1277e0f078cc6be9da4528a605dba6ece93018981fe2c820e5c7b103"),
        "chinese-hubert-base/preprocessor_config.json":
            (212, "dcd684124d06722947939d41ea6ae58dbf10968c60a11a29f23ddc602c64a29b"),
        "chinese-hubert-base/pytorch_model.bin":
            (188811417, "24164f129c66499d1346e2aa55f183250c223161ec2770c0da3d3b08cf432d3c"),
        "chinese-roberta-wwm-ext-large/config.json":
            (963, "3d57de2fd7e80d0e5c8ff194f0bbb6baa10df7e43fc262a0cc71298a78b0a3e5"),
        "chinese-roberta-wwm-ext-large/tokenizer.json":
            (268962, "173796956820ea27bd14f76bf28162607ff4254807e2948253eb5b46f5bb643b"),
        "chinese-roberta-wwm-ext-large/pytorch_model.bin":
            (651225145, "e53a693acc59ace251d143d068096ae0d7b79e4b1b503fa84c9dcf576448c1d8"),
        "gsv-v2final-pretrained/s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt":
            (155315150, "732f94e63b148066e24c7f9d2637f3374083e637635f07fbdb695dee20ddbe1f"),
        "gsv-v2final-pretrained/s2G2333k.pth":
            (106035259, "924fdccaa3c574bf139c25c9759aa1ed3b3f99e19a7c529ee996c2bc17663695"),
    },
}
WHISPERS = {  # what the person is asked to choose from
    "whisper-small": "the fastest, 0.5 GB: fine on the processor, makes more mistakes",
    "whisper-medium": "more accurate, 1.5 GB: slower, best on the processor with a 4-6 GB card",
    "whisper-large-v3-turbo": "the most accurate, 1.6 GB: wants a graphics card with 8 GB or more",
}
ENGINES = {
    "fish-speech": "fish-speech 1.5: en, zh, ja, ko, fr, de, ar, es (not ru or pt); 1.5 GB of weights",
    "gpt-sovits": "GPT-SoVITS v2: Chinese, English, Japanese, Korean and Cantonese only (no French); 1.1 GB; "
                  "needs ffmpeg, cmake and a C++ compiler",
}
# Each speech server: its sources, its torch (and the Python it has wheels for), its port and health route.
SERVERS = {
    "fish-speech": {"git": "https://github.com/fishaudio/fish-speech.git", "tag": "v1.5.1", "model": "fish",
                    "torch": ["torch==2.4.1", "torchaudio==2.4.1"], "cuda": "cu121", "python": "3.12",  # 1.5 wants <= 2.4.1
                    "port": 8080, "health": "/v1/health", "modules": "torch, fish_speech"},
    "gpt-sovits": {"git": "https://github.com/RVC-Boss/GPT-SoVITS.git", "tag": "20250606v2pro", "model": "sovits",
                   "torch": ["torch==2.5.1", "torchaudio==2.5.1"], "cuda": "cu124", "python": "3.11",  # its README's pair
                   "port": 9880, "health": "/docs", "modules": "torch, fastapi, transformers, g2p_en"},  # no health route
}
COMPONENTS = ("core", "voice", "tts", "push", "embeddings", "documents")
EXTRAS = (("voice", "faster_whisper"), ("push", "pywebpush"), ("embeddings", "fastembed"),
          ("documents", "rapidocr_onnxruntime"))  # component, module
CHUNK = 1 << 20
MAC = sys.platform == "darwin"
INSTALL, LAUNCH = (r"setup\install.bat", "hearthside.bat") if os.name == "nt" else ("./setup/install.sh", "./hearthside.sh")


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def default_fish_dir(name: str = "fish-speech") -> Path:
    """Where each system keeps an app's data; outside data/ so an existing Linux install is found again."""
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Hearthside" / name
    if MAC:
        return Path.home() / "Library" / "Application Support" / "Hearthside" / name
    return Path.home() / ".local" / "share" / name


def tts_unsupported() -> str:
    """Why the speech server cannot be installed here, or "" (torch 2.4.1 and 2.5.1 have wheels for these only)."""
    machine = platform.machine().lower()
    if MAC and machine != "arm64":
        return "its torch has no build for Intel Macs"
    if os.name == "nt" and machine not in ("amd64", "x86_64"):
        return "its torch has no build for this processor"
    return ""


# The packages giving each tool, per system (winget ids checked against winget-pkgs).
POPPLER = {"winget": "oschwartz10612.Poppler", "brew": "poppler", "apt": "poppler-utils", "dnf": "poppler-utils",
           "pacman": "poppler"}
PACKAGES = {
    "git": {"winget": "Git.Git", "brew": "git", "apt": "git", "dnf": "git", "pacman": "git"},
    "ffmpeg": {"winget": "Gyan.FFmpeg", "brew": "ffmpeg", "apt": "ffmpeg", "dnf": "ffmpeg", "pacman": "ffmpeg"},
    "cmake": {"winget": "Kitware.CMake", "brew": "cmake", "apt": "cmake", "dnf": "cmake", "pacman": "cmake"},
    "pdftotext": POPPLER,
    "pdftoppm": POPPLER,
    "tesseract": {"winget": "UB-Mannheim.TesseractOCR", "brew": "tesseract", "apt": "tesseract-ocr", "dnf": "tesseract",
                  "pacman": "tesseract tesseract-data-eng"},
}


def install_hint(tools: list[str]) -> str:
    """The command installing these tools on this system."""
    def names(key):
        return " ".join(dict.fromkeys(PACKAGES[t][key] for t in tools))
    if os.name == "nt":
        cmd = " then ".join(f"winget install -e --id {n}" for n in names("winget").split())
        if "tesseract" in tools:  # unverified whether its installer adds itself to PATH
            cmd += r" (if tesseract is still not found, add C:\Program Files\Tesseract-OCR to PATH)"
        return cmd + " (then open a new terminal)"
    if MAC:
        return f"brew install {names('brew')}"
    for manager, cmd in (("apt-get", "apt install"), ("dnf", "dnf install"), ("pacman", "pacman -S")):
        if shutil.which(manager):
            return f"sudo {cmd} {names(manager.removesuffix('-get'))}"
    return f"sudo apt install {names('apt')}"


class InstallError(Exception):
    pass


def choose(question: str, options: dict[str, str], default: str) -> str:
    """Asks in the terminal for one of `options` (key: description); Enter keeps `default`, the recommended one."""
    keys = list(options)
    print(f"  {question}:")
    for i, (key, what) in enumerate(options.items(), 1):
        print(f"    {i}. {key.removeprefix('whisper-')}: {what}{'  <- recommended' if key == default else ''}")
    while True:
        answer = input(f"  Choice [{keys.index(default) + 1}]: ").strip()
        if not answer:
            return default
        if answer.isdigit() and 1 <= int(answer) <= len(keys):
            return keys[int(answer) - 1]


# --- downloads -------------------------------------------------------------------------------

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(CHUNK):
            h.update(block)
    return h.hexdigest()


def file_state(path: Path, size: int, digest: str) -> str:
    """ok, missing, partial (a .part to resume) or corrupt. Reads only."""
    if path.is_file():
        return "ok" if path.stat().st_size == size and sha256(path) == digest else "corrupt"
    return "partial" if path.with_name(path.name + ".part").is_file() else "missing"


def download(http: httpx.Client, url: str, dest: Path, size: int, digest: str,
             progress: Callable[[int, int], None] = lambda done, total: None) -> None:
    """Resumes `dest.part` when the server honours Range; checks size and sha256 before the rename."""
    if dest.is_file() and dest.stat().st_size == size and sha256(dest) == digest:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.is_file() else 0
    if have > size:  # not this file's beginning
        part.unlink()
        have = 0
    if have < size:
        headers = {"range": f"bytes={have}-"} if have else {}
        try:
            with http.stream("GET", url, headers=headers, follow_redirects=True, timeout=httpx.Timeout(60.0, connect=20.0)) as r:
                if r.status_code == 416:  # nothing left to send: the .part is whole
                    pass
                else:
                    r.raise_for_status()
                    resumed = r.status_code == 206
                    with open(part, "ab" if resumed else "wb") as f:
                        done = have if resumed else 0
                        for block in r.iter_bytes():  # as they come: a cut loses nothing already received
                            f.write(block)
                            done += len(block)
                            progress(done, size)
                        f.flush()
                        os.fsync(f.fileno())
        except httpx.HTTPStatusError as e:
            raise InstallError(f"{dest.name}: the server answered {e.response.status_code}") from None
        except httpx.HTTPError as e:  # the .part stays: the next run resumes it
            raise InstallError(f"{dest.name}: download cut ({type(e).__name__}); run the installer again to resume") from None
    if part.stat().st_size != size or sha256(part) != digest:
        part.unlink()
        raise InstallError(f"{dest.name}: the downloaded file does not match its checksum; it was deleted, run again")
    os.replace(part, dest)


# --- the installer ---------------------------------------------------------------------------

def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=False, **kw)


def capture(cmd: list[str]) -> subprocess.CompletedProcess:
    """Runs cmd and keeps its output as text; UTF-8 whatever the system's code page."""
    return run(cmd, capture_output=True, encoding="utf-8", errors="replace")


def has_module(name: str, python: str = sys.executable) -> bool:
    return run([python, "-c", f"import {name}"], capture_output=True).returncode == 0


def gpu() -> tuple[str, int]:
    """The NVIDIA card's name and memory in MiB, or ("", 0) (torch's CUDA builds need one)."""
    if not shutil.which("nvidia-smi"):
        return "", 0
    r = capture(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    try:
        name, mib = r.stdout.strip().splitlines()[0].rsplit(",", 1)
        return name.strip(), int(mib)
    except (IndexError, ValueError):
        return "", 0


def plan(vram: int) -> tuple[str, str, bool]:
    """Graphics memory in MiB (0: none) -> (whisper model, its device, speech server on the processor).

    >>> plan(0), plan(2048), plan(4096), plan(8192)
    (('whisper-small', 'cpu', True), ('whisper-small', 'cpu', True), ('whisper-medium', 'cpu', False), ('whisper-large-v3-turbo', 'cuda', False))
    """
    if vram < 3500:  # fish-speech in half precision needs about 3 GB
        return "whisper-small", "cpu", True
    if vram < 7000:  # the card is the speech server's: recognition on the processor (int8)
        return "whisper-medium", "cpu", False
    return "whisper-large-v3-turbo", "cuda", False  # room for both, turbo ~2 GB (nvidia-smi says 7800-8192 for an 8 GB card)


class Installer:
    def __init__(self, project: Path, data_dir: Path, fish_dir: Path, components: list[str], check: bool, cpu: bool,
                 yes: bool, http: httpx.Client | None = None, out: Callable[[str], None] = print,
                 ask: Callable[[str], bool] | None = None, sovits_dir: Path | None = None,
                 whisper: str = "", engine: str = "", pick: Callable[[str, dict, str], str] | None = None):
        self.project, self.data_dir, self.fish_dir = project, data_dir, fish_dir
        self.sovits_dir = sovits_dir or fish_dir.with_name("gpt-sovits")
        self.components, self.check, self.cpu, self.out = components, check, cpu, out
        self.http = http or httpx.Client()
        interactive = not yes and sys.stdin.isatty()
        self.ask = ask or (lambda q: not interactive or input(f"{q} [Y/n] ").strip().lower() in ("", "y", "yes", "o", "oui"))
        self.pick = pick or (choose if interactive else lambda q, options, default: default)
        self.whisper, self.engine = whisper, engine  # "": asked in system()
        self.stt_device = "cpu"  # system() sets it from the graphics card
        self.missing: list[str] = []
        self.unavailable: list[str] = []  # not for this system: reported, never a failure

    def models_dir(self, key: str) -> Path:
        if key == "sovits":
            return self.sovits_dir / "GPT_SoVITS" / "pretrained_models"
        return self.data_dir / "models" / f"faster-{key}" if key.startswith("whisper") else \
            self.fish_dir / "checkpoints" / "fish-speech-1.5"

    def server_dir(self) -> Path:
        return self.sovits_dir if self.engine == "gpt-sovits" else self.fish_dir

    def choices(self, recommended: str) -> None:
        """The recognition model and the speech server: the flags', else the settings' under --check, else asked."""
        if self.check:
            from core.settings import SettingsStore
            saved = SettingsStore(self.data_dir / "settings.json").value
            mine = next((k for k in WHISPERS if str(self.models_dir(k)) == saved.stt_model), "")
            self.whisper, self.engine = self.whisper or mine or recommended, self.engine or saved.tts_engine
            return
        if not self.whisper and "voice" in self.components:
            self.whisper = self.pick("Speech recognition model", WHISPERS, recommended)
        if not self.engine and "tts" in self.components:
            self.engine = self.pick("Speech server", ENGINES, "fish-speech")
        self.whisper, self.engine = self.whisper or recommended, self.engine or "fish-speech"

    def note(self, ok: bool, what: str) -> bool:
        self.out(f"  {'ok' if ok else '--'} {what}")
        if not ok:
            self.missing.append(what)
        return ok

    def system(self) -> None:
        self.out("[1] This computer")
        self.out(f"  ok Python {sys.version.split()[0]}")
        if MAC:
            self.out("  ok Mac: torch from PyPI, on the Apple graphics (mps) when it is available")
            recommended = "whisper-small"  # faster-whisper has no Apple graphics support: the processor's model
        else:
            card, vram = gpu()
            self.out(f"  ok graphics card: {card} ({vram / 1024:.0f} GB)" if card else "  -- graphics card: none found (use --cpu)")
            recommended, self.stt_device, slow = plan(0 if self.cpu else vram)
            if slow and not self.cpu and "tts" in self.components:
                self.out(f"     {'no NVIDIA card' if not card else 'under 4 GB'}: the speech server will run on the processor "
                         "(as with --cpu)")
                self.cpu = True
        self.choices(recommended)
        if "voice" in self.components:
            self.out(f"  ok speech recognition: faster-{self.whisper} on the "
                     f"{'graphics card' if self.stt_device == 'cuda' else 'processor'}"
                     + ("" if self.whisper == recommended else f" (recommended here: faster-{recommended})"))
        if "tts" in self.components:
            self.out(f"  ok speech server: {self.engine}")
        lacking = []
        tools = [("git", "needed for the speech server"), ("pdftotext", "optional: PDF documents, or the documents component"),
                 ("pdftoppm", "optional: scanned PDF pages"), ("tesseract", "optional: scanned documents, or the documents component")]
        if self.engine == "gpt-sovits" and "tts" in self.components:
            tools[1:1] = [("ffmpeg", "needed by GPT-SoVITS"), ("cmake", "needed to build GPT-SoVITS's packages")]
        for tool, what in tools:
            found = shutil.which(tool)
            self.out(f"  {'ok' if found else '--'} {tool} ({what})")
            if not found:
                lacking.append(tool)
        if lacking:
            self.out(f"     to install them: {install_hint(lacking)}")
        need = sum(self._left(k) for k, c in ((self.whisper, "voice"), (SERVERS[self.engine]["model"], "tts"))
                   if c in self.components)
        free = shutil.disk_usage(self.data_dir if self.data_dir.exists() else self.project).free
        self.out(f"  {'ok' if free > need * 1.2 else '--'} disk: {free / 1e9:.1f} GB free, about {need / 1e9:.1f} GB to download")

    def _left(self, key: str) -> int:
        d = self.models_dir(key)
        return sum(size for name, (size, digest) in MODELS[key]["files"].items()
                   if not (d / name).is_file() or (d / name).stat().st_size != size)

    def core(self) -> None:
        self.out("[2] The app's environment")
        extras = [e for e, _ in EXTRAS if e in self.components]
        extras += [e for e, m in EXTRAS if e not in extras and has_module(m)]
        if self.check:
            for e, m in EXTRAS:
                if e in self.components:
                    self.note(has_module(m), f"{e} extra ({m})")
            return
        # --inexact: a partial install never removes what an earlier one added
        cmd = ["uv", "sync", "--inexact", *[a for e in extras for a in ("--extra", e)]]
        self.out(f"  {' '.join(cmd)}")
        if run(cmd, cwd=self.project).returncode != 0:
            raise InstallError("uv sync failed (see above)")

    def fetch(self, key: str) -> bool:
        m, d = MODELS[key], self.models_dir(key)
        complete = True
        for name, (size, digest) in m["files"].items():
            path = d / name
            if self.check:
                state = file_state(path, size, digest)
                complete &= self.note(state == "ok", f"{key} model {name}: {state}")
                continue
            if file_state(path, size, digest) == "ok":
                continue
            if size > 100_000_000 and not self.ask(f"  Download {name} ({size / 1e6:.0f} MB)?"):
                complete &= self.note(False, f"{key} model {name}: skipped")
                continue
            self.out(f"  downloading {name} ({size / 1e6:.0f} MB)")
            shown = [-1]

            def progress(done, total, shown=shown):
                pct = done * 100 // total
                if pct // 10 != shown[0] // 10:
                    shown[0] = pct
                    self.out(f"    {pct}%")

            url = HF.format(repo=m["repo"], revision=m["revision"], name=name)
            download(self.http, url, path, size, digest, progress)
        if not self.check and complete:
            self.out(f"  ok {key} model verified")
        return complete

    def voice(self) -> None:
        self.out(f"[3] Speech recognition (faster-{self.whisper})")
        if self.fetch(self.whisper) and not self.check:
            self.settings({"stt_model": str(self.models_dir(self.whisper)), "stt_device": self.stt_device}, only_if_default=True)

    def tts(self) -> None:
        server = SERVERS[self.engine]
        self.out(f"[4] Speech server ({self.engine} {server['tag']})")
        d = self.server_dir()
        python = venv_python(d / ".venv")
        flag = "--sovits-dir" if self.engine == "gpt-sovits" else "--fish-dir"
        if why := tts_unsupported():
            self.out(f"  -- not available on this system ({why})")
            self.unavailable.append(f"tts ({why})")
            return
        if self.check:
            tag = capture(["git", "-C", str(d), "describe", "--tags", "--exact-match"])
            self.note(tag.returncode == 0 and tag.stdout.strip() == server["tag"], f"{self.engine} {server['tag']} in {d}")
            self.note(python.is_file() and self.has_server_modules(python), "its environment (torch)")
            self.fetch(server["model"])
            return
        if not (d / ".git").is_dir():
            if d.exists() and any(d.iterdir()):
                raise InstallError(f"{d} exists and is not a {self.engine} copy: move it, or choose another {flag}")
            if run(["git", "clone", "--depth", "1", "--branch", server["tag"], server["git"], str(d)]).returncode != 0:
                raise InstallError("git clone failed")
        tag = capture(["git", "-C", str(d), "describe", "--tags", "--exact-match"]).stdout.strip()
        if tag != server["tag"]:
            raise InstallError(f"{d} is not at {server['tag']} ({tag or 'unknown version'}): left untouched")
        if not python.is_file() and run(["uv", "venv", "--python", server["python"], str(d / ".venv")], cwd=d).returncode != 0:
            raise InstallError("cannot create the speech server's environment")
        if not self.has_server_modules(python):
            if MAC and self.engine == "fish-speech" and \
                    not any(Path(p, "include", "portaudio.h").is_file() for p in ("/opt/homebrew", "/usr/local")):
                self.note(False, "speech server: pyaudio needs portaudio first: brew install portaudio")
                return
            if MAC:  # PyPI's torch is the one with Apple graphics support; there is no CUDA there.
                index, what = [], "Mac"
            elif self.cpu:
                index, what = ["--index-url", "https://download.pytorch.org/whl/cpu"], "processor"
            else:
                index, what = ["--index-url", f"https://download.pytorch.org/whl/{server['cuda']}"], "graphics card"
            if not self.ask(f"  Install torch for the {what} (about {3 if what == 'graphics card' else 1} GB)?"):
                self.note(False, "speech server environment: skipped")
                return
            pip = ["uv", "pip", "install", "--python", str(python)]
            if self.engine == "fish-speech":
                rest = [["-e", str(d)]]
            else:  # the torch line stays in the second install: uv would otherwise swap it for PyPI's build
                rest = [["-r", str(d / "extra-req.txt"), "--no-deps"], ["-r", str(d / "requirements.txt"), *server["torch"]]]
            for cmd in ([*pip, *server["torch"], *index], *([*pip, *args] for args in rest)):
                if run(cmd, cwd=d).returncode != 0:
                    raise InstallError(f"failed: {' '.join(cmd)}")
        if not self.fetch(server["model"]):
            return
        port = server["port"]
        if self.engine == "gpt-sovits":
            command = [str(python), "api_v2.py", "-a", "127.0.0.1", "-p", str(port), "-c", str(self.sovits_config())]
        else:
            ckpt = self.models_dir("fish")
            command = [str(python), "tools/api_server.py", "--listen", f"127.0.0.1:{port}",
                       "--llama-checkpoint-path", str(ckpt), "--decoder-checkpoint-path",
                       str(ckpt / "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"), "--decoder-config-name", "firefly_gan_vq",
                       *self.device(python)]
        self.service({"name": "tts", "command": command, "cwd": str(d), "health": f"http://127.0.0.1:{port}{server['health']}",
                      "start_timeout": 600, "restart": True, "optional": True})
        self.settings({"tts": {"url": f"http://127.0.0.1:{port}"}, "tts_engine": self.engine}, only_if_default=True)
        self.out(f"  ok {LAUNCH} starts it")

    def has_server_modules(self, python: Path) -> bool:
        return run([str(python), "-c", f"import {SERVERS[self.engine]['modules']}"], capture_output=True,
                   cwd=self.server_dir()).returncode == 0

    def sovits_config(self) -> Path:
        """GPT-SoVITS reads its device and weights from a yaml it rewrites: ours, not the one git tracks."""
        python = venv_python(self.sovits_dir / ".venv")
        if MAC:
            mps = capture([str(python), "-c", "import torch; print(torch.backends.mps.is_available())"]).stdout.strip() == "True"
            device, half = "mps" if mps else "cpu", False
        else:
            device, half = ("cpu", False) if self.cpu else ("cuda", True)
        base = "GPT_SoVITS/pretrained_models"
        lines = {"bert_base_path": f"{base}/chinese-roberta-wwm-ext-large", "cnhuhbert_base_path": f"{base}/chinese-hubert-base",
                 "device": device, "is_half": str(half).lower(),
                 "t2s_weights_path": f"{base}/gsv-v2final-pretrained/s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt",
                 "version": "v2", "vits_weights_path": f"{base}/gsv-v2final-pretrained/s2G2333k.pth"}
        path = self.sovits_dir / "GPT_SoVITS" / "configs" / "hearthside.yaml"
        atomic_write(path, "custom:\n" + "".join(f"  {k}: {v}\n" for k, v in lines.items()))
        return path

    def device(self, python: Path) -> list[str]:
        if MAC:  # no --half: mps and the processor run fish-speech in bfloat16
            mps = capture([str(python), "-c", "import torch; print(torch.backends.mps.is_available())"]).stdout.strip() == "True"
            return ["--device", "mps" if mps else "cpu"]
        return ["--device", "cpu"] if self.cpu else ["--half"]

    def push(self) -> None:
        self.out("[5] Phone notifications")
        if self.check:
            self.note(has_module("pywebpush"), "pywebpush")

    def embeddings(self) -> None:
        self.out("[6] Local embeddings (the model is downloaded on first use)")
        if self.check:
            self.note(has_module("fastembed"), "fastembed")

    def documents(self) -> None:
        self.out("[7] Documents without poppler or tesseract (pypdfium2, RapidOCR)")
        if self.check:
            self.note(has_module("pypdfium2") and has_module("rapidocr_onnxruntime"), "pypdfium2, rapidocr_onnxruntime")

    # --- what the app reads ---
    def settings(self, patch: dict, only_if_default: bool) -> None:
        from core.settings import Settings, SettingsStore
        store = SettingsStore(self.data_dir / "settings.json")
        default = Settings()
        if only_if_default:  # never overrides a choice the person made
            # a model folder this installer chose earlier is not a choice: a bigger card upgrades it
            ours = {str(self.models_dir(k)) for k in MODELS if k.startswith("whisper")}
            # the same for a speech server this installer set up: choosing the other one replaces it
            servers = {"", *(f"http://127.0.0.1:{s['port']}" for s in SERVERS.values())}
            patch = {k: v for k, v in patch.items()
                     if (store.value.tts.url in servers if k in ("tts", "tts_engine") else
                         getattr(store.value, k) in (getattr(default, k), *ours))}
        if patch:
            store.update(patch)

    def service(self, entry: dict) -> None:
        from setup.launch import Config, Service
        path = self.data_dir / "launcher.json"
        config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"services": []}
        config["services"] = [s for s in config.get("services", []) if s.get("name") != entry["name"]] + [entry]
        Config.model_validate(config)
        Service.model_validate(entry)
        atomic_write(path, json.dumps(config, indent=2))

    def go(self) -> bool:
        self.system()
        steps = {"core": self.core, "voice": self.voice, "tts": self.tts, "push": self.push, "embeddings": self.embeddings,
                 "documents": self.documents}
        for name in COMPONENTS:
            if name in self.components:
                try:
                    steps[name]()
                except InstallError as e:
                    if name == "core":
                        raise
                    self.note(False, f"{name}: {e}")  # optional features are isolated: the others go on
        for what in self.unavailable:
            self.out(f"Not available on this system: {what}")
        if self.check:
            self.out("Complete." if not self.missing else f"{len(self.missing)} thing(s) to install: run without --check.")
        elif self.missing:
            self.out(f"Done, except: {', '.join(self.missing)}. Run again to finish.")
        else:
            self.out(f"Done. Start it with: {LAUNCH}")
        return not self.missing


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog=INSTALL, description="Install or check Hearthside.")
    p.add_argument("--check", action="store_true", help="verify only, change nothing")
    p.add_argument("--cpu", action="store_true", help="no graphics card")
    p.add_argument("--only", default=",".join(COMPONENTS), help=f"some of: {', '.join(COMPONENTS)}")
    p.add_argument("--yes", action="store_true", help="do not ask before large downloads")
    p.add_argument("--whisper", choices=[k.removeprefix("whisper-") for k in WHISPERS],
                   help="the recognition model (default: asked, or the recommended one)")
    p.add_argument("--tts-engine", choices=list(ENGINES), help="the speech server (default: asked, or fish-speech)")
    p.add_argument("--fish-dir", default=str(default_fish_dir()))
    p.add_argument("--sovits-dir", default=str(default_fish_dir("gpt-sovits")))
    a = p.parse_args(argv)
    components = [c.strip() for c in a.only.split(",") if c.strip()]
    if unknown := [c for c in components if c not in COMPONENTS]:
        p.error(f"unknown component(s): {', '.join(unknown)}")
    installer = Installer(PROJECT, DATA_DIR, Path(a.fish_dir).expanduser().absolute(), components, a.check, a.cpu, a.yes,
                          sovits_dir=Path(a.sovits_dir).expanduser().absolute(),
                          whisper=a.whisper and f"whisper-{a.whisper}", engine=a.tts_engine or "")
    try:
        ok = installer.go()
    except InstallError as e:
        print(f"FAIL {e}")
        return 1
    except KeyboardInterrupt:
        print("\nStopped. Run again to continue where it stopped.")
        return 1
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

"""Guided installer, started by ./setup/install.sh (which brings uv):

  ./setup/install.sh [--check] [--cpu] [--only core,voice,tts,push] [--yes]

  --check  verify only: what is there, missing, partial or corrupt; writes nothing (exit 1 if incomplete)
  --cpu    no graphics card: CPU builds of torch, recognition and speech on the processor
  --only   a partial install: some components only (default: all)

Sized to the NVIDIA card's memory: 8 GB or more, all on the card (faster-whisper large-v3-turbo); 4 GB, the speech
server on the card and faster-whisper medium on the processor (int8); less or none, all on the processor (small).

Components: core (the app's environment), voice (speech recognition: faster-whisper and its model),
tts (the speech server: fish-speech 1.5 and its weights), push (phone notifications).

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
FISH_GIT, FISH_TAG = "https://github.com/fishaudio/fish-speech.git", "v1.5.1"
TORCH = ["torch==2.4.1", "torchaudio==2.4.1"]  # fish-speech 1.5 wants torch <= 2.4.1, hence Python 3.12
TTS_PORT = 8080
COMPONENTS = ("core", "voice", "tts", "push")
CHUNK = 1 << 20
MAC = sys.platform == "darwin"
INSTALL, LAUNCH = (r"setup\install.bat", "hearthside.bat") if os.name == "nt" else ("./setup/install.sh", "./hearthside.sh")


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def default_fish_dir() -> Path:
    """Where each system keeps an app's data; outside data/ so an existing Linux install is found again."""
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Hearthside" / "fish-speech"
    if MAC:
        return Path.home() / "Library" / "Application Support" / "Hearthside" / "fish-speech"
    return Path.home() / ".local" / "share" / "fish-speech"


def tts_unsupported() -> str:
    """Why fish-speech 1.5 cannot be installed here, or "" (torch 2.4.1 has wheels for these only)."""
    machine = platform.machine().lower()
    if MAC and machine != "arm64":
        return "torch 2.4.1 has no build for Intel Macs"
    if os.name == "nt" and machine not in ("amd64", "x86_64"):
        return "torch 2.4.1 has no build for this processor"
    return ""


# The packages giving each tool, per system (winget ids checked against winget-pkgs).
POPPLER = {"winget": "oschwartz10612.Poppler", "brew": "poppler", "apt": "poppler-utils", "dnf": "poppler-utils",
           "pacman": "poppler"}
PACKAGES = {
    "git": {"winget": "Git.Git", "brew": "git", "apt": "git", "dnf": "git", "pacman": "git"},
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
                 ask: Callable[[str], bool] | None = None):
        self.project, self.data_dir, self.fish_dir = project, data_dir, fish_dir
        self.components, self.check, self.cpu, self.out = components, check, cpu, out
        self.http = http or httpx.Client()
        self.ask = ask or (lambda q: yes or not sys.stdin.isatty() or input(f"{q} [Y/n] ").strip().lower() in ("", "y", "yes", "o", "oui"))
        self.whisper, self.stt_device = "whisper-small", "cpu"  # system() sets them from the graphics card
        self.missing: list[str] = []
        self.unavailable: list[str] = []  # not for this system: reported, never a failure

    def models_dir(self, key: str) -> Path:
        return self.data_dir / "models" / f"faster-{key}" if key.startswith("whisper") else \
            self.fish_dir / "checkpoints" / "fish-speech-1.5"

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
        else:
            card, vram = gpu()
            self.out(f"  ok graphics card: {card} ({vram / 1024:.0f} GB)" if card else "  -- graphics card: none found (use --cpu)")
            self.whisper, self.stt_device, slow = plan(0 if self.cpu else vram)
            if slow and not self.cpu and "tts" in self.components:
                self.out(f"     {'no NVIDIA card' if not card else 'under 4 GB'}: the speech server will run on the processor "
                         "(as with --cpu)")
                self.cpu = True
            self.out(f"     speech recognition: faster-{self.whisper} on the "
                     f"{'graphics card' if self.stt_device == 'cuda' else 'processor'}")
        lacking = []
        for tool, what in (("git", "needed for the speech server"), ("pdftotext", "optional: PDF documents"),
                           ("pdftoppm", "optional: scanned PDF pages"), ("tesseract", "optional: scanned documents")):
            found = shutil.which(tool)
            self.out(f"  {'ok' if found else '--'} {tool} ({what})")
            if not found:
                lacking.append(tool)
        if lacking:
            self.out(f"     to install them: {install_hint(lacking)}")
        need = sum(self._left(k) for k, c in ((self.whisper, "voice"), ("fish", "tts")) if c in self.components)
        free = shutil.disk_usage(self.data_dir if self.data_dir.exists() else self.project).free
        self.out(f"  {'ok' if free > need * 1.2 else '--'} disk: {free / 1e9:.1f} GB free, about {need / 1e9:.1f} GB to download")

    def _left(self, key: str) -> int:
        d = self.models_dir(key)
        return sum(size for name, (size, digest) in MODELS[key]["files"].items()
                   if not (d / name).is_file() or (d / name).stat().st_size != size)

    def core(self) -> None:
        self.out("[2] The app's environment")
        extras = [e for e, c in (("voice", "voice"), ("push", "push")) if c in self.components]
        extras += [e for e, m in (("voice", "faster_whisper"), ("push", "pywebpush")) if e not in extras and has_module(m)]
        if self.check:
            for e, m in (("voice", "faster_whisper"), ("push", "pywebpush")):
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
        self.out("[4] Speech server (fish-speech 1.5)")
        d, python = self.fish_dir, venv_python(self.fish_dir / ".venv")
        if why := tts_unsupported():
            self.out(f"  -- not available on this system ({why})")
            self.unavailable.append(f"tts ({why})")
            return
        if self.check:
            tag = capture(["git", "-C", str(d), "describe", "--tags", "--exact-match"])
            self.note(tag.returncode == 0 and tag.stdout.strip() == FISH_TAG, f"fish-speech {FISH_TAG} in {d}")
            self.note(python.is_file() and has_module("torch, fish_speech", str(python)), "its environment (torch)")
            self.fetch("fish")
            return
        if not (d / ".git").is_dir():
            if d.exists() and any(d.iterdir()):
                raise InstallError(f"{d} exists and is not a fish-speech copy: move it, or choose another --fish-dir")
            if run(["git", "clone", "--depth", "1", "--branch", FISH_TAG, FISH_GIT, str(d)]).returncode != 0:
                raise InstallError("git clone failed")
        tag = capture(["git", "-C", str(d), "describe", "--tags", "--exact-match"]).stdout.strip()
        if tag != FISH_TAG:
            raise InstallError(f"{d} is not at {FISH_TAG} ({tag or 'unknown version'}): left untouched")
        if not python.is_file() and run(["uv", "venv", "--python", "3.12", str(d / ".venv")]).returncode != 0:
            raise InstallError("cannot create the speech server's environment")
        if not has_module("torch, fish_speech", str(python)):
            if MAC and not any(Path(p, "include", "portaudio.h").is_file() for p in ("/opt/homebrew", "/usr/local")):
                self.note(False, "speech server: pyaudio needs portaudio first: brew install portaudio")
                return
            if MAC:  # PyPI's torch is the one with Apple graphics support; there is no CUDA there.
                index, what = [], "Mac"
            elif self.cpu:
                index, what = ["--index-url", "https://download.pytorch.org/whl/cpu"], "processor"
            else:
                index, what = ["--index-url", "https://download.pytorch.org/whl/cu121"], "graphics card"
            if not self.ask(f"  Install torch for the {what} (about {3 if what == 'graphics card' else 1} GB)?"):
                self.note(False, "speech server environment: skipped")
                return
            for cmd in (["uv", "pip", "install", "--python", str(python), *TORCH, *index],
                        ["uv", "pip", "install", "--python", str(python), "-e", str(d)]):
                if run(cmd).returncode != 0:
                    raise InstallError(f"failed: {' '.join(cmd)}")
        if not self.fetch("fish"):
            return
        ckpt = self.models_dir("fish")
        command = [str(python), "tools/api_server.py", "--listen", f"127.0.0.1:{TTS_PORT}",
                   "--llama-checkpoint-path", str(ckpt), "--decoder-checkpoint-path",
                   str(ckpt / "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"), "--decoder-config-name", "firefly_gan_vq",
                   *self.device(python)]
        self.service({"name": "tts", "command": command, "cwd": str(d), "health": f"http://127.0.0.1:{TTS_PORT}/v1/health",
                      "start_timeout": 600, "restart": True, "optional": True})
        self.settings({"tts": {"url": f"http://127.0.0.1:{TTS_PORT}"}}, only_if_default=True)
        self.out(f"  ok {LAUNCH} starts it")

    def device(self, python: Path) -> list[str]:
        if MAC:  # no --half: mps and the processor run fish-speech in bfloat16
            mps = capture([str(python), "-c", "import torch; print(torch.backends.mps.is_available())"]).stdout.strip() == "True"
            return ["--device", "mps" if mps else "cpu"]
        return ["--device", "cpu"] if self.cpu else ["--half"]

    def push(self) -> None:
        self.out("[5] Phone notifications")
        if self.check:
            self.note(has_module("pywebpush"), "pywebpush")

    # --- what the app reads ---
    def settings(self, patch: dict, only_if_default: bool) -> None:
        from core.settings import Settings, SettingsStore
        store = SettingsStore(self.data_dir / "settings.json")
        default = Settings()
        if only_if_default:  # never overrides a choice the person made
            # a model folder this installer chose earlier is not a choice: a bigger card upgrades it
            ours = {str(self.models_dir(k)) for k in MODELS if k.startswith("whisper")}
            patch = {k: v for k, v in patch.items()
                     if getattr(store.value, k) in (getattr(default, k), *ours) or (k == "tts" and not store.value.tts.url)}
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
        steps = {"core": self.core, "voice": self.voice, "tts": self.tts, "push": self.push}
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
    p.add_argument("--fish-dir", default=str(default_fish_dir()))
    a = p.parse_args(argv)
    components = [c.strip() for c in a.only.split(",") if c.strip()]
    if unknown := [c for c in components if c not in COMPONENTS]:
        p.error(f"unknown component(s): {', '.join(unknown)}")
    installer = Installer(PROJECT, DATA_DIR, Path(a.fish_dir).expanduser().absolute(), components, a.check, a.cpu, a.yes)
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

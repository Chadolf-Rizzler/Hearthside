"""Repository hygiene, CI-friendly: nothing secret, personal or temporary can reach a commit.

    python scripts/check_repo_hygiene.py

Reads the files git tracks (`git ls-files`), so an ignored file can never be reported and nothing under `data/` is read.
Five families of findings, exit 1 when there is any: (1) a real config file, a QA artifact or a log is tracked, (2) a
report was written at the repository root instead of docs/reports/, (3) a secret-shaped string is committed, (4) an
absolute home path or a personal address is committed, (5) a Markdown relative link points at a file that is not in the
repository.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Files that must never be tracked: the real configuration (it holds keys), runtime data and QA artifacts.
FORBIDDEN_PATHS = (
    re.compile(r"^config/settings\.json$"), re.compile(r"^config/mcp_servers\.json$"),
    re.compile(r"^config/messengers\.json$"), re.compile(r"^data/"), re.compile(r"^downloads/"),
    re.compile(r"^qa/"), re.compile(r"^envs/"), re.compile(r"^vendor/"), re.compile(r"\.log$"),
    re.compile(r"(^|/)instance\.json$"), re.compile(r"(^|/)settings\.json\.bak$"),
)

# Reports belong under docs/reports/. The repository root holds only the files every reader needs (README,
# CONTRIBUTING), so a QA or merge report written there is a finding instead of a new habit.
REPORT_NAME = re.compile(r"(?i)^(?:report|qa[_-]?report|.*[_-]report|fixes[_-].*|rapport[_-].*|audit[_-].*)\.md$")

# Secret shapes. A line that also says it is a placeholder (fake, example, xxxx, …) is not a finding.
SECRETS = (
    ("telegram bot token", re.compile(r"\b\d{5,}:[A-Za-z0-9_-]{25,}")),
    ("API key", re.compile(r"\b(?:sk|rk|pk)-[A-Za-z0-9_-]{24,}")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{30,}")),
    ("Hugging Face token", re.compile(r"\bhf_[A-Za-z0-9]{30,}")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |OPENSSH |EC |PGP )?PRIVATE KEY-----")),
    ("bearer token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._-]{24,}")),
)
PLACEHOLDER = re.compile(r"(?i)fake|example|placeholder|your[_-]|xxxx|dummy|redacted|change[_-]?me|<[^>]+>")

# Personal data: an absolute home directory, or a real-looking address (example.com and .invalid are fine).
# `user`, `you`, `me` and `name` are the placeholders the docs and the tests use.
ANONYMOUS = r"(?!user\b|you\b|me\b|name\b|<)"
PERSONAL = (
    (re.compile(rf"/home/{ANONYMOUS}[A-Za-z0-9._-]{{2,30}}/"), "an absolute home path"),
    (re.compile(rf"/Users/{ANONYMOUS}[A-Za-z0-9._-]{{2,30}}/"), "an absolute home path"),
    (re.compile(rf"[A-Za-z]:[\\/]+Users[\\/]+{ANONYMOUS}[A-Za-z0-9._-]{{2,30}}"), "an absolute home path"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@(?!example\.(?:com|org|net)\b|localhost\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
     "a personal email address"),
)

TEXT_SUFFIXES = {".py", ".md", ".json", ".js", ".cjs", ".mjs", ".css", ".html", ".txt", ".yml", ".yaml", ".sh",
                 ".toml", ".cfg", ".ini", ".example", ".ps1", ".bat"}
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
SKIPPED_DIRS = {".git", "envs", "vendor", "node_modules", "data", "downloads"}


def tracked_files():
    """Every file git tracks, relative to the project root (a plain walk when there is no git checkout)."""
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, timeout=120, check=True).stdout
        return sorted(path for path in out.decode("utf-8", "replace").split("\0") if path)
    except (OSError, subprocess.SubprocessError):
        return sorted(str(path.relative_to(ROOT)) for path in ROOT.rglob("*")
                      if path.is_file() and not SKIPPED_DIRS & set(path.relative_to(ROOT).parts))


def read(path):
    try:
        return (ROOT / path).read_text("utf-8", errors="replace")
    except OSError:
        return ""


def forbidden_paths(files):
    return [f"{path}: never tracked (a real config file, runtime data or a QA artifact)"
            for path in files for pattern in FORBIDDEN_PATHS if pattern.search(path)]


def report_findings(files):
    """A report in the repository root: it belongs in docs/reports/ (move it, then link to it)."""
    return [f"{path}: a report belongs in docs/reports/, not in the repository root"
            for path in files if "/" not in path and REPORT_NAME.fullmatch(path)]


def secret_findings(files):
    found = []
    for path in files:
        if Path(path).suffix not in TEXT_SUFFIXES:
            continue
        for number, line in enumerate(read(path).splitlines(), 1):
            if PLACEHOLDER.search(line):
                continue
            for name, pattern in SECRETS:
                if pattern.search(line):
                    found.append(f"{path}:{number}: a {name} is committed")
    return found


def personal_findings(files):
    me = Path(os.path.expanduser("~")).name
    mine = re.compile(rf"(?:/home/|/Users/|[A-Za-z]:[\\/]+Users[\\/]+){re.escape(me)}\b") if len(me) > 2 else None
    found = []
    for path in files:
        if Path(path).suffix not in TEXT_SUFFIXES:
            continue
        for number, line in enumerate(read(path).splitlines(), 1):
            if mine is not None and mine.search(line):
                found.append(f"{path}:{number}: this machine's own home path")
                continue
            for pattern, what in PERSONAL:
                if pattern.search(line):
                    found.append(f"{path}:{number}: {what}")
                    break
    return found


def link_findings(files):
    found = []
    for path in files:
        if not path.endswith(".md") or SKIPPED_DIRS & set(Path(path).parts):
            continue
        for target in LINK.findall(read(path)):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            local = target.split("#", 1)[0]
            if local and not (ROOT / path).parent.joinpath(local).exists():
                found.append(f"{path}: {target} does not exist")
    return found


def main(argv=None):
    global ROOT
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and not argv[0].startswith("-"):        # another checkout, for a test
        ROOT = Path(argv.pop(0)).resolve()
    files = tracked_files()
    groups = (("forbidden paths", forbidden_paths(files)), ("root reports", report_findings(files)),
              ("secrets", secret_findings(files)),
              ("personal data", personal_findings(files)), ("broken links", link_findings(files)))
    findings = [finding for _name, rows in groups for finding in rows]
    for finding in findings:
        print(f"  !! {finding}")
    print(f"repo hygiene: {len(files)} tracked file(s), {len(findings)} finding(s)")
    if "--quiet" not in argv:
        for name, rows in groups:
            print(f"  {len(rows):>2} {name}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())

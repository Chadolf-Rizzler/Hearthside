"""Every relative link in a Markdown file resolves, and the documents the QA run found missing stay gone.

The QA run found broken relative links to `LICENSE.TODO`, `THIRD_PARTY_NOTICES.md` and `README.fr.md` (deleted in its
working tree). Those three are now deleted here for good, with every link to them: this test keeps a later edit from
pointing at a file that is not in the repository. Offline: paths only, no HTTP.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
SKIPPED = {".git", "envs", "vendor", "node_modules", "data", "downloads"}
DELETED = ("LICENSE.TODO", "THIRD_PARTY_NOTICES.md", "README.fr.md")


def markdown_files():
    return sorted(path for path in ROOT.rglob("*.md") if not SKIPPED & set(path.relative_to(ROOT).parts))


def relative_targets(path):
    """The relative link targets of one document (http(s), anchors and mailto are someone else's business)."""
    for target in LINK.findall(path.read_text("utf-8", errors="replace")):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        local = target.split("#", 1)[0]
        if local:
            yield target, local


def test_every_relative_link_resolves():
    broken = [f"{path.relative_to(ROOT)} -> {target}"
              for path in markdown_files() for target, local in relative_targets(path)
              if not (path.parent / local).exists()]
    assert broken == [], "broken relative links:\n" + "\n".join(broken)


def test_the_three_documents_the_qa_run_found_missing_are_gone_and_unlinked():
    for name in DELETED:
        assert not (ROOT / name).exists(), f"{name} was deleted on purpose (QA run, item 3)"
        linked = [f"{path.relative_to(ROOT)} -> {target}"
                  for path in markdown_files() for target, local in relative_targets(path)
                  if Path(local).name == name]
        assert linked == [], "a document still links to a file that is gone:\n" + "\n".join(linked)


def test_the_documentation_index_is_not_empty():
    """A link check that walks no file would pass silently: the index and the README must both be found."""
    names = {path.name for path in markdown_files()}
    assert {"README.md", "index.md", "DEVELOPMENT.md"} <= names

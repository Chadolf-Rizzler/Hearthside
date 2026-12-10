#!/usr/bin/env python3
"""Check the interface translations: dictionaries valid and complete, page keys known, {variables} consistent,
no visible English left. Usage: python3 tests/check_i18n.py — exit status 1 when a check fails."""

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "web" / "static"


def ui_languages():
    """config.py's ui_languages(): the dictionaries actually present in web/static/i18n."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from hearthside.config import ui_languages as config_ui_languages
    return tuple(config_ui_languages())


I18N = STATIC / "i18n"
PAGES = ("index.html", "settings.html")
SCRIPTS = (
    "js/common.js",
    "js/use.js",
    "js/use/shared.js",
    "js/use/chat.js",
    "js/use/socket.js",
    "js/use/dialog.js",
    "js/use/bubbles.js",
    "js/use/messengers.js",
    "js/use/mic.js",
    "js/use/onboard.js",
    "js/use/outgoing.js",
    "js/use/reminders.js",
    "js/use/sfx.js",
    "js/use/stage.js",
    "js/use/avatar.js",
    "js/use/builder.js",
    "js/use/devices.js",
    "js/use/knowledge.js",
    "js/use/models.js",
    "js/use/persona.js",
    "js/use/prefs.js",
    "js/settings.js",
)

# Brand, key labels and technical tokens that stay as they are.
ALLOWED_WORDS = {
    "Hearthside", "GitHub", "EN", "FR", "JSON", "Live2D", "Cubism", "TTS", "STT", "CPU", "GPU",
    "API", "URL", "README", "W", "F", "L", "M", "Esc", "vLLM", "LM", "Studio", "LocalAI",
}
SKIP_TAGS = {"script", "style", "svg", "symbol", "defs", "path", "code", "kbd", "noscript"}
MARKED = ("data-i18n", "data-i18n-title", "data-i18n-placeholder", "data-i18n-aria-label")
MARKED_ATTRIBUTE = {
    "data-i18n-title": "title",
    "data-i18n-placeholder": "placeholder",
    "data-i18n-aria-label": "aria-label",
}
VARIABLE = re.compile(r"\{(\w+)\}")
WORD = re.compile(r"[A-Za-z]{2,}")
DIMENSION = re.compile(r"^\d+(?:[.,]\d+)?\s*(?:px|ms|s|%|k|B)?$")


def load(lang):
    path = I18N / f"{lang}.json"
    if not path.exists():
        fail(f"missing dictionary: {path.relative_to(ROOT)}")
    try:
        table = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        fail(f"{path.relative_to(ROOT)}: invalid JSON ({error})")
    if not isinstance(table, dict):
        fail(f"{path.relative_to(ROOT)}: expected a flat object of keys")
    # "_meta" is the language's registry entry (config.py reads it), not a translatable key
    meta = table.pop("_meta", None)
    if not isinstance(meta, dict):
        fail(f'{path.relative_to(ROOT)}: no "_meta" block — expected {{"name": ..., "native": ..., "speech": true|false}}')
    for field in ("name", "native"):
        if not str(meta.get(field) or "").strip():
            fail(f'{path.relative_to(ROOT)}: "_meta" needs a non-empty "{field}"')
    if not isinstance(meta.get("speech"), bool):
        fail(f'{path.relative_to(ROOT)}: "_meta" needs "speech": true or false')
    return table


def fail(message):
    print(f"ERREUR  {message}")
    sys.exit(1)


def variables(text):
    return sorted(set(VARIABLE.findall(text or "")))


class Uses(HTMLParser):
    """Keys used by a page, and the visible text left outside a data-i18n element."""

    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.page = page
        self.stack = []      # [tag, inside a data-i18n element]
        self.keys = []
        self.leftovers = []

    def _marked(self):
        return any(entry[1] for entry in self.stack)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        marked = self._marked()
        for attribute, name in MARKED_ATTRIBUTE.items():
            key = attrs.get(attribute)
            if key:
                self.keys.append(key)
                if not attrs.get(name):
                    self.leftovers.append((tag, f"{key}: no English fallback in {name}"))
        key = attrs.get("data-i18n")
        if key:
            self.keys.append(key)
        self.stack.append([tag, marked or bool(key)])
        if tag in SKIP_TAGS:
            return
        for name in ("title", "placeholder", "aria-label"):
            value = (attrs.get(name) or "").strip()
            if not value or "://" in value or "/" in value:
                continue
            if not re.search(r"[A-Za-z]{3,}", value) or " " not in value:
                continue
            if attrs.get("data-i18n-" + name):
                continue
            self.leftovers.append((tag, f'{name}="{value}"'))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self._marked() or any(entry[0] in SKIP_TAGS for entry in self.stack):
            return
        text = " ".join(data.split())
        if not text or not WORD.search(text) or DIMENSION.match(text):
            return
        if all(word in ALLOWED_WORDS or not word.islower() for word in WORD.findall(text)):
            return
        self.leftovers.append(("text", text))


def js_keys(name):
    text = (STATIC / name).read_text(encoding="utf-8")
    found = []
    for match in re.finditer(r"\b(?:tn|t)\(\s*([\"'])([A-Za-z0-9_.]+)\1", text):
        found.append((match.group(2), match.group(0).startswith("tn(")))
    return text, found


def main():
    languages = ui_languages()
    if "en" not in languages:
        fail("web/static/i18n/en.json is missing (the fallback dictionary)")
    tables = {code: load(code) for code in languages}
    en = tables["en"]
    problems = []

    # (a) and (c): every dictionary has en's keys, with the same {variables}
    for code, table in tables.items():
        if code == "en":
            continue
        for key in sorted(set(en) - set(table)):
            problems.append(f"{code}.json is missing {key}")
        for key in sorted(set(table) - set(en)):
            problems.append(f"{code}.json has {key}, en.json does not")
        for key in sorted(set(en) & set(table)):
            if variables(en[key]) != variables(table[key]):
                problems.append(f"{key}: variables {variables(en[key])} (en) vs {variables(table[key])} ({code})")

    # (b) every key a page or a script uses exists in en.json
    used = set()
    for page in PAGES:
        parser = Uses(page)
        parser.feed((STATIC / page).read_text(encoding="utf-8"))
        used.update(parser.keys)
        for tag, text in parser.leftovers:
            problems.append(f"{page}: English left outside data-i18n ({tag}): {text}")
    for name in SCRIPTS:
        _, found = js_keys(name)
        for key, plural in found:
            if key.endswith("."):
                if not any(existing.startswith(key) for existing in en):
                    problems.append(f"{name}: dynamic prefix {key} matches no key")
                continue
            if plural:
                used.update({key + "_one", key + "_other"})
            else:
                used.add(key)
    for key in sorted(used):
        if key not in en:
            problems.append(f"en.json has no key {key} (used by a page or a script)")

    if problems:
        for problem in problems:
            print(f"ERREUR  {problem}")
        print(f"\n{len(problems)} problem(s).")
        return 1
    print(f"i18n OK — {len(en)} keys in {', '.join(f'{code}.json' for code in languages)}, "
          f"{len(used)} used by the pages and the scripts, variables identical, no English left in the pages.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

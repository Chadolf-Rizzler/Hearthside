"""Personality editing endpoints: the first-launch identity, the persona files and the simple builder.
Their FORMAT sections are contract-bound; saves are validated warn-only, written atomically and hot-reloaded.
"""


import functools
import os
import re as _re
from datetime import datetime
from zoneinfo import ZoneInfo

from hearthside import config as app_config
from contract import templates
from hearthside import paths


BRAIN_DIR = paths.PERSONA_DIR
SHIPPED_DIR = paths.PERSONA_DEFAULT_DIR

# Her clock: settings.json "app" "timezone" — the zone her prompts (time of day, weekday) and memory
# timestamps live in. LOCAL_TZ loads it at boot and is hot-applied here on save.
DEFAULT_TIMEZONE = "Asia/Tokyo"
COMMON_TIMEZONES = (
    "Pacific/Honolulu", "America/Anchorage", "America/Los_Angeles", "America/Vancouver", "America/Denver",
    "America/Chicago", "America/Mexico_City", "America/New_York", "America/Toronto", "America/Sao_Paulo",
    "UTC", "Europe/London", "Europe/Paris", "Europe/Berlin", "Europe/Madrid", "Europe/Rome", "Europe/Amsterdam",
    "Europe/Istanbul", "Europe/Moscow", "Asia/Dubai", "Asia/Kolkata", "Asia/Bangkok", "Asia/Jakarta",
    "Asia/Singapore", "Asia/Shanghai", "Asia/Hong_Kong", "Asia/Taipei", "Asia/Manila", "Asia/Seoul", "Asia/Tokyo",
    "Australia/Perth", "Australia/Sydney", "Australia/Melbourne", "Pacific/Auckland",
)


def _zone(name):
    """ZoneInfo for an IANA name, or None when the name is unknown."""
    try:
        return ZoneInfo(name)
    except Exception:
        return None


def _clock(zone_name):
    """What time it is for her right now, for her pages: {timezone, local, abbrev, offset}."""
    zone = _zone(zone_name)
    if zone is None:
        return None
    now = datetime.now(zone)
    return {"timezone": zone_name, "local": now.strftime("%a %H:%M"), "abbrev": now.tzname() or "",
            "offset": now.strftime("%z")}

TARGETS = {
    "deep":     {"file": "deep.txt",      "kind": "deep"},
    "surface":  {"file": "surface.txt",   "kind": "surface"},
    "thinking": {"file": "thinking.txt", "kind": "thinking"},
}
IDENTITY_KEYS = ("user_name", "persona_name", "timezone", "city", "user_language", "onboarded")

# Simple mode: the [SECTION] blocks before the first `---` (the FORMAT boundary); [CHARACTER — …] is not
# editable, everything from the next section through [PERSONALITY] is free persona prose.

_SECTION_RE = _re.compile(r"(?m)^\[([^\]\n\r]+)\][ \t]*\r?$")


def _replace_file(dst, data):
    """Write the bytes beside the target, then swap: a half-written prompt is never read."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dst)








class _Persona:
    """Her persona files and identity fields, as her pages read and write them."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.app = ctx.app
        self.request = ctx.request
        self.jsonify = ctx.jsonify

    def install(self):
        self.route("/api/persona", ("GET",), self.persona_get)
        self.route("/api/persona/identity", ("POST",), self.persona_identity)
        self.route("/api/persona/reset", ("POST",), self.persona_reset)
        print("[persona] personality endpoints installed")

    def route(self, path, methods, handler):
        """One route: another page's write is refused (403), a bad value answers 400."""
        @self.app.route(path, methods=list(methods))
        @functools.wraps(handler)
        def view():
            try:
                return handler()
            except PermissionError as error:
                return self.jsonify({"ok": False, "error": str(error)}), 403
            except ValueError as error:
                return self.jsonify({"ok": False, "error": str(error)}), 400
        return view

    def action_request(self, action):
        if self.request.headers.get("Origin") or self.request.headers.get("X-Hearthside-Action") != action:
            raise PermissionError("Use the Hearthside page for this action.")
        value = self.request.get_json(silent=True) if self.request.is_json else None
        if not isinstance(value, dict):
            raise ValueError("A JSON object is required.")
        return value

    def reload(self, target):
        try:
            if target in self.ctx.template_reloaders:
                self.ctx.template_reloaders[target]()
            if self.ctx.run_template_check is not None:
                self.ctx.run_template_check()
        except Exception as error:
            return f"saved, but hot reload reported: {error}"
        return None

    def config(self):
        """settings.json "app" as her pages read it ({} when it is absent or unreadable)."""
        try:
            return app_config.read_section("app", self.ctx.root) or {}
        except Exception:
            return {}

    def persona_get(self):
        files = {}
        for key, spec in TARGETS.items():
            try:
                files[key] = templates.read_text_bom(BRAIN_DIR / spec["file"])
            except Exception:
                files[key] = ""
        cfg = self.config()
        timezone = str(cfg.get("timezone") or DEFAULT_TIMEZONE)
        return self.jsonify({"ok": True,
                             "user_name": cfg.get("user_name", "User"),
                             "persona_name": cfg.get("persona_name", app_config.DEFAULT_PERSONA_NAME),
                             "timezone": timezone,
                             "city": str(cfg.get("city") or ""),
                             "user_language": app_config.user_language(cfg),
                             # onboarding stays false until this is true
                             "onboarded": bool(cfg.get("onboarded", False)),
                             "clock": _clock(timezone),
                             "timezones": sorted(set(COMMON_TIMEZONES) | {timezone}),
                             "files": files,
                             "template_check": self.ctx.template_check or {}})









    def apply_identity(self, updates):
        """Write identity fields to settings.json "app" and hot-apply them in the running brain."""
        cfg = self.config()
        cfg.update(updates)
        app_config.write_section("app", cfg, self.ctx.root)
        identity = {}
        if "timezone" in updates:
            identity["local_tz"] = _zone(updates["timezone"])   # every "now" in the brain reads it at call time
        if "user_name" in updates:
            identity["user_name"] = updates["user_name"]
        if "city" in updates:
            identity["city"] = updates["city"]
        if identity:
            self.ctx.apply_identity(**identity)
        if "user_language" in updates:
            identity["user_language"] = updates["user_language"]   # her prompts and {detected_lang} read it at turn time
        if "persona_name" in updates:
            templates.PERSONA_NAME = updates["persona_name"]
            for mod_name in ("extraction", "memory", "memory_method"):
                try:
                    __import__(mod_name).PERSONA_NAME = updates["persona_name"]
                except ImportError:     # a module this build does not ship
                    pass
            self.ctx.apply_identity(persona_name=updates["persona_name"])
        return cfg

    def identity_payload(self, cfg, **extra):
        timezone = str(cfg.get("timezone") or DEFAULT_TIMEZONE)
        return self.jsonify({"ok": True, "user_name": cfg.get("user_name"),
                             "persona_name": cfg.get("persona_name"),
                             "timezone": timezone, "clock": _clock(timezone),
                             "city": str(cfg.get("city") or ""),
                             "user_language": app_config.user_language(cfg),
                             "onboarded": bool(cfg.get("onboarded", False)), **extra})

    def persona_identity(self):
        value = self.action_request("persona-identity")
        if not set(value) <= set(IDENTITY_KEYS) or not value:
            raise ValueError("Send user_name, persona_name, timezone, city, user_language and/or onboarded.")
        cfg = self.apply_identity(self.identity_updates(value))
        return self.identity_payload(cfg, note="Applied to new turns. Memory rendering and the history window "
                                               "pick the new names up fully after a restart.")

    def persona_reset(self):
        """Put the shipped persona back: brain/persona_default/ overwrites the personal copy in brain/persona/.
        Explicit and total — this is the one action that replaces edits — then hot-reload and re-check."""
        self.action_request("persona-reset")
        if not SHIPPED_DIR.is_dir():
            raise ValueError("The default persona is missing (brain/persona_default/ is not installed).")
        copies = []
        for spec in TARGETS.values():
            src = SHIPPED_DIR / spec["file"]
            if not src.is_file():
                raise ValueError(f"brain/persona_default/{spec['file']} is missing.")
            copies.append((spec["file"], src, BRAIN_DIR / spec["file"]))
        for src in sorted((SHIPPED_DIR / "shared").glob("*.txt")):
            copies.append((f"shared/{src.name}", src, BRAIN_DIR / "shared" / src.name))
        for _, src, dst in copies:
            _replace_file(dst, src.read_bytes())
        try:
            for target in TARGETS:
                reloader = self.ctx.template_reloaders.get(target)
                if reloader is not None:
                    reloader()
            if self.ctx.run_template_check is not None:
                self.ctx.run_template_check()
        except Exception as error:
            note = f"restored, but hot reload reported: {error}"
        else:
            note = "Applied to the next turn."
        return self.jsonify({"ok": True, "files": [label for label, _, _ in copies],
                             "template_check": self.ctx.template_check or {}, "note": note})

    def identity_updates(self, value):
        updates = {}
        for key in ("user_name", "persona_name"):
            if key in value:
                name = value[key]
                if not isinstance(name, str) or not name.strip() or len(name) > 40:
                    raise ValueError(f"{key} must be a short non-empty string.")
                updates[key] = name.strip()
        if "timezone" in value:
            name = value["timezone"]
            if not isinstance(name, str) or not name.strip() or len(name) > 64 or _zone(name.strip()) is None:
                raise ValueError("timezone must be an IANA zone name such as America/Los_Angeles or Asia/Tokyo.")
            updates["timezone"] = name.strip()
        if "city" in value:
            city = value["city"]
            if not isinstance(city, str) or len(city) > 80:
                raise ValueError("city must be a short string (it may be empty).")
            updates["city"] = " ".join(city.split())
        if "user_language" in value:
            lang = value["user_language"]
            if not isinstance(lang, str) or lang.strip().lower() not in app_config.USER_LANGUAGES:
                raise ValueError("user_language must be one of: " + ", ".join(app_config.USER_LANGUAGES) + ".")
            updates["user_language"] = lang.strip().lower()
        if "onboarded" in value:
            if not isinstance(value["onboarded"], bool):
                raise ValueError("onboarded must be true or false.")
            updates["onboarded"] = value["onboarded"]
        return updates


def register_persona(ctx):
    _Persona(ctx).install()

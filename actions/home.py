"""Home Assistant: reads and controls the devices the person ticked in the settings, through its REST API
(https://developers.home-assistant.io/docs/api/rest/): GET /api/, GET /api/states, POST /api/services/<domain>/<service>.
Never POST /api/states: it changes what Home Assistant shows, not the device. Off by default.

Only ticked entities exist for the model, and only the services of SERVICES can be called: entity, service and values
are checked here again before each call, whoever asks. An action runs without the person's click only for a lamp or a
plug they set to automatic; any other one needs `approved`, what they saw when they clicked (tools.py).

An action is sent once, never again. If its outcome is not known (no answer in time, connection lost, error 5xx), the
state is read again and only what it confirms is told.

The token goes in a header, to the saved address only: no redirect is followed. Names and states are data."""

import asyncio
import json
import logging

import httpx

from core.settings import HomeEntity
from knowledge.documents import clean

log = logging.getLogger(__name__)

TIMEOUT = 15.0  # seconds for a whole request
CONNECT = 5.0
SETTLE = (0.0, 1.0, 3.0)  # seconds before each reading of the state after an action
MAX_FOUND = 2000  # entities listed on the page
MAX_TEXT = 200  # characters of a state or a name

# domain -> service -> the value it takes, if any. What is not here cannot be called (lock, alarm_control_panel, script,
# automation...), nor its entities ticked.
SERVICES: dict[str, dict[str, str]] = {
    "light": {"turn_on": "brightness_pct", "turn_off": ""},
    "switch": {"turn_on": "", "turn_off": ""},
    "scene": {"turn_on": ""},
    "climate": {"set_temperature": "temperature", "turn_on": "", "turn_off": ""},
    "cover": {"open_cover": "", "close_cover": "", "stop_cover": ""},
    "media_player": {"turn_on": "", "turn_off": "", "media_play": "", "media_pause": "", "media_stop": "",
                     "volume_set": "volume_level"},
}
READ_ONLY = ("sensor", "binary_sensor")
AUTOMATIC = ("light", "switch")  # a scene can hide other actions, a cover can be a garage door
SHOWN = ("unit_of_measurement", "device_class", "temperature", "current_temperature", "min_temp", "max_temp", "hvac_action",
         "volume_level", "media_title", "current_position")  # attributes the model sees

STATE = {"name": "state", "description": "Read the state of one of the home's devices.",
         "inputSchema": {"type": "object", "properties": {"entity_id": {"type": "string"}}, "required": ["entity_id"]}}
ACTION = {"name": "action", "description": "Control one of the home's devices, with one of the services listed for it.",
          "inputSchema": {"type": "object", "properties": {
              "entity_id": {"type": "string"}, "service": {"type": "string"},
              "brightness_pct": {"type": "number", "minimum": 1, "maximum": 100, "description": "light.turn_on only"},
              "temperature": {"type": "number", "description": "climate.set_temperature only"},
              "volume_level": {"type": "number", "minimum": 0, "maximum": 1, "description": "volume_set only"}},
              "required": ["entity_id", "service"]}}


class HomeError(Exception):
    """`code`: unreachable, timeout, auth, redirect, refused, server, bad_reply, not_configured, not_found, not_allowed,
    bad_value. `detail`: for bad_value, what is accepted. `sent`: the request may have reached Home Assistant."""

    def __init__(self, code: str, detail: str = "", sent: bool = False):
        super().__init__(code)
        self.code, self.detail, self.sent = code, detail, sent


def domain(entity_id: str) -> str:
    return entity_id.partition(".")[0]


def modes(entity_id: str) -> list[str]:
    """The modes the person may choose, the default first; [] for what is never offered."""
    d = domain(entity_id)
    if d in READ_ONLY:
        return ["read"]
    return ["ask", *(["auto"] if d in AUTOMATIC else []), "read"] if d in SERVICES else []


def _automatic(e: HomeEntity) -> bool:
    return e.mode == "auto" and domain(e.id) in AUTOMATIC


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _brightness(attributes: dict) -> int | None:
    v = attributes.get("brightness")
    return round(v * 100 / 255) if _number(v) else None


def _confirmed(service: str, value, before: dict, after: dict) -> bool:
    """Does the state show what the service was to do?"""
    state, a = after["state"], after["attributes"]
    if state in ("unavailable", "unknown"):
        return False
    if domain(after["entity_id"]) == "scene":  # its state is when it was last turned on
        return state != before["state"]
    match service:
        case "turn_on":
            shown = _brightness(a)
            return state != "off" and (value is None or shown is not None and abs(shown - value) <= 2)
        case "turn_off":
            return state == "off"
        case "open_cover":
            return state in ("open", "opening")
        case "close_cover":
            return state in ("closed", "closing")
        case "stop_cover":
            return state in ("open", "closed")
        case "media_play":
            return state in ("playing", "buffering")
        case "media_pause":
            return state == "paused"
        case "media_stop":
            return state not in ("playing", "paused", "buffering")
        case "set_temperature":
            return _number(a.get("temperature")) and abs(a["temperature"] - value) <= 0.5  # rounded to its own step
        case "volume_set":
            return _number(a.get("volume_level")) and abs(a["volume_level"] - value) <= 0.02
    return False


class Home:
    def __init__(self, settings, http: httpx.AsyncClient, chat):
        self.settings, self.http, self.chat = settings, http, chat
        self.error = ""  # last error code talking to Home Assistant
        self.answered = False  # it has answered since the last settings change
        self._lock = asyncio.Lock()  # one action at a time, in the order asked

    @property
    def conf(self):
        return self.settings.value.home

    def changed(self, connection: bool) -> None:
        """After a settings change; `connection`: the address or the token too."""
        if connection:
            self.error, self.answered = "", False
        self.chat.tools.drop_stale()

    # the REST API
    async def _request(self, method: str, path: str, body: dict | None = None) -> httpx.Response:
        conf = self.conf
        if not conf.url or not conf.token:
            raise HomeError("not_configured")
        try:
            r = await self._send(method, conf.url.rstrip("/") + path, body, conf.token)
        except HomeError as e:
            if e.code not in ("refused", "not_found"):  # those are about one call, not the connection
                self.error = e.code
            log.warning("home assistant: %s", e.code)  # nothing else: no address, no device
            raise
        self.error, self.answered = "", True
        return r

    async def _send(self, method: str, url: str, body: dict | None, token: str) -> httpx.Response:
        try:
            async with asyncio.timeout(TIMEOUT):  # httpx's own is per read: a slow drip would never end
                r = await self.http.request(method, url, json=body, headers={"authorization": f"Bearer {token}"},
                                            follow_redirects=False, timeout=httpx.Timeout(TIMEOUT, connect=CONNECT))
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol, httpx.InvalidURL):
            raise HomeError("unreachable") from None
        except (TimeoutError, httpx.TimeoutException):
            raise HomeError("timeout", sent=True) from None
        except httpx.HTTPError:
            raise HomeError("unreachable", sent=True) from None
        if r.is_success:
            return r
        if r.status_code >= 500:  # an action that failed on the way: it may have done part of its work
            raise HomeError("server", sent=True)
        raise HomeError("redirect" if r.is_redirect else {401: "auth", 403: "auth", 404: "not_found"}
                        .get(r.status_code, "refused"))

    async def _get(self, path: str, kind: type):
        r = await self._request("GET", path)
        try:
            found = r.json()
        except ValueError:
            found = None
        if not isinstance(found, kind):
            self.error = "bad_reply"
            raise HomeError("bad_reply")
        return found

    async def _state(self, entity_id: str) -> dict:
        s = await self._get(f"/api/states/{entity_id}", dict)
        if s.get("entity_id") != entity_id or not isinstance(s.get("state"), str) or not isinstance(s.get("attributes"), dict):
            raise HomeError("bad_reply")
        return s

    # what is allowed
    def _ticked(self) -> list[HomeEntity]:
        c = self.conf
        return [e for e in c.entities if modes(e.id)] if c.enabled and c.url and c.token else []

    def _entity(self, args: dict) -> HomeEntity | None:
        return next((e for e in self._ticked() if e.id == args.get("entity_id")), None)

    def target(self, args: dict) -> dict | None:
        """The device an action is for, as the person approves it; None if it is not allowed."""
        e, service = self._entity(args), args.get("service")
        if not e or e.mode == "read" or not isinstance(service, str) or service not in SERVICES.get(domain(e.id), {}):
            return None
        return {"url": self.conf.url, "id": e.id, "name": e.name}

    def automatic(self, args: dict) -> bool:
        e = self._entity(args)
        return bool(self.target(args)) and _automatic(e)

    def _permit(self, args: dict, approved: dict | None) -> None:
        if not (self.automatic(args) if approved is None else self.target(args) == approved):
            raise HomeError("not_allowed")

    async def check(self, args: dict) -> dict:
        """The device's state now, once the call's values are found within what the device accepts."""
        if not self.target(args):
            raise HomeError("not_allowed")
        entity_id, service = args["entity_id"], args["service"]
        takes = SERVICES[domain(entity_id)][service]
        given = self._values(args)
        if set(given) - {takes}:
            raise HomeError("bad_value", "no such value for this service")
        now = await self._state(entity_id)
        if not given:
            if takes and takes != "brightness_pct":  # the only one that may be left out
                raise HomeError("bad_value", f"{takes} is needed")
            return now
        a = now["attributes"]
        if takes == "brightness_pct":
            kinds = a.get("supported_color_modes")
            if isinstance(kinds, list) and all(k in ("onoff", "unknown") for k in kinds):
                raise HomeError("bad_value", "this lamp cannot be dimmed")
            low, high = 1, 100  # 0 would turn it off
        elif takes == "volume_level":
            low, high = 0, 1
        else:
            low, high = a.get("min_temp"), a.get("max_temp")
            if not _number(low) or not _number(high):
                raise HomeError("bad_value", "the device does not give its limits")
        if not _number(given[takes]) or not low <= given[takes] <= high:  # NaN too: never between
            raise HomeError("bad_value", f"from {low} to {high}")
        return now

    @staticmethod
    def _values(args: dict) -> dict:
        return {k: v for k, v in args.items() if k not in ("entity_id", "service") and v is not None}

    # the steward's built-in tools
    def tools(self, automatic: bool = False) -> dict[str, dict]:
        """`automatic`: only the actions that need no click (scheduled tasks)."""
        ticked = self._ticked()
        about = lambda e: {"entity_id": e.id, "name": json.loads(clean(e.name))}  # noqa: E731
        can = [e for e in ticked if e.mode != "read" and domain(e.id) in SERVICES and (not automatic or _automatic(e))]
        out = {"state": {**STATE, "entities": [about(e) for e in ticked]}} if ticked else {}
        if can:
            out["action"] = {**ACTION, "entities": [{**about(e), "services": list(SERVICES[domain(e.id)])} for e in can]}
        return out

    async def call(self, name: str, args: dict, approved: dict | None = None) -> tuple[str, str]:
        """(outcome, the device's state as text); outcome: state, confirmed or unconfirmed. Raises HomeError: nothing was
        done. `approved`: target() as the person saw it."""
        if name == "state":
            if not (e := self._entity(args)):
                raise HomeError("not_allowed")
            return "state", self._shown(e.name, await self._state(e.id))
        if name != "action":
            raise HomeError("not_allowed")
        async with self._lock:
            self._permit(args, approved)
            before = await self.check(args)
            self._permit(args, approved)  # the settings may have changed meanwhile; no wait from here to the sending
            entity_id, service, values = args["entity_id"], args["service"], self._values(args)
            label = self._entity(args).name
            try:
                await self._request("POST", f"/api/services/{domain(entity_id)}/{service}", {"entity_id": entity_id, **values})
            except HomeError as e:
                if not e.sent:
                    raise
            after = None
            for wait in SETTLE:
                await asyncio.sleep(wait)
                try:
                    after = await self._state(entity_id)
                except HomeError:
                    after = None
                    continue
                if _confirmed(service, next(iter(values.values()), None), before, after):
                    return "confirmed", self._shown(label, after)
            return "unconfirmed", self._shown(label, after)

    @staticmethod
    def _shown(name: str, s: dict | None) -> str:
        if s is None:
            return json.dumps({"device": name, "state": "could not be read"}, ensure_ascii=False)
        a = s["attributes"]
        out = {"device": name, "state": s["state"][:MAX_TEXT], "brightness_pct": _brightness(a)}
        out |= {k: v[:MAX_TEXT] if isinstance(v, str) else v for k in SHOWN if isinstance(v := a.get(k), str) or _number(v)}
        return json.dumps({k: v for k, v in out.items() if v is not None}, ensure_ascii=False)

    # the settings page
    def status(self) -> dict:
        c = self.conf
        state = ("off" if not c.enabled else "not_configured" if not c.url or not c.token else "error" if self.error
                 else "ok" if self.answered else "untested")
        return {"enabled": c.enabled, "url": c.url, "has_token": bool(c.token), "state": state, "error": self.error,
                "entities": [{**e.model_dump(), "modes": modes(e.id)} for e in c.entities if modes(e.id)]}

    async def test(self) -> dict:
        """The test button: the connection, and the entities that can be ticked. Only reads."""
        try:
            await self._get("/api/", dict)
            states = await self._get("/api/states", list)
        except HomeError as e:
            self.error = e.code  # here "refused" and "not_found" are about the address too
            return {"ok": False, "error": e.code, "found": []}
        found = []
        for s in states:
            entity_id = s.get("entity_id") if isinstance(s, dict) else None
            if not isinstance(entity_id, str) or not modes(entity_id):
                continue
            a = s.get("attributes")
            name = a.get("friendly_name") if isinstance(a, dict) else None
            name = " ".join(name.split())[:100] if isinstance(name, str) else ""
            try:
                e = HomeEntity(id=entity_id, name=name or entity_id[:100], mode=modes(entity_id)[0])
            except ValueError:  # an id outside the known form: never offered
                continue
            found.append({**e.model_dump(), "modes": modes(entity_id)})
        return {"ok": True, "error": "", "found": sorted(found, key=lambda e: e["id"])[:MAX_FOUND]}

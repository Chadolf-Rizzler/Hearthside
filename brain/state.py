"""The brain's live state, in one place: everything that changes while it runs and that more than one module reads.
`brain/server.py` assigns them here and other modules read them (`from brain import state as live`), so none imports the server."""


import os
import threading
import time as _time
from zoneinfo import ZoneInfo

from hearthside import config
from hearthside import paths
from contract import markers


# settings.json → app "timezone" (an IANA name) is hot-applied through this module's globals; absent or invalid →
# Asia/Tokyo. Every "now" reads LOCAL_TZ at call time.
DEFAULT_TZ_NAME = "Asia/Tokyo"

def _load_local_tz():
    try:
        cfg = config.read_section("app", paths.ROOT) or {}
        name = str(cfg.get("timezone") or "").strip()
        if name:
            return ZoneInfo(name)
    except Exception as error:
        print(f"[clock] settings.json 'app' timezone ignored ({error}); using {DEFAULT_TZ_NAME}")
    return ZoneInfo(DEFAULT_TZ_NAME)

LOCAL_TZ = _load_local_tz()
# the app name (status endpoint, health check); runtime overrides it from settings.json → app's "app"
APP_NAME = "Hearthside"


# her model server's key lives in settings.json ("llm" section); the LLM_API_KEY variable, when set, wins
try:
    _key = (config.read_section("llm", paths.ROOT) or {}).get("api_key")
    if _key and not os.getenv("LLM_API_KEY"):
        os.environ["LLM_API_KEY"] = str(_key)
except ValueError as _error:
    print(f"[llm] settings.json could not be read: {_error}")

PROMPTS_DIR = paths.PERSONA_DIR
TEMPLATE_FILE = os.getenv("TEMPLATE_FILE", str(PROMPTS_DIR / "deep.txt"))
SURFACE_TEMPLATE_FILE = str(PROMPTS_DIR / "surface.txt")
THINKING_TEMPLATE_FILE = str(PROMPTS_DIR / "thinking.txt")

_template_cache = None
_surface_template_cache = None
_thinking_template_cache = None
# the boot template check: {file: [problems…]}; /api/status reports it as template_check
TEMPLATE_CHECK = None


DEEP_TEMPLATE_SAY_MARKER = f"{markers.SAY_TAG}\n{markers.THINK_TAG}"                    # {say_marker}: normal
DEEP_TEMPLATE_SAY_MARKER_BLURT = f"{markers.SAY_CONTINUE_TAG}\n{markers.THINK_TAG}"      # {say_marker}: the surface already spoke

INTERRUPT_MARKER = "&"


# The four-role model options, registered by roles from config/settings.json → llm. The model dropdowns
# and the per-role selections below read them; nothing here names a provider.
AVAILABLE_MODELS = {}


# The selected model of each role, set by roles from config/settings.json → llm at start and on every switch.
DEFAULT_SURFACE_MODEL = ""
DEFAULT_DEEP_MODEL = ""
DEFAULT_THINKING_MODEL = ""
SURFACE_MODEL_KEYS = []
DEEP_MODEL_KEYS = []
THINKING_MODEL_KEYS = []

USER_NAME = "User"

# config/settings.json → app "Language you speak"; an identity save hot-applies it here.
USER_LANGUAGE = "en"
# the city she and he live in (settings.json → app city): the {city} of her prompts; runtime overrides it
CITY = ""
# the channel of his latest message: "" = the stage (he is home), "telegram" = he writes instead.
# ws_message refreshes it per message.
_CURRENT_CHANNEL = ""
# False when the stage has her voice off (the speech server sends "voice": false): her reply is read, not heard.
_CURRENT_VOICE = True
# The channel and voice of the turn a generation thread is running. The two values above only keep the newest message's,
# and a page turn and a Telegram turn can overlap: each generation reads its own turn's copy here (brain/turn.py's
# _TurnRun sets it in its thread), so one turn's reply form never depends on what the other client sent meanwhile.
_turn_local = threading.local()


def set_turn_context(channel, voice):
    """This generation thread's turn: its own channel and voice, not the newest message's."""
    _turn_local.channel, _turn_local.voice = str(channel or ""), bool(voice)


def clear_turn_context():
    _turn_local.channel, _turn_local.voice = None, None


def turn_channel():
    channel = getattr(_turn_local, "channel", None)
    return _CURRENT_CHANNEL if channel is None else channel


def turn_voice():
    voice = getattr(_turn_local, "voice", None)
    return _CURRENT_VOICE if voice is None else voice
# A spoken reply stays short: about four sentences unless he asks for a story or for more. Text (Telegram,
# or the page with her voice off) keeps the long form. Prompt only: no code cuts her reply.
VOICE_REPLY_NOTE = "This turn is spoken out loud to him: about four sentences in total is enough, unless he asks for a story or clearly wants to hear you say more;"

HISTORY_GAP_MINUTES = 20

MEMORY_DIR = paths.HISTORY_DIR
MEMORY_FILE = MEMORY_DIR / "conversations.json"
# The three tiers' model choice is persisted, so "the model last used" survives a restart. Hearthside: external
# chat integrations are excluded.
CONVERSATION_HISTORY: list = []
_hist_lock = threading.RLock()  # guards reading, writing and serializing CONVERSATION_HISTORY

# the reflection tier's private log: stored apart from the conversation, interleaved when {thinking_history} renders.
THINKING_LOG_FILE = MEMORY_DIR / "thinking_log.json"
THINKING_LOG: list = []
# the reflection tier's master switch (idle / open / injected / a [[THINK_MORE]] from the deep): it
# starts once that turn is protected and its output (hint/plan/speak) hangs back on history.
THINKING_ENABLED = True
# The speak channel (an open turn) and the idle rhythm, overridden by runtime from settings.json → app.
AUTO_OPEN = False
IDLE_REFLECTION = False
# The log is not consolidated on its own (the shared memory covers the context); only the latest entries are kept.
THINKING_LOG_MAX = 20
_think_lock = threading.RLock()
# reflection concurrency: several requests may run at once (each finds its turn by target_turn_id), with a cap
_THINKING_MAX = 3
_think_state_lock = threading.Lock()
_thinking_inflight = 0
# the pending state: the thought the deep is waiting on while a [[THINK_MORE]] result is still out. During
# it {pending_mind} says "I am already thinking about this", so the deep does not raise its hand twice.
_pending_think = None
_pending_seq = 0


SESSION_BOUNDARY_HOUR = 5  # 5 a.m. is the memory day boundary

_cp_lock = threading.Lock()
_CURRENT_CP: str = ""      # the open checkpoint, e.g. "0318 15 3"
_CURRENT_TURN_NUM: int = 0  # the turn count inside the open checkpoint

HISTORY_THOUGHT_TURNS = 3

_ws_active_lock = threading.Lock()
_ws_active: dict = {}  # turn_id → {"cancel": threading.Event, "reason": str | None}
# the latest active client sid: an open (speaking first) needs to know who to push the turn to; updated on connect and per message
_LAST_SID: str | None = None

# The idle rhythm: after a silence the reflection tier decides whether to speak up or start a topic.
IDLE_TRIGGER_SECONDS = 30
# How often she remarks on a silence (settings.json → app "silence_remarks", applied at once): "normal"
# after IDLE_TRIGGER_SECONDS, "rare" after three times that, "off" never.
SILENCE_REMARKS = "normal"
SILENCE_REMARK_FACTORS = {"normal": 1, "rare": 3}
# The silence clock starts when HER VOICE stops: a turn's text ends long before its last clip has played. A turn
# whose speech_done never comes stops holding the clock after VOICE_PENDING_MAX_S.
VOICE_PENDING_MAX_S = 300
_voice_pending: dict = {}
# budget guard: while he says nothing, at most this many opens in a row, then the idle rhythm waits for
# him (otherwise an open page would talk to itself every thirty seconds, billing forever).
IDLE_MAX_UNANSWERED_OPENS = 2
_last_activity_ts = _time.monotonic()
_idle_fired = False            # whether this stretch of silence already fired (no repeats)
_idle_state_lock = threading.Lock()
# written in her own voice, matching the first person of the reflection tier's "she comes to you" section
IDLE_DEEP_REQUEST = (
    "(About thirty seconds have gone by without an answer, and it has gone a little quiet — should I "
    "speak up right now and pick the thread back up, or start a fresh topic and set the pace? "
    "Help me decide, then let me speak.)"
)
_IDLE_SPANS = {30: "thirty seconds", 90: "a minute and a half"}

DEEP_WAITS_FOR_COMMIT = True
SPECULATIVE_DEEP_WAIT_S = 2.0


# Assigned by brain/server.py once the app, the Socket.IO server and the one AppContext exist.
app = None
socketio = None
ctx = None


# The only writers of the prompt-time copies: the wiring writes the context and these together, so the two cannot drift.
def apply_identity(updates):
    global USER_NAME, CITY, LOCAL_TZ, USER_LANGUAGE
    if "user_name" in updates:
        USER_NAME = updates["user_name"]
    if "city" in updates:
        CITY = updates["city"]
    if "local_tz" in updates:
        LOCAL_TZ = updates["local_tz"]
    if "user_language" in updates:
        USER_LANGUAGE = updates["user_language"]


def set_silence_remarks(value):
    global SILENCE_REMARKS
    SILENCE_REMARKS = value

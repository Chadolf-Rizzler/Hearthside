"""The brain's one explicit state object: what the wiring used to pass around as a dict of string keys.
The context holds references to mutable state and the hooks, so a decorator the wiring installs is what runs."""


from pathlib import Path

from hearthside.config import DEFAULT_PERSONA_NAME


class AppContext:
    """Everything a brain module may use. Plain attributes, no mapping interface."""

    def __init__(self, *, root, brain_dir, app, socketio, request, jsonify, http,
                 config, app_name='Hearthside', persona_name=DEFAULT_PERSONA_NAME, user_name='User', city='',
                 user_language='en', local_tz=None, history_thought_turns=3, history_gap_minutes=20,
                 deep_waits_for_commit=True, speculative_deep_wait_s=2.0, silence_remarks='normal',
                 idle_trigger_seconds=30, auto_open=False, idle_reflection=False,
                 available_models=None, default_surface_model='', default_deep_model='',
                 default_thinking_model='', surface_model_keys=None, deep_model_keys=None,
                 thinking_model_keys=None, history=None, history_lock=None, think_lock=None,
                 active=None, active_lock=None, hooks=None):
        self._init_files(root, brain_dir)
        self._init_app(app, socketio, request, jsonify, http, config)
        self._init_identity(app_name, persona_name, user_name, city, user_language, local_tz,
                            history_thought_turns, history_gap_minutes, deep_waits_for_commit,
                            speculative_deep_wait_s, silence_remarks, idle_trigger_seconds, auto_open,
                            idle_reflection)
        self._init_models(available_models, default_surface_model, default_deep_model,
                          default_thinking_model, surface_model_keys, deep_model_keys, thinking_model_keys)
        self._init_services()
        self._init_state(history, history_lock, think_lock, active, active_lock)
        self._init_hooks()
        self._init_orchestration()
        self._init_observers()
        # The server injects its hooks here (see brain/server.py's _HOOKS): nothing is patched on
        # the context afterwards.
        for name, value in (hooks or {}).items():
            setattr(self, name, value)

    def _init_files(self, root, brain_dir):
        self.root = Path(root)
        self.brain_dir = Path(brain_dir)

    def _init_app(self, app, socketio, request, jsonify, http, config):
        self.app = app
        self.socketio = socketio
        self.request = request
        self.jsonify = jsonify
        self.http = http
        self.config = config

    def _init_identity(self, app_name, persona_name, user_name, city, user_language, local_tz,
                       history_thought_turns, history_gap_minutes, deep_waits_for_commit,
                       speculative_deep_wait_s, silence_remarks, idle_trigger_seconds, auto_open,
                       idle_reflection):
        # Identity and behaviour read from config/settings.json → app; the apply_* callbacks below keep
        # this copy current.
        self.app_name = app_name
        self.persona_name = persona_name
        self.user_name = user_name
        self.city = city
        # config/settings.json → app "Language you speak": one of config.py USER_LANGUAGES.
        self.user_language = user_language
        self.local_tz = local_tz
        self.history_thought_turns = history_thought_turns
        self.history_gap_minutes = history_gap_minutes
        self.deep_waits_for_commit = deep_waits_for_commit
        self.speculative_deep_wait_s = speculative_deep_wait_s
        self.silence_remarks = silence_remarks
        self.idle_trigger_seconds = idle_trigger_seconds
        self.auto_open = auto_open
        self.idle_reflection = idle_reflection

    def _init_models(self, available_models, default_surface_model, default_deep_model,
                     default_thinking_model, surface_model_keys, deep_model_keys, thinking_model_keys):
        # Model roles (roles.register): the listed models, the selected one per role and the
        # non-streaming completion helper the tool layer uses.
        self.available_models = {} if available_models is None else available_models
        self.default_surface_model = default_surface_model
        self.default_deep_model = default_deep_model
        self.default_thinking_model = default_thinking_model
        self.surface_model_keys = [] if surface_model_keys is None else surface_model_keys
        self.deep_model_keys = [] if deep_model_keys is None else deep_model_keys
        self.thinking_model_keys = [] if thinking_model_keys is None else thinking_model_keys
        self.role_manager = None
        self.role_complete = None
        self.pick_stream = None
        self.openai_messages = None
        self.parse_response = None
        self.parse_surface_response = None

    def _init_services(self):
        # Services attached by the wiring.
        self.memory = None
        self.meter = None
        self.embed = None
        # Tool layer (tools.register).
        self.tools_after_turn = None
        self.tools_capabilities = None
        # Chat channels (brain.messengers): a reflection-initiated turn may forward its remark (off by default),
        # and anything he explicitly asked to be told (a reminder) goes out past those limits.
        self.notify_proactive = None
        self.notify = None

    def _init_state(self, history, history_lock, think_lock, active, active_lock):
        # Conversation state: the very objects the brain server mutates.
        self.history = [] if history is None else history
        self.history_lock = history_lock
        self.think_lock = think_lock
        self.active = {} if active is None else active
        self.active_lock = active_lock
        self._thinking_inflight = 0
        self.last_sid = ''
        self.template_check = None

    def _init_hooks(self):
        # Prompt builders and stream parsers the brain server defines.
        self.build_surface_messages = None
        self.build_messages = None
        self.build_thinking_messages = None
        self.parse_thinking_response = None
        self.add_thinking_entry = None
        self.maybe_fire_open = None
        self.run_template_check = None
        self.clock = None
        # Turn bookkeeping helpers the brain server defines (find/save/parse/update).
        self.find_turn = None
        self.save_history = None
        self.parsed_deep = None
        self.discard_turn = None

    def _init_orchestration(self):
        # Orchestration hooks: the brain server's implementations, possibly decorated by the wiring.
        self.run_generation = None
        self.run_reflection = None
        self.fill_deep_defaults = None
        self.memory_block = None
        self.unconsolidated_turns = None
        self.protect_latest = None
        self.start_message = None
        self.start_inject = None
        self.start_open = None
        self.trigger_thinking = None
        self.ws_message = None
        self.ws_inject = None
        self.cancel_turn = None
        self.voice_stopped = None
        self.idle_watch_loop = None

    def _init_observers(self):
        self.stop_work = None
        self.archive_turn = None
        self.mark_complete = None
        self.start_idle_reflection = None
        self.resume_pending = None
        self.template_reloaders = {}
        # Observers the wiring chains: the model transport and the event stream.
        self.after_call = None
        self.event = None
        # The brain server's own copies of the hot-updated values (see apply_identity/set_silence_remarks).
        self.on_identity = None
        self.on_silence_remarks = None

    # ------------------------------------------------------------------ hot updates
    def apply_identity(self, *, user_name=None, city=None, local_tz=None, persona_name=None,
                       user_language=None):
        """A config/settings.json → app save: the context and the prompt-time values move together."""
        updates = {key: value for key, value in (("user_name", user_name), ("city", city),
                                                 ("local_tz", local_tz), ("persona_name", persona_name),
                                                 ("user_language", user_language))
                   if value is not None}
        for key, value in updates.items():
            setattr(self, key, value)
        if updates and self.on_identity is not None:
            self.on_identity(updates)

    def set_silence_remarks(self, value):
        self.silence_remarks = value
        if self.on_silence_remarks is not None:
            self.on_silence_remarks(value)

    def set_template_check(self, check):
        self.template_check = check

    @property
    def thinking_inflight(self):
        """Reflections in flight; the brain server increments it, the wiring reads it to decide she is idle."""
        return self._thinking_inflight

    @thinking_inflight.setter
    def thinking_inflight(self, value):
        self._thinking_inflight = value

"""The context contract: every hook a module reads is the one the wiring actually writes. The tests run the
real module sources against a real AppContext, and each fails while a reader bypasses the context."""
import ast
import tempfile
import threading
import unittest
from pathlib import Path

from tests._context_support import fake_context
from tests._po_support import PAYLOAD, PROMPTS as PERSONA, extract_webui, prepare_prompt_namespace
from tests.test_runtime import FakeApp, FakeSocket

SURFACE_RAW = 'status: ok\ntone: casual_neutral\nmode: say+think\nreply: "Hi there."'
DEEP_RAW = '[casual_neutral]"I am here."\n[[THINK]] She is back.'


class InlineSocket(FakeSocket):
    """start_background_task runs inline: a turn finishes inside the test."""

    def start_background_task(self, target, *args, **kwargs):
        target(*args, **kwargs)


def _namespace(ctx):
    """The extracted brain sources, reading `ctx` where they read `live.ctx`."""
    ns = prepare_prompt_namespace(extract_webui())
    ns["ctx"] = ctx
    ns["socketio"] = ctx.socketio
    return ns


def _root(temp):
    root = Path(temp.name)
    (root / "config").mkdir()
    (root / "brain").mkdir()
    return root


def _app_context(root, socket=None):
    return fake_context(root, app=FakeApp(), socketio=socket or InlineSocket(), jsonify=lambda payload: payload)


def _undecorated(ns, module, name):
    """One function of `module` without its decorator (a Socket.IO handler), exec'd in `ns`."""
    path = PAYLOAD / module
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            node.decorator_list = []
            exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), ns)
            return ns[name]
    raise LookupError(f"{module}: no function {name}")


class AfterTurnHookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.socket = InlineSocket()
        self.ctx = _app_context(_root(self.temp), self.socket)
        self.prompts = []

        def surface(text, **kwargs):
            self.prompts.append("surface")
            return {"system": "SURFACE", "system_dynamic": "SURFACE", "user_content": text, "_history_text": ""}

        def deep(text, **kwargs):
            self.prompts.append("deep")
            return {"system": "DEEP", "system_dynamic": "DEEP", "user_content": text, "_history_text": ""}

        self.ctx.build_surface_messages = surface
        self.ctx.build_messages = deep
        self.ctx.mark_complete = lambda turn_id: None
        self.calls = []
        self.ctx.tools_after_turn = lambda *args: self.calls.append(args)
        self.ns = _namespace(self.ctx)
        self.ns["AVAILABLE_MODELS"] = {"fixture": {}}
        self.ns["_find_turn"] = lambda tid: {"turn_id": tid, "f_user_text": "Hello Companion",
                                             "reply_lang": "en", "reply_lang_reason": "detected"}
        self.ns["update_turn_surface"] = lambda *args: None
        self.ns["update_turn_deep"] = lambda *args: None
        outputs = iter([SURFACE_RAW, DEEP_RAW])
        self.ns["_pick_stream"] = lambda parts, cfg, **kwargs: iter([next(outputs)])

    def tearDown(self):
        self.ns["_ws_active"].clear()
        self.temp.cleanup()

    def test_a_finished_user_turn_reaches_the_tools_clerk(self):
        entry = {"cancel": threading.Event(), "reason": None, "sid": "sid-1"}
        self.ns["_ws_active"]["turn-1"] = entry
        self.ns["_ws_run_generation"]("sid-1", "turn-1", "Hello Companion", "fixture", "fixture", entry)
        self.assertEqual(self.calls,
                         [("turn-1", "Hello Companion", "Hi there. I am here.", "She is back.", "en", None)])
        # the prompts came from the context, so the wiring's phase tagging can apply to them
        self.assertEqual(self.prompts, ["surface", "deep"])


class CapabilityBlockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.ctx = _app_context(_root(temp))
        cls.ns = ns = _namespace(cls.ctx)
        for key, name in (("TEMPLATE_FILE", "deep.txt"), ("SURFACE_TEMPLATE_FILE", "surface.txt"),
                          ("THINKING_TEMPLATE_FILE", "thinking.txt")):
            ns[key] = str(PERSONA / name)
        cls.ctx.fill_deep_defaults = ns["_fill_deep_defaults"]
        cls.ctx.memory_block = lambda *args, **kwargs: ""
        cls.ctx.unconsolidated_turns = lambda *args, **kwargs: []
        ns["CONVERSATION_HISTORY"].clear()

    def setUp(self):
        self.voices = []

        def builder(voice="self"):
            self.voices.append(voice)
            return f"[{'her' if voice == 'third' else 'your'} tools]\n- hermes (unreachable)"

        self.ctx.tools_capabilities = builder

    def test_the_block_reaches_the_surface_and_deep_prompts(self):
        for build in ("build_surface_messages", "build_messages"):
            with self.subTest(prompt=build):
                parts = self.ns[build]("Hello.")
                self.assertNotIn("tools]", parts["system"])
                with_block = self.ns["_with_capabilities"](parts)
                self.assertIn("[your tools]", with_block["system"])
                self.assertNotIn("tools]", parts["system"])       # the input parts are not mutated

    def test_the_reflection_reads_the_third_person_block(self):
        parts = self.ns["build_thinking_messages"]("He seems a little tired.")
        with_block = self.ns["_with_capabilities"](parts, voice="third")
        self.assertIn("[her tools]", with_block["system"])
        self.assertEqual(self.voices, ["third"])

    def test_no_capability_block_without_the_tool_layer(self):
        self.ctx.tools_capabilities = None
        parts = self.ns["build_messages"]("Hello.")
        self.assertEqual(self.ns["_with_capabilities"](parts)["system"], parts["system"])


class PickStreamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.ctx = _app_context(_root(self.temp))
        self.ns = _namespace(self.ctx)

    def tearDown(self):
        self.temp.cleanup()

    def test_the_model_stream_comes_from_the_context(self):
        self.ctx.pick_stream = lambda parts, config, api_key=None: iter(["from-ctx"])
        self.assertEqual(list(self.ns["_pick_stream"]({"user_content": "Hello."}, {})), ["from-ctx"])

    def test_no_transport_says_where_to_configure_it(self):
        self.ctx.pick_stream = None
        with self.assertRaisesRegex(RuntimeError, "config/settings.json"):
            self.ns["_pick_stream"]({"user_content": "Hello."}, {})


class NoModuleGlobalLookupTests(unittest.TestCase):
    def test_no_module_reads_a_hook_through_globals(self):
        package = Path(__file__).resolve().parents[1] / "hearthside"
        offenders = [f"{path.relative_to(package)}:{number}"
                     for path in package.rglob("*.py")
                     for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                     if "globals().get(" in line]
        self.assertEqual(offenders, [], "read the hook from ctx (AppContext), never from globals()")


if __name__ == "__main__":
    unittest.main()

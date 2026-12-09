"""The gateway's Live2D registry: placement hints, old agent stand-ins kept out, and a Setup-page save that
must not strip what it does not edit. Functions are lifted from the gateway sources by AST."""
import ast
import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

from hearthside.paths import is_asset_metadata
from tests._gateway_sources import SOURCE

ROOT = Path(__file__).resolve().parents[1]
WANTED = {"_AVATAR_STAGE_KEYS", "_AVATAR_EDITABLE_KEYS", "_avatar_stage_config", "_avatar_dir",
          "_avatar_model3", "_avatar_banks_doc", "avatar_models"}


class HTTPException(Exception):
    def __init__(self, status_code, detail):
        self.status_code, self.detail = status_code, detail


def _load(models_dir: Path):
    text = SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(text)
    pieces = []
    for node in tree.body:
        names = set()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        if names & WANTED:
            pieces.append(ast.get_source_segment(text, node))
    assert len(pieces) == len(WANTED), f"missing from web/__main__.py: {WANTED - set().union(*[set(p.split('(')[0].split()[-1:]) for p in pieces])}"
    ns = {"Path": Path, "json": json, "os": __import__("os"), "Optional": __import__("typing").Optional, "HTTPException": HTTPException,
          "Request": object, "logger": SimpleNamespace(warning=lambda *a, **k: None),
          "voice_adapter": SimpleNamespace(V2_KEYS=["casual_happy", "polite_neutral"]),
          "AVATAR_MODELS_DIR": models_dir, "is_asset_metadata": is_asset_metadata}
    exec("\n\n".join(pieces), ns)
    return ns


def _model(models_dir: Path, name: str, config: dict | None = None, banks: dict | None = None):
    d = models_dir / name
    d.mkdir(parents=True)
    (d / f"{name}.model3.json").write_text("{}", encoding="utf-8")
    (d / "idle1.motion3.json").write_text("{}", encoding="utf-8")
    if config is not None or banks is not None:
        (d / "banks.json").write_text(json.dumps({"config": config or {}, "banks": banks or {}}), encoding="utf-8")
    return d


def test_registry_lists_models_with_placement_and_mouth_params(tmp_path):
    _model(tmp_path, "Hearthside", {"display_name": "Hearthside", "busy_expression": "Loading",
                                    "scale": 0.42, "nx": 0.84, "ny": 0.7, "head_y": 0.26,
                                    "mouth_open_param": "ParamMouthOpenY"})
    _model(tmp_path, "Host", {"display_name": "Host (old agent stand-in)", "role": "agent"})
    _model(tmp_path, "Plain")
    ns = _load(tmp_path)
    doc = asyncio.run(ns["avatar_models"]())
    by_id = {m["id"]: m for m in doc["models"]}
    assert set(by_id) == {"Hearthside", "Plain"}                     # an old agent stand-in: not a model she can wear
    assert by_id["Hearthside"]["stage"] == {"scale": 0.42, "nx": 0.84, "ny": 0.7, "head_y": 0.26,
                                            "busy_expression": "Loading"}
    assert by_id["Hearthside"]["mouth_open_param"] == "ParamMouthOpenY"
    assert by_id["Plain"]["stage"] == {}
    assert by_id["Plain"]["mouth_open_param"] == "ParamMouthOpenY"


def test_stage_config_ignores_nonsense():
    ns = _load(Path("."))
    cfg = ns["_avatar_stage_config"]({"scale": "big", "nx": True, "ny": 7.5, "head_y": 0.3, "busy_expression": "  "})
    assert cfg == {"head_y": 0.3}


def test_tts_audio_tells_the_page_which_tier_spoke():
    # the Use page drops her "loading" emote when the first deep sentence starts playing
    text = SOURCE.read_text(encoding="utf-8")
    block = text[text.index('"type": "tts_audio",\n            "turn_id": tts_turn_id'):][:1200]
    assert '"kind": inflight.get("kind")' in block


def _function(source: str, signature: str) -> str:
    body = source[source.index(signature):]
    end = re.search(r"\n\s*\}\n", body)
    return body[:end.end()]


def test_her_model_plays_only_what_its_idle_loop_picks():
    """The gateway serves a model3.json without Motions with every loose motion in one "Idle" group, and the
    Live2D library starts a random idle motion; the engine keeps `__idle__` out of what it sees."""
    api = SOURCE.read_text(encoding="utf-8")
    assert 'refs["Motions"] = {"Idle": motions}' in api                 # why: every loose motion is "Idle"
    vendor = (ROOT / "web" / "static" / "js" / "vendor" / "cubism4.min.js").read_text(encoding="utf-8")
    assert "startRandomMotion(this.groups.idle" in vendor                # what the library plays when nothing does
    engine = (ROOT / "web" / "static" / "js" / "live2d-engine.js").read_text(encoding="utf-8")
    assert "delete banks.__idle__" in engine                              # the library never sees it
    motion = (ROOT / "web" / "static" / "js" / "live2d" / "motion.js").read_text(encoding="utf-8")
    idle = _function(motion, "export function startIdleLoop()")
    assert "shared.idleMotionBank" in idle                                 # the loop owns the idle motions
    assert "if (!isMotionPlaying()) pickAndPlayNextIdleMotion();" in idle


def test_her_speech_bubbles_never_say_the_bridges_own_steps():
    """Steps Hermes's bridge makes itself ("sent", "started", "stop requested"…) carry `internal`: the Use page
    keeps them in the tool dialogue but gives them no speech bubble."""
    page = (ROOT / "web" / "static" / "js" / "use" / "bubbles.js").read_text(encoding="utf-8")
    bubbles = _function(page, "function bubbleNewLines(entries)")
    assert "!e.internal" in bubbles

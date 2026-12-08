"""An AppContext for the offline suite: a fake app and socket, no HTTP, no Flask request. The brain's
modules take an explicit context (brain.context.AppContext); these tests build one rather than a dict."""
from pathlib import Path

from brain.context import AppContext


def fake_context(root, *, app, socketio, jsonify, http=None, request=None, **kwargs):
    return AppContext(root=root, brain_dir=Path(root) / "brain", app=app, socketio=socketio,
                      request=request, jsonify=jsonify, http=http, config={}, **kwargs)

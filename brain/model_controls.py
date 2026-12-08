"""Local-only model-selection plumbing: the role manager's lock, plus the silence remarks read from settings.json.
Work in flight keeps the model it started with and a switch refused for it answers 409 "model_busy" (roles.py)."""


import functools


SILENCE_REMARKS = ('off', 'rare', 'normal')

def silence_remarks_value(value):
    """settings.json "app" silence_remarks as the brain uses it: off, rare or normal (the default, also for anything else)."""
    value = str(value or '').strip().lower()
    return value if value in SILENCE_REMARKS else 'normal'




class _Controls:
    """The role manager's lock: one dispatch at a time, so an old surface never pairs with a new deep."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.meter = ctx.meter

    def install(self):
        self.lock_native()

    def lock_native(self):
        """Share the role manager lock around reading both defaults and registering: no old surface/new deep pair."""
        ctx, manager = self.ctx, self.ctx.role_manager
        if manager is None:
            return
        for event, name in (('message', 'ws_message'), ('inject', 'ws_inject')):
            original = getattr(ctx, name)
            if original is None:
                continue

            @functools.wraps(original)
            def dispatch(*args, _original=original, **kwargs):
                with manager.lock:
                    return _original(*args, **kwargs)
            setattr(ctx, name, dispatch)
            ctx.socketio.on_event(event, dispatch)














def register_controls(ctx):
    _Controls(ctx).install()

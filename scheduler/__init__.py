"""Reminders she keeps for him: "in 20 minutes remind me to drink water".

The scheduler lives inside the brain process, because firing a reminder means *she speaks first*: it needs the live
turn state (`ctx.start_open`, `ctx.active`, `ctx.last_sid`) that only the brain has. A separate service would have to
rebuild that over Socket.IO and carry a second copy of the config hot-reload for a handful of events a day.

The layers, each one on its own:
  config.py    settings.json → scheduler: the switch, the cap, the missed-reminder age
  store.py     data/scheduler/reminders.json, replaced in one atomic step
  recur.py     an instant from ISO or plain words, and the next occurrence of a repeat (zoneinfo, DST-correct)
  core.py      the reminders themselves: add, list, cancel, snooze, tick, the missed-reminder policy
  deliver.py   where a fired reminder goes: her stage first, then Text her, otherwise it waits
  provider.py  the tools the clerk may call (add, list, cancel, snooze) — no MCP server, no extra process
  routes.py    /api/scheduler and /api/scheduler/action, the tick thread and the registration hook
  health.py    the pre-flight row
"""

"""The start pipeline, the console dashboard and the pre-flight check."""


import json
import sys
import threading
import time
from typing import NamedTuple

from hearthside import processes
from hearthside import config as state
from hearthside.console import COLOR, RESET, log
from hearthside.console import Dashboard, PageOpener, plain_summary
from hearthside.service import brain_caveat, llm_checks, start_failure
from hearthside.preflight import core_services, preflight, start_plan, write_instance
from hearthside.console import resolve
from hearthside.service import LogWatch
from hearthside.config import embedder_settings, load_tools, tts_port
from hearthside.processes import install_close_handler


# ── The start pipeline: grace, services, the core, then supervise. `hearthside check` alone runs the pre-flight.
class Stack(NamedTuple):
    """What settings.json → tools and config/mcp_servers.json say, read once the ports are settled."""

    cfg: dict
    emb: dict
    tools: dict
    tools_error: str
    services: list
    hermes_services: list
    url: str


def read_settings(args, settings_path):
    """The whole start-up picture: her settings, the embedder, the tools, and what to start."""
    cfg = json.loads(settings_path.read_text(encoding='utf-8-sig'))
    # the interpreter path may be relative to this folder (envs/app/bin/python); resolve() also reads a path written
    # on Windows
    if isinstance(cfg.get('app_python'), str) and cfg['app_python'].strip():
        cfg['app_python'] = str(resolve(cfg['app_python']))
    emb = embedder_settings(cfg)
    ports = ([int(cfg['brain_port']), int(cfg['chat_port']), tts_port(cfg)]
             + ([int(emb['port'])] if emb else []))
    if len(set(ports)) != len(ports) or any(not 1024 <= p <= 65535 for p in ports):
        raise RuntimeError('Use distinct ports between 1024 and 65535.')
    tools, tools_error = load_tools()
    services, hermes_services = start_plan(cfg, tools)
    return Stack(cfg, emb, tools, tools_error, services, hermes_services, f"http://localhost:{cfg['chat_port']}")


def run_check(stack):
    """hearthside check: the pre-flight as it runs now, one OK / -- / !! line per check, then the result."""
    color = sys.stdout.isatty()
    marks = {'ok': 'OK', 'warn': '--', 'err': '!!'}

    def printer(level, name, detail):
        mark = marks.get(level, '--')
        print(f"  {COLOR.get(level, '') + mark + RESET if color else mark} {name:<22} {detail}")
    print(f'{state.APP} pre-flight  {state.ROOT}')
    report = preflight(stack.cfg, stack.emb, stack.tools, stack.tools_error, stack.services, stack.hermes_services,
                       processes.list_processes(), deep=True, printer=printer)
    report.save()
    print(f"  {report.count('ok')} ok · {report.count('warn')} warning(s) · {report.count('err')} problem(s). "
          "No models loaded and no API requests made.")
    print(f'  her page: {stack.url}')
    print('result: ready' if not report.count('err') else 'result: fix the !! lines above (-- lines are informational)')
    sys.exit(1 if report.count('err') else 0)


class LlmWatch(threading.Thread):
    """Keeps the dashboard's LLM rows current: one per provider, probed off the supervise loop."""

    def __init__(self, screen):
        super().__init__(daemon=True, name='watch-llm')
        self.screen, self.stop_flag = screen, threading.Event()

    def run(self):
        while not self.stop_flag.is_set():
            try:
                self.screen['llm'] = llm_checks()
            except Exception:
                self.screen['llm'] = []
            self.stop_flag.wait(6.0)


def start(args, stack):
    """hearthside start: grace, services, the core, then the dashboard until Ctrl+C."""
    cores = core_services(stack.cfg, stack.emb)
    everything = stack.services + stack.hermes_services + cores
    install_close_handler()
    screen = {'url': stack.url, 'phase': 'grace: looking for an earlier instance…', 'services': everything,
              'llm': []}
    dashboard = Dashboard(screen) if sys.stdout.isatty() else None
    if dashboard:
        dashboard.start()
    watchers = []
    llm_watch = LlmWatch(screen)
    llm_watch.start()

    def tick():
        for svc in everything:
            svc.poll()

    try:
        log(f'launcher started ({state.ROOT})')
        screen['grace'] = processes.grace_cleanup(processes.list_processes())   # what an earlier instance left behind
        start_extras(stack.services, stack.hermes_services, screen, watchers, tick)
        start_core(cores, screen, watchers, tick)
        wait_extras(stack.services, stack.hermes_services, tick)
        explain(cores)
        write_instance(everything)
        page = PageOpener(stack.url, next(s for s in cores if s.name == 'speech'),
                          enabled=not getattr(args, 'no_browser', False))
        page.check()
        screen['phase'] = 'running'
        supervise(stack.url, page, everything, stack.services, cores, watchers, screen, tick)
    except KeyboardInterrupt:
        screen['phase'] = 'stopping everything started here…'
        log('Ctrl+C: stopping everything started here')
    finally:
        shutdown(everything, watchers, dashboard, screen, llm_watch)


def explain(cores):
    """Each core row that is not up says why (its own log); an up brain that cannot answer says that."""
    for svc in cores:
        svc.why = start_failure(svc) if svc.state in ('failed', 'exited', 'timeout') else ''
        if svc.name == 'brain':
            svc.caveat = brain_caveat() if svc.state in ('up', 'external') else ''


def start_extras(services, hermes_services, screen, watchers, tick):
    """Services and Hermes first, in parallel, so the brain finds its helper already up."""
    for svc in services + hermes_services:
        screen['phase'] = f'starting {svc.name}…'
        if svc.after:
            dep = next((s for s in services if s.name == svc.after), None)
            if dep is not None and dep.state == 'starting':
                dep.wait_up(tick=tick)
        svc.start()
        watch(svc, watchers)


def start_core(cores, screen, watchers, tick):
    """The core, in order, each waiting for its health check — a failure is a red row, not a stop."""
    for svc in cores:
        screen['phase'] = f'starting {svc.name}…'
        svc.start()
        if svc.state == 'starting':
            watch(svc, watchers)
            svc.wait_up(tick=tick)
        explain(cores)


def watch(svc, watchers):
    """Follow its log while it comes up."""
    if svc.state == 'starting':
        watchers.append(LogWatch(svc))
        watchers[-1].start()


def wait_extras(services, hermes_services, tick):
    """Give the services and Hermes two minutes to answer before the page opens."""
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline and any(s.state == 'starting' for s in services + hermes_services):
        tick()
        time.sleep(0.4)


def supervise(url, page, everything, services, cores, watchers, screen, tick):
    """The dashboard's loop: poll, refresh the live rows, retry a service once, keep the instance record."""
    last_instance = time.monotonic()
    retried = set()
    last_live = 0.0
    while True:
        time.sleep(0.5)
        before = [(s.name, s.state) for s in everything]
        tick()
        if page.check():                 # speech answered after its start timeout (a first start): open it now
            log(f'speech: up after its start timeout; opened {url}')
        if time.monotonic() - last_live > 5:         # rows whose light comes from their own health JSON
            last_live = time.monotonic()
            refresh_live(everything)
            explain(cores)                   # e.g. the key set in config/settings.json: the brain row turns green
        retry_failed(services, retried, watchers)
        changed = before != [(s.name, s.state) for s in everything]
        if changed or time.monotonic() - last_instance > 60:
            if changed:
                explain(cores)           # a core component that died says why, here and in the browser
            write_instance(everything)
            last_instance = time.monotonic()


def refresh_live(everything):
    """A row whose light comes from its own health JSON turns red when that endpoint stops answering."""
    for svc in everything:
        if svc.live_light and svc.state == 'up' and not svc.is_up():
            svc.state, svc.detail = 'exited', f'stopped answering at {svc.health}'
            log(f'{svc.name}: {svc.detail}')


def retry_failed(services, retried, watchers):
    """A service that died while coming up gets one more try; the core components do not — their logs say why."""
    for svc in services:
        if svc.state == 'failed' and svc.started_by_me and svc.name not in retried and svc.started_at \
                and time.monotonic() - svc.started_at < 180:
            retried.add(svc.name)
            log(f'{svc.name}: retrying once')
            time.sleep(3.0)
            svc.start()
            watch(svc, watchers)


def shutdown(everything, watchers, dashboard, screen, llm_watch=None):
    """Ctrl+C or a failure: stop everything started here, close the dashboard, print where it ended."""
    for watcher in watchers:
        watcher.stop_flag.set()
    if llm_watch is not None:
        llm_watch.stop_flag.set()
    for svc in reversed(everything):
        svc.stop()
    try:
        state.INSTANCE.unlink()
    except OSError:
        pass
    if dashboard:
        dashboard.stop_flag.set()
        dashboard.join(timeout=2)
    print(plain_summary(screen))
    print(f'{state.APP} stopped.')

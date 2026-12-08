"""The command line: one subcommand, then that command's own options."""


import argparse
import os
import sys
import traceback

from hearthside import config as state
from hearthside.console import (
    log,
)
from hearthside.launcher import read_settings, run_check, start
from hearthside.config import (
    APP,
)
from hearthside.processes import stop_running


def parse_args(argv=None):
    """The command line: a subcommand first (start when none is given), then that command's own options."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in state.COMMANDS and argv[0] not in ('-h', '--help')):
        argv.insert(0, 'start')
    parser = argparse.ArgumentParser(prog='hearthside', description=__doc__.split('\n\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    start = sub.add_parser('start', help='start her (the default)')
    start.add_argument('--no-browser', action='store_true')
    sub.add_parser('stop', help='stop what this folder started, and nothing else')
    sub.add_parser('check', help='validate config, environments, imports and files; start nothing')
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, OSError, ValueError):   # a stdout that cannot be reconfigured
        pass
    if args.command == 'stop':
        sys.exit(stop_running())
    settings_path = state.settings_file()
    if not settings_path.is_file():
        raise RuntimeError(f'settings.json not found — run the setup first: {state.SETUP} (README, "Set her up"); it '
                           'creates settings.json')
    stack = read_settings(args, settings_path)
    if args.command == 'check':
        run_check(stack)
    start(args, stack)


def report_failure(code, failed):
    """After a failure: print the log's path last, so the error can be read."""
    if not code or not failed:
        return
    print(f'{state.APP} stopped with exit code {code}. The launcher log: {state.LOGS / "launcher.log"} '
          f'(each part of her writes its own {os.path.join("logs", "<name>.log")} next to it)', file=sys.stderr,
          flush=True)


# ── Hearthside launcher — one screen for the whole stack.
if __name__ == '__main__':
    code, failed = 0, False
    try:
        main()
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else (0 if stop.code is None else 1)
    except Exception as error:
        log(f'could not start: {type(error).__name__}: {error}\n{traceback.format_exc()}')
        print(f'{APP} could not start: {error}', file=sys.stderr)
        code, failed = 1, True
    report_failure(code, failed)
    sys.exit(code)

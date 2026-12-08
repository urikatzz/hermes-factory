#!/usr/bin/env python3
"""Restart the Hermes gateway so it runs the deployed Factory, without interrupting a worker.

    python3 runtime/restart_gateway.py              # pause active runs, restart when no card runs, resume them
    python3 runtime/restart_gateway.py --dry-run    # what it would pause, and how many cards run now

Why: the Factory controller runs in two places. A worker's `hermes kanban complete` loads the plugin from disk and so runs a new deploy at
once; the gateway's dispatch ticks keep the code the gateway started with. Until the gateway restarts, one board is driven by two Factory
versions. `hermes gateway restart` refuses while a worker runs (never pass --yes: it interrupts the work), and on a busy run the next card
starts seconds after the last one ends, so waiting for an idle moment can take hours.

So this pauses every active run board (no new card starts; running cards finish and nothing is lost), waits until no card runs, restarts
the gateway, and resumes exactly the boards it paused, whatever happens.
"""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from urllib.parse import quote

HOME = Path(os.environ.get('HERMES_HOME') or Path.home() / '.hermes').expanduser()
REASON = 'Factory deploy: the gateway restarts when the running card finishes; the run resumes by itself right after'
PENDING_UPDATE = 'did not restart running gateways'


def _read(db_path, sql, args=()):
    with closing(sqlite3.connect('file:' + quote(str(db_path)) + '?mode=ro', uri=True, timeout=30)) as conn:
        return conn.execute(sql, args).fetchall()


def boards(home):
    """[(board_id, status, kanban.db)] of every run board that is not archived."""
    rows = _read(home / 'state/factory/board-registry.db', "SELECT board_id, status, db_path FROM factory_boards WHERE status != 'archived'")
    return [(board_id, status, Path(db)) for board_id, status, db in rows]


def running(home):
    """Cards running now on any run board (a board that cannot be read counts as busy)."""
    total = 0
    for _, _, db in boards(home):
        if db.is_file():
            try:
                total += _read(db, "SELECT COUNT(*) FROM tasks WHERE status='running'")[0][0]
            except sqlite3.Error:
                total += 1
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--home', type=Path, default=HOME)
    parser.add_argument('--python', default=None, help='the Hermes venv python (default: <home>/hermes-agent/venv/bin/python)')
    parser.add_argument('--boards-cli', default=None, help='factory_boards.py (default: <home>/factory-dashboard/scripts/factory_boards.py)')
    parser.add_argument('--hermes', default=os.environ.get('HERMES_CLI', 'hermes'))
    parser.add_argument('--timeout', type=float, default=5400, help='seconds to wait for the running cards to finish')
    parser.add_argument('--poll', type=float, default=10)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    home = args.home.expanduser()
    python = args.python or str(home / 'hermes-agent/venv/bin/python')
    cli = args.boards_cli or str(home / 'factory-dashboard/scripts/factory_boards.py')
    env = dict(os.environ, HERMES_HOME=str(home), FACTORY_HERMES_HOME=str(home))
    active = [board_id for board_id, status, _ in boards(home) if status == 'active']
    if args.dry_run:
        print(f"Would pause {', '.join(active) or 'no run board'}; {running(home)} card(s) running now.")
        return 0
    paused, restarted = [], False

    def board(operation, board_id):
        command = [python, cli, operation, board_id] + (['--reason', REASON] if operation == 'pause' else [])
        done = subprocess.run(command, capture_output=True, text=True, timeout=300, env=env)
        output = (done.stdout + done.stderr).strip()
        print(f"{time.strftime('%H:%M:%S')} {operation} {board_id}: {'ok' if done.returncode == 0 else 'FAILED ' + output[-300:]}", flush=True)
        return done.returncode == 0

    try:
        for board_id in active:
            if not board(board_id=board_id, operation='pause'):
                return 1
            paused.append(board_id)
        end = time.time() + args.timeout
        while time.time() < end:
            if running(home) == 0:
                done = subprocess.run([args.hermes, 'gateway', 'restart'], capture_output=True, text=True, timeout=2400, env=env)
                output = (done.stdout + done.stderr).strip()
                if PENDING_UPDATE in output:
                    print('WARNING: Hermes reports a pending update that did not restart running gateways; check `hermes gateway status`.', flush=True)
                if done.returncode == 0 and 'Refusing to restart' not in output:
                    print(f"{time.strftime('%H:%M:%S')} gateway restarted: {output.splitlines()[-1] if output else ''}", flush=True)
                    restarted = True
                    break
                print(f"{time.strftime('%H:%M:%S')} restart refused, a card started meanwhile; waiting", flush=True)
            time.sleep(args.poll)
        if not restarted:
            print(f'The cards did not finish within {args.timeout:.0f} s; the gateway was not restarted.', flush=True)
    finally:
        for board_id in paused:
            board(board_id=board_id, operation='resume')
    return 0 if restarted else 1


if __name__ == '__main__':
    sys.exit(main())

"""runtime/restart_gateway.py: pause the active runs, restart the gateway once no card runs (never with --yes), resume exactly those runs."""
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / 'runtime/restart_gateway.py'

FAKE_HERMES = '''#!/bin/sh
echo "$@" >> "{log}"
case "$*" in *--yes*) echo "never pass --yes"; exit 9;; esac
if [ ! -f "{marker}" ] && [ "{refuse_first}" = 1 ]; then touch "{marker}"; echo "Refusing to restart the gateway: 1 live session(s) would be interrupted."; exit 1; fi
if [ "{refuse_always}" = 1 ]; then echo "Refusing to restart the gateway: 1 live session(s) would be interrupted."; exit 1; fi
echo "Service restart requested"
'''
FAKE_BOARDS = '''import sys
open({log!r}, 'a').write(' '.join(sys.argv[1:3]) + '\\n')
'''


class RestartGatewayTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'home'
        (self.home / 'state/factory').mkdir(parents=True)
        self.log = Path(self.temp.name) / 'log.txt'
        with sqlite3.connect(self.home / 'state/factory/board-registry.db') as conn:
            conn.execute('CREATE TABLE factory_boards(board_id TEXT PRIMARY KEY, status TEXT, db_path TEXT)')
            for board_id, status in (('run-a', 'active'), ('run-b', 'paused'), ('run-c', 'archived')):
                db = self.home / 'kanban/boards' / board_id / 'kanban.db'
                db.parent.mkdir(parents=True)
                with sqlite3.connect(db) as board:
                    board.execute('CREATE TABLE tasks(id TEXT, status TEXT)')
                    board.execute("INSERT INTO tasks VALUES('t_1', ?)", ('running' if board_id == 'run-c' else 'done',))   # an archived board never counts
                conn.execute('INSERT INTO factory_boards VALUES(?,?,?)', (board_id, status, str(db)))
        self.boards_cli = Path(self.temp.name) / 'factory_boards.py'
        self.boards_cli.write_text(FAKE_BOARDS.format(log=str(self.log)))

    def run_tool(self, refuse_first=False, refuse_always=False, *extra):
        hermes = Path(self.temp.name) / 'hermes'
        hermes.write_text(FAKE_HERMES.format(log=self.log, marker=Path(self.temp.name) / 'refused', refuse_first=int(refuse_first), refuse_always=int(refuse_always)))
        hermes.chmod(0o755)
        return subprocess.run([sys.executable, str(TOOL), '--home', str(self.home), '--python', sys.executable, '--boards-cli', str(self.boards_cli),
                               '--hermes', str(hermes), '--poll', '0.05', *extra], capture_output=True, text=True, timeout=120)

    def test_pauses_restarts_after_a_refusal_and_resumes(self):
        done = self.run_tool(refuse_first=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.log.read_text().splitlines(), ['pause run-a', 'gateway restart', 'gateway restart', 'resume run-a'])
        self.assertIn('gateway restarted', done.stdout)

    def test_waits_while_a_card_runs_and_always_resumes(self):
        with sqlite3.connect(self.home / 'kanban/boards/run-a/kanban.db') as board:
            board.execute("UPDATE tasks SET status='running'")
        done = self.run_tool(False, False, '--timeout', '0.3')
        self.assertEqual(done.returncode, 1)
        self.assertEqual(self.log.read_text().splitlines(), ['pause run-a', 'resume run-a'])   # never restarted under a running card
        self.assertIn('was not restarted', done.stdout)

    def test_a_restart_that_keeps_being_refused_still_resumes(self):
        done = self.run_tool(False, True, '--timeout', '0.3')
        self.assertEqual(done.returncode, 1)
        lines = self.log.read_text().splitlines()
        self.assertEqual((lines[0], lines[-1]), ('pause run-a', 'resume run-a'))
        self.assertNotIn('--yes', self.log.read_text())

    def test_dry_run_changes_nothing(self):
        done = self.run_tool(False, False, '--dry-run')
        self.assertEqual(done.returncode, 0)
        self.assertIn('Would pause run-a; 0 card(s) running now.', done.stdout)
        self.assertFalse(self.log.exists())


if __name__ == '__main__':
    unittest.main()

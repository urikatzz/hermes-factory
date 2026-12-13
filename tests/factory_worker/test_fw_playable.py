"""A playable receipt must come from a passing run on an unchanged scratch snapshot."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

FW = Path(__file__).resolve().parents[2] / 'runtime/factory-skills/worker/factory-worker/scripts/fw.py'
LOOP = dict(input='right', before='cell 0', after='cell 1', outcome='goal reached', restart='back at cell 0')


class PlayableTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name) / 'scratch'
        self.ws.mkdir()
        self.root = Path(tmp.name) / 'game'
        (self.root / '.factory').mkdir(parents=True)
        (self.root / '.factory/include.txt').write_text('game.py\n')
        (self.root / '.factory/PLAN.md').write_text('Step onto the exit.')
        (self.root / 'game.py').write_text('def move(x, key): return (x + 1 if key == "right" else 0)\n')
        self.env = dict(os.environ, HERMES_KANBAN_TASK='t_verifier', HERMES_KANBAN_RUN_ID='23', HERMES_KANBAN_WORKSPACE=str(self.ws))
        self.call('manifest', self.root)
        snapshot = self.call('snapshot', self.root, self.ws)
        self.src = Path(snapshot['src_dir'])
        self.sha = snapshot['sha12']
        self.proof = self.ws / 'playable.json'

    def call(self, *args, ok=True):
        result = subprocess.run([sys.executable, str(FW), *args], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def smoke(self, code, **kwargs):
        return self.call('playable', self.src, '--', sys.executable, '-c', code, **kwargs)

    def test_launch_in_snapshot_and_emit_a_run_bound_receipt(self):
        out = self.smoke('''from game import move
import json
start = 0
end = move(start, "right")
assert end == 1 and move(end, "restart") == 0
print("playing")
print(json.dumps(dict(input="right", before=f"cell {start}", after=f"cell {end}", outcome="goal reached", restart="back at cell 0")))''')
        self.assertEqual(json.loads(self.proof.read_text()), dict(LOOP, schema='factory-playable/v1', manifest_sha12=self.sha,
                                                                 task_id='t_verifier', run_id='23'))
        self.assertEqual(out['receipt'], 'factory-playable/v1:' + hashlib.sha256(self.proof.read_bytes()).hexdigest())

    def test_failed_launcher_empty_result_and_no_state_change_cannot_pass(self):
        for code in ('raise SystemExit(1)', 'print("build passed")', 'print("{}")',
                     f'print({json.dumps(dict(LOOP, after=LOOP["before"]))!r})',
                     f'print({json.dumps(dict(LOOP, restart=""))!r})'):
            with self.subTest(code=code):
                self.smoke(code, ok=False)
                self.assertFalse(self.proof.exists())

    def test_refuse_a_live_project_and_a_snapshot_that_changed_during_play(self):
        self.call('playable', self.root, '--', sys.executable, '-c', 'print("unexpected")', ok=False)
        self.smoke(f'open("game.py", "w").write("changed");print({json.dumps(LOOP)!r})', ok=False)
        self.assertFalse(self.proof.exists())
        self.assertIn('def move', (self.root / 'game.py').read_text())

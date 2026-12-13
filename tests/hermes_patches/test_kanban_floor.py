"""Keep the two installation paths for the Kanban dashboard in sync."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'runtime'
PLUGIN = RUNTIME / 'kanban-plugin'
DASHBOARD = RUNTIME / 'factory-dashboard/factory_dashboard/assets'


class KanbanFloorTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is required for the dashboard tests')
    def test_board_state_and_crew(self):
        subprocess.run(['node', '--test', 'tests/kanban/factory-floor.test.mjs'], cwd=ROOT, check=True)

    def test_static_assets_are_in_the_patch_and_the_multi_board_installation(self):
        manifest = json.loads((RUNTIME / 'hermes-patches/manifest.json').read_text())
        files = {file['path']: file['sha256'] for patch in manifest['patches'] for file in patch['files']}
        assets = sorted(PLUGIN.glob('factory-*')) + [PLUGIN / 'style.css', PLUGIN / 'index.js']
        with tempfile.TemporaryDirectory() as home:
            subprocess.run([sys.executable, 'runtime/deploy_multi_board.py'], cwd=ROOT,
                           env=dict(os.environ, HERMES_HOME=home), check=True, stdout=subprocess.DEVNULL)
            for asset in assets:
                path = 'plugins/kanban/dashboard/dist/' + asset.name
                with self.subTest(asset=asset.name):
                    self.assertEqual((Path(home) / 'hermes-agent' / path).read_bytes(), asset.read_bytes())
                    self.assertEqual(files[path], hashlib.sha256(asset.read_bytes()).hexdigest())

    def test_factory_navigation_opens_the_floor_and_preserves_the_run_board(self):
        url = 'http://127.0.0.1:9119/kanban?view=floor'
        for name in ('live.html', 'runs.html'):
            self.assertIn('href="' + url + '"', (DASHBOARD / name).read_text())
        self.assertIn("'%s&board=' + encodeURIComponent(run.board_id)" % url, (DASHBOARD / 'runs.js').read_text())

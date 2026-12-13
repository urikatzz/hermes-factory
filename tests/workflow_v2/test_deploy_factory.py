"""runtime/deploy_factory.py on a throwaway Hermes home: syncs only what differs, adds nothing to skills, verifies, and rolls back exactly."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / 'runtime' / 'deploy_factory.py'


def run(home, *args):
    return subprocess.run([sys.executable, str(SCRIPT), '--home', str(home), *args], capture_output=True, text=True, timeout=120)


class DeployFactoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        for plugin in (self.home / 'plugins/factory-models', self.home / 'profiles/artist/plugins/factory-models'):
            (plugin / 'factory_dashboard').mkdir(parents=True)
            (plugin / '__init__.py').write_text('# old plugin\n')
            (plugin / 'factory_dashboard/project_controller.py').write_text('# old controller\n')
            (plugin / 'factory_dashboard/legacy_only.py').write_text('# a module tracked source no longer has\n')
        (self.home / 'factory-dashboard/factory_dashboard/assets').mkdir(parents=True)
        (self.home / 'factory-dashboard/factory_dashboard/runs_service.py').write_text('# old service\n')
        skill = self.home / 'factory-skills/worker/audio-review'
        (skill / 'factory_art').mkdir(parents=True)
        (skill / 'factory_art/png.py').write_text('# old png\n')
        web = self.home / 'factory-skills/worker/web-scene'
        (web / 'factory_web').mkdir(parents=True)
        (web / 'scripts').mkdir()
        (web / 'factory_web/cdp_capture.mjs').write_text('// old driver\n')
        (web / 'scripts/web_scene_capture.py').write_text('# old cli\n')
        (web / 'SKILL.md').write_text('installed text with this home\'s paths\n')
        worker = self.home / 'factory-skills/worker/factory-worker'
        worker.mkdir(parents=True)
        (worker / 'SKILL.md').write_text('old worker contract\n')
        (self.home / 'scripts').mkdir()
        (self.home / 'scripts/factory_alerts.py').write_text('# old alerts\n')

    def test_deploy_and_restore_the_installed_unity_capture_builder(self):
        relative = 'factory_unity/editor/FactorySceneBuilder.cs'
        builder = self.home / 'factory-skills/worker/unity-scene' / relative
        builder.parent.mkdir(parents=True)
        builder.write_text('// original builder')
        self.assertEqual(run(self.home, '--label', 'unity').returncode, 0)
        self.assertEqual(builder.read_bytes(), (REPO / relative).read_bytes())
        self.assertFalse((builder.parent.parent / 'scene_capture.py').exists())
        backup = next((self.home / 'backups').glob('unity-*'))
        self.assertEqual(run(self.home, '--rollback', str(backup)).returncode, 0)
        self.assertEqual(builder.read_text(), '// original builder')

    def test_existing_patch_kit_updates_and_rolls_back_without_modifying_hermes(self):
        kit = self.home / 'hermes-patches'
        kit.mkdir()
        (kit / 'manifest.json').write_text('{}')
        done = run(self.home, '--label', 'kit')
        self.assertEqual(done.returncode, 0, done.stderr)
        for path in ('manifest.json', 'hermes_patches.py', 'probe_owner_model.py', 'patches/0001-factory-kanban-core.patch'):
            self.assertEqual((kit / path).read_bytes(), (REPO / 'runtime/hermes-patches' / path).read_bytes())
        self.assertFalse((self.home / 'hermes-agent').exists())
        backup = next((self.home / 'backups').glob('kit-*'))
        self.assertEqual(run(self.home, '--rollback', str(backup)).returncode, 0)
        self.assertEqual((kit / 'manifest.json').read_text(), '{}')
        self.assertFalse((kit / 'hermes_patches.py').exists())

    def test_deploy_verify_and_rollback(self):
        dry = run(self.home, '--dry-run')
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn('would add plugins/factory-models/factory_dashboard/project_supervisor.py', dry.stdout)
        self.assertFalse((self.home / 'plugins/factory-models/factory_dashboard/project_supervisor.py').exists())   # a dry run writes nothing
        self.assertEqual(run(self.home, '--verify').returncode, 1)

        done = run(self.home, '--label', 'test')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((self.home / 'hermes-patches').exists())
        tracked = (REPO / 'runtime/factory-dashboard/factory_dashboard/project_controller.py').read_bytes()
        for plugin in (self.home / 'plugins/factory-models', self.home / 'profiles/artist/plugins/factory-models'):
            self.assertEqual((plugin / 'factory_dashboard/project_controller.py').read_bytes(), tracked)
            self.assertTrue((plugin / 'factory_dashboard/model_ladder.py').is_file())
            self.assertTrue((plugin / 'factory_dashboard/legacy_only.py').is_file())   # never deletes what it does not own
        skill = self.home / 'factory-skills/worker/audio-review/factory_art'
        self.assertEqual((skill / 'png.py').read_bytes(), (REPO / 'factory_art/png.py').read_bytes())
        self.assertEqual(sorted(p.name for p in skill.iterdir()), ['png.py'])   # a skill gets no modules its installer did not choose
        web = self.home / 'factory-skills/worker/web-scene'
        self.assertEqual((web / 'factory_web/cdp_capture.mjs').read_bytes(), (REPO / 'factory_web/cdp_capture.mjs').read_bytes())
        self.assertEqual((web / 'scripts/web_scene_capture.py').read_bytes(), (REPO / 'scripts/web_scene_capture.py').read_bytes())
        self.assertEqual(sorted(p.name for p in (web / 'factory_web').iterdir()), ['cdp_capture.mjs'])
        self.assertEqual((web / 'SKILL.md').read_text(), 'installed text with this home\'s paths\n')   # an installer-written skill text is left alone
        tracked = REPO / 'runtime/factory-skills/worker/factory-worker'
        worker = self.home / 'factory-skills/worker/factory-worker'
        self.assertEqual((worker / 'SKILL.md').read_bytes(), (tracked / 'SKILL.md').read_bytes())   # a skill tracked whole is synced whole
        self.assertEqual((worker / 'scripts/fw.py').read_bytes(), (tracked / 'scripts/fw.py').read_bytes())
        self.assertFalse((self.home / 'factory-skills/worker/task-writing').exists())   # never installs a skill that is not there
        self.assertEqual((self.home / 'scripts/factory_alerts.py').read_bytes(), (REPO / 'runtime/factory-scripts/factory_alerts.py').read_bytes())
        self.assertEqual(sorted(p.name for p in (self.home / 'scripts').iterdir()), ['factory_alerts.py'])   # a cron script is installed with its job, never by a deploy
        verified = run(self.home, '--verify')
        self.assertEqual(verified.returncode, 1)                          # copies equal source, but the cards' tools are not installed here
        self.assertIn('missing tool: scene_score.py', verified.stdout)
        self.assertIn('Every live copy equals tracked source.', verified.stdout)
        registry = json.loads((REPO / 'runtime/factory-dashboard/tool-registry.json').read_text())
        for tool in registry['tools']:
            (self.home / tool['installed']).parent.mkdir(parents=True, exist_ok=True)
            if not (self.home / tool['installed']).exists():
                (self.home / tool['installed']).write_bytes((REPO / tool['source']).read_bytes())   # as its installer would
        self.assertEqual(run(self.home, '--verify').returncode, 0, run(self.home, '--verify').stdout)
        deployed = json.loads((self.home / 'state/factory/deployed.json').read_text())
        self.assertTrue(deployed['version'].startswith('test-'))   # the supervisor retries Factory-defect stops after a new deploy
        self.assertIn('nothing to deploy', run(self.home).stdout)   # idempotent
        self.assertEqual(json.loads((self.home / 'state/factory/deployed.json').read_text()), deployed)   # nothing deployed, nothing re-stamped

        backup = next((self.home / 'backups').glob('test-*'))
        manifest = json.loads((backup / 'manifest.json').read_text())
        self.assertIn(dict(path='plugins/factory-models/factory_dashboard/project_controller.py', existed=True), manifest['files'])
        back = run(self.home, '--rollback', str(backup))
        self.assertEqual(back.returncode, 0, back.stderr)
        self.assertEqual((self.home / 'plugins/factory-models/factory_dashboard/project_controller.py').read_text(), '# old controller\n')
        self.assertEqual((self.home / 'plugins/factory-models/__init__.py').read_text(), '# old plugin\n')
        self.assertFalse((self.home / 'plugins/factory-models/factory_dashboard/model_ladder.py').exists())
        self.assertEqual((skill / 'png.py').read_text(), '# old png\n')
        self.assertEqual((web / 'factory_web/cdp_capture.mjs').read_text(), '// old driver\n')
        self.assertEqual((worker / 'SKILL.md').read_text(), 'old worker contract\n')
        self.assertEqual((self.home / 'scripts/factory_alerts.py').read_text(), '# old alerts\n')
        self.assertFalse((worker / 'scripts/fw.py').exists())
        self.assertTrue(json.loads((self.home / 'state/factory/deployed.json').read_text())['version'].startswith('rollback-'))


if __name__ == '__main__':
    unittest.main()

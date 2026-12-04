"""The QA tester joins only the final integration panel of a Unity game whose run opted in with QA_TESTER: yes."""
import tempfile
from pathlib import Path
import unittest

from factory_dashboard.project_cards import INTEGRATION_QA, QA_TESTER
from factory_dashboard.project_controller import ProjectController
from factory_dashboard.project_policy import REPAIR_REVIEWERS, unity_project
from factory_dashboard.workflow_types import CAPABILITIES

NEEDS = dict(art=False, audio=False, ui=False, ux=False)


class QATesterPanel(unittest.TestCase):
    def test_integration_gets_the_qa_tester_only_when_opted_in(self):
        integration = dict(id='integration', needs=NEEDS, risk='normal')
        self.assertIn('qa-tester', ProjectController._panel(['claude-reviewer'], integration, {}, True))
        self.assertNotIn('qa-tester', ProjectController._panel(['claude-reviewer'], integration, {}, False))
        self.assertNotIn('qa-tester', ProjectController._panel(['claude-reviewer'], integration, {}))   # existing callers keep the old panel

    def test_no_small_task_is_ever_play_tested(self):
        for risk in ('normal', 'high'):
            panel = ProjectController._panel(['claude-reviewer'], dict(id='player-movement', needs=NEEDS, risk=risk), {}, True)
            self.assertNotIn('qa-tester', panel)

    def test_a_code_repair_reruns_the_qa_tester(self):
        self.assertIn('qa-tester', REPAIR_REVIEWERS['fixer'])

    def test_qa_tester_is_a_review_profile(self):
        self.assertEqual(CAPABILITIES['qa-tester'], ('review',))


class UnityDetection(unittest.TestCase):
    def test_detects_a_unity_project_at_the_root_or_one_level_down(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertFalse(unity_project(d))
            (root / 'Game' / 'ProjectSettings').mkdir(parents=True)
            (root / 'Game' / 'ProjectSettings' / 'ProjectVersion.txt').write_text('m_EditorVersion: 6000.4.11f1')
            self.assertTrue(unity_project(d))
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'ProjectSettings').mkdir()
            (Path(d) / 'ProjectSettings' / 'ProjectVersion.txt').write_text('x')
            self.assertTrue(unity_project(d))

    def test_missing_or_empty_dir_is_not_unity(self):
        self.assertFalse(unity_project(''))
        self.assertFalse(unity_project('/nonexistent/qa-tester-test'))


class Instructions(unittest.TestCase):
    def test_tester_uses_the_cli_and_restores_the_editor(self):
        self.assertIn('never MCP', QA_TESTER)
        self.assertIn('--enabled false', QA_TESTER)
        self.assertIn('tool_incidents', QA_TESTER)

    def test_integration_installs_the_hook_with_step_cheats(self):
        for needle in ('com.unity.pipeline', 'com.factory.qahook', 'IQAStateProvider', 'IQAActionSink', 'tick n=N', 'QARegistry.Rng'):
            self.assertIn(needle, INTEGRATION_QA)


if __name__ == '__main__':
    unittest.main()

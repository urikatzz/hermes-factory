import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from factory_dashboard.model_policy import ConfigurationError
from factory_dashboard.project_policy import V2_PROFILES
from factory_dashboard.snapshot_service import SnapshotService
from factory_dashboard.task_settings import RoleSettings
from factory_dashboard.task_settings_store import TaskSettingsStore
from factory_dashboard.workflow_capture import WorkflowCapture
from factory_dashboard.workflow_service import WorkflowDashboard
from factory_dashboard.workflow_templates import WorkflowTemplates


class DashboardHistoryTests(unittest.TestCase):
    def test_retired_reviewers_are_visible_in_history_but_cannot_execute(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = TaskSettingsStore(Path(temp.name) / 'factory.db')
        store.seed_defaults({role: RoleSettings('test', 'model', 'high') for role in V2_PROFILES})
        capture = WorkflowCapture(store, WorkflowTemplates(store))
        capture.initialize()
        capture.set_enabled(True)
        old = store.capture_task('default', 'old', 'fixture')
        store.capture_task('default', 'current', 'fixture')
        store.capture_task('other', 'foreign', 'fixture')
        with store._connect() as conn:
            document = json.loads(conn.execute('SELECT document FROM factory_snapshots WHERE id=?', (old,)).fetchone()[0])
            document['workflow']['reviewers'][0]['profile'] = 'claude-reviewer'
            conn.execute('UPDATE factory_snapshots SET document=? WHERE id=?', (json.dumps(document), old))

        reports, catalog = Mock(), Mock()
        reports.report.return_value = dict(parents=[dict(id=key) for key in ('old', 'current', 'foreign')])
        catalog.choices.return_value = []
        snapshots = SnapshotService(reports, store, catalog, 'default', Mock(), Mock())
        dashboard = WorkflowDashboard(snapshots, Mock(), store, 'default', lambda key: dict(phase='delivered'))
        historic, current, foreign = dashboard.report()['parents']
        self.assertEqual(historic['workflow']['definition'], document['workflow'])
        self.assertEqual(historic['requested_settings']['snapshot_id'], old)
        self.assertEqual(current['workflow']['definition']['reviewers'][0]['profile'], 'code-reviewer')
        self.assertEqual(current['workflow']['state']['phase'], 'delivered')
        self.assertTrue(foreign['workflow']['legacy'])
        self.assertNotIn('requested_settings', foreign)
        with self.assertRaisesRegex(ConfigurationError, 'code reviewer'):
            store.snapshot_for_task('default', 'old')

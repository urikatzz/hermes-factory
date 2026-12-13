import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock
import uuid

from factory_dashboard.hermes_intake import HermesIntake
from factory_dashboard.model_policy import ConfigurationError
from factory_dashboard.task_submission import TaskSubmissionService
from factory_dashboard.workflow_capture import intake_selection


class WorkflowOptionsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        (folder / 'repos').write_text('{}')
        self.create = Mock(return_value='t_ticket')
        self.adapter = HermesIntake(folder / 'board', 'default', folder / 'repos', self.create, lambda *a, **kw: sqlite3.connect(':memory:'))
        self.service = TaskSubmissionService(Mock(), self.adapter, 'default', lambda roles: None)
        self.payload = dict(submission_id=str(uuid.uuid4()), defaults_revision=1, project='new', title='Maze', type='feature',
                            prompt='Escape the maze\nWORKFLOW_MODE: light', workflow_mode='full', playable_first=True)

    def test_options_are_captured_separately_from_the_workflow_template_and_prompt(self):
        for selection in ({}, dict(workflow_id='one', workflow_revision=3)):
            with self.subTest(selection=selection):
                payload = dict(self.payload, **selection)
                self.service._validate(payload)
                self.adapter.create_ticket(payload, payload['submission_id'])
                body = self.create.call_args.kwargs['body']
                envelope = json.loads(body.split('\n', 1)[1])
                self.assertEqual(envelope['WORKFLOW_MODE'], 'full')
                self.assertEqual(envelope['PLAYABLE_FIRST'], 'yes')
                self.assertEqual(envelope['REQUEST'], payload['prompt'])
                self.assertEqual(intake_selection(dict(body=body)), dict(type='feature', **selection))

    def test_invalid_options_are_rejected_before_queueing(self):
        for invalid in [dict(workflow_mode='fast'), dict(workflow_mode=[]), dict(playable_first='no'), dict(playable_first=1)]:
            with self.subTest(invalid=invalid), self.assertRaises(ConfigurationError):
                self.service._validate({**self.payload, **invalid})

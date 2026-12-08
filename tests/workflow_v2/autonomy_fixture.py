"""A small project-controller harness for the autonomy tests: a fresh board, a project root and helpers to drive stages."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from board_fixture import Board
from factory_dashboard.workflow_controller import WorkflowController
from factory_dashboard.workflow_state import WorkflowState
from factory_dashboard.workflow_templates import _preset

NEEDS = dict(art=False, audio=False, ui=False, ux=False)
CODE = dict(id='code', title='Build code', owner='developer', dependencies=[], needs=NEEDS)


class ProjectHarness(unittest.TestCase):
    autonomy = None   # None: stops wait for a human (the default); a dict turns the supervisor on

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.board = Board(self.temp.name)
        self.addCleanup(self.board.conn.close)
        self.conn = self.board.conn
        self.state = WorkflowState()
        self.state.initialize(self.conn)
        self.definition = {**_preset('feature'), 'execution_version': 2, 'max_repairs': 2}
        self.root = self.board.create_task(self.conn, title='FACTORY: test', body='PROJECT_MODE: existing\nPROJECT_DIR: ' + self.temp.name + '\nREQUEST: Build a game',
                                           assignee='factory-orchestrator')
        self.conn.execute('INSERT INTO factory_workflow_roots(root_id,snapshot_id,definition,phase) VALUES(?,?,?,?)',
                          (self.root, 'snapshot', json.dumps(self.definition), 'preparing'))
        self.conn.commit()
        self.controller = WorkflowController(self.board, self.state, self.temp.name, autonomy=self.autonomy)
        self.home = Path(self.temp.name) / 'hermes-home'
        previous = os.environ.get('FACTORY_HERMES_HOME')
        os.environ['FACTORY_HERMES_HOME'] = str(self.home)
        self.addCleanup(lambda: os.environ.pop('FACTORY_HERMES_HOME') if previous is None else os.environ.__setitem__('FACTORY_HERMES_HOME', previous))

    def tick(self):
        return self.controller.reconcile(self.conn, self.root)

    def only(self, profile):
        rows = self.board.ready()
        self.assertEqual([r['profile'] for r in rows], [profile])
        return rows[0]

    def ready(self, profile):
        return next(r for r in self.board.ready() if r['profile'] == profile)

    def project(self):
        return json.loads(self.conn.execute('SELECT document FROM factory_project_execution').fetchone()[0])

    def phase(self):
        return self.state.read_root(self.conn, self.root)['phase']

    def attach_json(self, stage, name, document, **overrides):
        """Complete a prepare stage that retains one JSON document next to its report."""
        folder = Path(self.temp.name) / f'{stage["stage_key"]}-{stage["cycle"]}-{stage["evidence_retry"]}-json'
        folder.mkdir(exist_ok=True)
        path = folder / name
        path.write_text(json.dumps(document))
        self.board.complete(stage, **overrides)
        run = self.conn.execute('SELECT id,metadata FROM task_runs WHERE task_id=? ORDER BY id DESC', (stage['task_id'],)).fetchone()
        data = json.loads(run[1]); data['artifacts'].append(str(path))
        self.conn.execute('UPDATE task_runs SET metadata=? WHERE id=?', (json.dumps(data), run[0]))
        self.conn.execute('INSERT INTO attachments VALUES(?,?)', (stage['task_id'], str(path)))
        self.conn.commit()

    def architect(self, tasks):
        self.attach_json(self.only('architect'), 'project-plan.json', dict(tasks=tasks))
        self.tick()

    def approval_phrase(self):
        awaiting = self.project()['awaiting']
        return f"APPROVE {self.root} {awaiting['sha256'][:12]} {(awaiting.get('references_digest') or 'none')[:12]}"

    def plan(self, tasks, art=False):
        self.tick()
        self.board.complete(self.only('factory-orchestrator'), project_scope=dict(art=art, audio=False, ui=False, ux=False))
        self.tick()
        if art:
            self.board.complete(self.only('art-director'))
            self.tick()
            self.controller.resume(self.conn, self.root, self.approval_phrase() + ' Approved: matches the intended look')
        self.architect(tasks)

    def pass_task(self, writer):
        """Writer, verifier and every reviewer of the panel pass."""
        self.board.complete(self.only(writer)); self.tick()
        self.board.complete(self.only('verifier')); self.tick()
        for row in self.board.ready():
            self.board.complete(row)
        self.tick()

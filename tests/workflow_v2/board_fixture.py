"""Small SQLite board adapter; exercise the real state, guard and handoff code."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import sys

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'runtime/factory-dashboard'))
sys.path.append(str(Path.home() / '.hermes/hermes-agent'))

from factory_dashboard.workflow_guards import controller_context
from factory_dashboard.workflow_state import WorkflowState


@dataclass
class Task:
    id: str
    title: str
    body: str
    assignee: str
    status: str
    current_run_id: int | None = None


@dataclass
class Run:
    id: int
    task_id: str
    profile: str
    claim_lock: str
    outcome: str
    summary: str
    metadata: dict


@dataclass
class Attachment:
    stored_path: str


class Board:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.conn = sqlite3.connect(self.directory / 'board.db')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript('''
            CREATE TABLE tasks(id TEXT PRIMARY KEY,title TEXT,body TEXT,assignee TEXT,status TEXT,
                current_run_id INTEGER,completed_at INTEGER,result TEXT,block_kind TEXT,
                consecutive_failures INTEGER DEFAULT 0,created_at INTEGER DEFAULT (strftime('%s','now')));
            CREATE TABLE task_runs(id INTEGER PRIMARY KEY,task_id TEXT,profile TEXT,claim_lock TEXT,
                outcome TEXT,summary TEXT,metadata TEXT,error TEXT,started_at INTEGER,ended_at INTEGER);
            CREATE TABLE task_events(id INTEGER PRIMARY KEY,task_id TEXT,run_id INTEGER,kind TEXT,payload TEXT);
            CREATE TABLE attachments(task_id TEXT,stored_path TEXT);
        ''')
        self.cards = {}

    @contextmanager
    def write_txn(self, conn, allow_nested=False):
        with conn:
            yield

    def create_task(self, conn, **card):
        tid = f't_{len(self.cards)+1:08x}'
        self.cards[tid] = card
        conn.execute('INSERT INTO tasks(id,title,body,assignee,status) VALUES(?,?,?,?,?)',
                     (tid, card['title'], card['body'], card['assignee'], 'ready'))
        context = controller_context(conn)
        if context and context[2]:
            WorkflowState().register_stage(conn, tid, context[1], context[2], context[3], context[4])
        self._append_event(conn, tid, 'created', {})
        return tid

    def get_task(self, conn, tid):
        row = conn.execute('SELECT id,title,body,assignee,status,current_run_id FROM tasks WHERE id=?', (tid,)).fetchone()
        return Task(**dict(row)) if row else None

    def get_run(self, conn, rid):
        row = conn.execute('SELECT id,task_id,profile,claim_lock,outcome,summary,metadata FROM task_runs WHERE id=?', (rid,)).fetchone()
        return Run(**{**dict(row), 'metadata': json.loads(row['metadata'])}) if row else None

    def list_attachments(self, conn, tid):
        return [Attachment(r[0]) for r in conn.execute('SELECT stored_path FROM attachments WHERE task_id=?', (tid,))]

    def _append_event(self, conn, tid, kind, data):
        conn.execute('INSERT INTO task_events(task_id,kind,payload) VALUES(?,?,?)', (tid, kind, json.dumps(data or {}, default=str)))

    def give_up(self, stage, error, crash_output=''):
        """The dispatcher's view of a worker that died: crashed, then gave up, and the card is left blocked (no handoff, no evidence)."""
        conn = self.conn
        self._append_event(conn, stage['task_id'], 'crashed', dict(exit_kind='nonzero_exit', worker_output=crash_output or error))
        self._append_event(conn, stage['task_id'], 'gave_up', dict(failures=2, error=error))
        conn.execute("UPDATE tasks SET status='blocked' WHERE id=?", (stage['task_id'],))
        conn.commit()

    def block_task(self, conn, tid, *, reason, kind, expected_run_id=None):
        conn.execute("UPDATE tasks SET status='blocked',block_kind=?,result=? WHERE id=?",(kind,reason,tid))
        self._append_event(conn,tid,'blocked',dict(reason=reason))
        return True

    def ready(self):
        return [dict(row) for row in self.conn.execute("SELECT s.* FROM factory_workflow_stages s JOIN tasks t ON t.id=s.task_id WHERE t.status='ready' ORDER BY t.rowid")]

    def complete(self, stage, **overrides):
        conn = self.conn
        tid = stage['task_id']
        task = self.get_task(conn, tid)
        kind = stage['kind']
        verdict = {'prepare': 'DONE', 'implement': 'DONE', 'repair': 'DONE', 'verify': 'PASS', 'review': 'NO_BLOCKING_FINDINGS'}[kind]
        if kind == 'review' and any(f'|{sev}|' in str(f) for f in overrides.get('findings') or [] for sev in ('BLOCKER', 'HIGH', 'MEDIUM')):
            verdict = 'CHANGES_REQUIRED'   # a reviewer that reports a defect asks for the change
        manifest = overrides.get('manifest_sha12') or ('abcdef123456' if kind != 'prepare' else 'none')   # a test may move the project files to another manifest
        metadata = dict(contract='factory-worker/v2', workflow_contract='factory-workflow/v1',
                        root=stage['root_id'], stage_key=stage['stage_key'], cycle=stage['cycle']+1,
                        stage=kind.upper(), verdict=verdict, manifest_sha12=manifest,
                        release_audit='PASS',
                        publish_commands=['git status'], findings=[], checks_failed=0)
        report = self.directory / (stage['stage_key'] + f'-{stage["cycle"]}')
        report.mkdir(exist_ok=True)
        artifacts = []
        if kind in ('prepare', 'review', 'verify'):
            plan = report / ('RETRO.md' if stage['profile'] == 'factory-retro' else 'PLAN-REVIEW.md' if stage['stage_key'] == 'project-plan-review' or 'plan-correction-review' in stage['stage_key']
                             else 'PLAN.md' if kind == 'prepare' else 'report.md')
            plan.write_text('Expected behavior\n')
            artifacts.append(str(plan))
        if kind == 'prepare' and stage['profile'] == 'art-director' and stage['stage_key'] == 'project-art-director':
            # Every art plan retains a representative mockup (a PNG of at least 640x360 and 20 KB).
            import struct
            mockup = report / 'plan-mockup.png'
            mockup.write_bytes(b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', 1280, 720) + b'\0' * 24000)
            artifacts.append(str(mockup))
        if kind == 'verify':
            archive = report / ('src-' + manifest + '.tgz')
            archive.write_bytes(b'fixture')
            artifacts.append(str(archive))
        metadata['artifacts'] = artifacts
        suffix = overrides.pop('summary_suffix', '')
        metadata.update(overrides)
        rid = conn.execute('SELECT COALESCE(MAX(id),0)+1 FROM task_runs').fetchone()[0]
        summary = f'VERDICT={metadata["verdict"]} STAGE={metadata["stage"]} CYCLE={metadata["cycle"]} MANIFEST={metadata["manifest_sha12"]}' + suffix
        conn.execute('INSERT INTO task_runs(id,task_id,profile,claim_lock,outcome,summary,metadata) VALUES(?,?,?,?,?,?,?)', (rid, tid, task.assignee, 'owned', 'completed', summary, json.dumps(metadata)))
        conn.execute("UPDATE tasks SET status='done',current_run_id=? WHERE id=?", (rid, tid))
        conn.execute('UPDATE factory_workflow_stages SET active_run_id=? WHERE task_id=?', (rid, tid))
        conn.execute('INSERT INTO task_events(task_id,run_id,kind) VALUES(?,?,?)', (tid, rid, 'spawned'))
        for path in metadata['artifacts']:
            conn.execute('INSERT INTO attachments VALUES(?,?)', (tid, path))
        self._append_event(conn, tid, 'completed', {})
        conn.commit()
        return metadata


def enable_plan_review(test):
    """The reviewer stage is off by default; tests of its retained machinery (findings, correction, reference rulings) switch it on."""
    from unittest import mock
    from factory_dashboard import project_controller
    patcher = mock.patch.object(project_controller, 'PLAN_REVIEW_ENABLED', True)
    patcher.start()
    test.addCleanup(patcher.stop)

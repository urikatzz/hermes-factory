"""What the factory owner is told about a run, and only when the owner is needed (mission §2 and §7).

A run's own cards block, fail and retry as part of normal work: the supervisor recovers them and the runs page shows it. The owner hears
only about what the Factory cannot decide itself, read from the same view the runs page uses (project_supervisor.control_view):

- APPROVAL NEEDED: an art plan waits for the owner's approval (the run waits until they decide);
- DECISION NEEDED: the Factory stopped and handed the run over, with the problem, what it already tried, the options and its recommendation.

Reads the board database read-only (never the hermes CLI: one call can finish a pending update and stop the gateway). Every situation has a
stable key, so the caller announces each one once.
"""
from contextlib import closing
import json
import sqlite3
from urllib.parse import quote

from .project_supervisor import control_view

RUNS_URL = 'http://127.0.0.1:4610/runs'


def _connect(db_path):
    return closing(sqlite3.connect('file:' + quote(str(db_path)) + '?mode=ro', uri=True, timeout=10))


def is_project_board(db_path):
    """True when the board runs v2 projects (it has the controller's project documents): its cards are the supervisor's business."""
    try:
        with _connect(db_path) as conn:
            return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='factory_project_execution'").fetchone())
    except sqlite3.Error:
        return False


def _title(title, prefix):
    title = title or ''
    return (title[len(prefix):].strip() if prefix and title.startswith(prefix) else title)[:80]


def situations(db_path, board_id, prefix='FACTORY:', runs_url=RUNS_URL):
    """[(root_id, key, text)] for each run on the board that needs its owner now."""
    found = []
    with _connect(db_path) as conn:
        rows = conn.execute('SELECT r.root_id, r.phase, r.reason, t.title, t.status, p.document FROM factory_workflow_roots r JOIN tasks t ON t.id=r.root_id '
                            'JOIN factory_project_execution p ON p.root_id=r.root_id').fetchall()
    for root_id, phase, reason, title, status, document in rows:
        if status == 'archived':
            continue
        try:
            project = json.loads(document)
        except ValueError:
            continue
        view = control_view(project, phase)
        if not view or not view.get('needs_you'):
            continue
        name, link = _title(title, prefix), runs_url + '#' + board_id
        if view['state'] == 'approval':
            awaiting = project.get('awaiting') or {}
            lines = ['APPROVAL NEEDED %s | %s' % (root_id, name),
                     'The %s plan is ready for your approval; the run waits until you decide.' % str(awaiting.get('profile') or 'director').replace('-', ' '),
                     'Plan: ' + str(awaiting.get('path') or '(not recorded)')]
            if awaiting.get('mockup'):
                lines.append('Mockup: ' + awaiting['mockup'])
            lines.append('Approve or reject it on the runs page: ' + link)
            found.append((root_id, 'approval@' + str(awaiting.get('sha256') or '')[:12], '\n'.join(lines)))
            continue
        brief = view.get('brief') or {}
        tasks = {t.get('id'): t.get('title') for t in project.get('tasks', []) if isinstance(t, dict)}
        task = brief.get('task')
        lines = ['DECISION NEEDED %s | %s' % (root_id, name),
                 (brief.get('plain') or 'The Factory stopped and cannot continue by itself') + (' (task: %s)' % (tasks.get(task) or task) if task else '') + '.',
                 'What happened: ' + (str(brief.get('problem') or reason or '(no reason recorded)')[:700])]
        tried = brief.get('tried') or []
        if tried:
            lines.append('Already tried by the Factory (%d): %s' % (len(tried), '; '.join(str(t.get('detail') or t.get('action'))[:120] for t in tried[-3:])))
        for n, option in enumerate(brief.get('options') or [], 1):
            lines.append('Option %d: %s (%s)' % (n, option.get('label'), option.get('consequence')))
        if brief.get('recommendation'):
            lines.append('Recommendation: ' + brief['recommendation'])
        lines.append('Decide on the runs page: ' + link)
        found.append((root_id, 'decision@' + str(brief.get('stop') or brief.get('at') or phase), '\n'.join(lines)))
    return found

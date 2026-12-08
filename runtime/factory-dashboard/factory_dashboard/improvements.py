"""The Factory's improvement backlog: what every run taught about the Factory itself, collected across runs (mission §4, §8 and §9).

Production and improvement are separate. A run never changes the Factory: its retro proposes changes and its supervisor records the Factory
defects it met. This module only reads them, from every run board's project document, and merges them into one backlog in which a problem
that recurs across runs is one entry with its count and evidence. Fixing an entry is improvement work: a tested change in the repo, deployed
with runtime/deploy_factory.py, and then marked done here (state/factory/improvement-status.json), so the next runs show whether it held.

Sources, per run:
- retro proposals: improvements.json retained by the retro (factory-improvements/v1), kept in project['retro']['improvements'];
- hand-overs: every time the supervisor handed a problem to the owner that was not a creative or approval decision (mission §2: the
  owner is never the Factory's recovery mechanism); `controller` hand-overs are Factory defects;
- Factory issues the controller recorded (project['factory_issues']), such as a retro that could not run;
- AI resolutions: every stop a stronger model had to diagnose, with its diagnosis and RESOLUTION.md (a deterministic fix is missing there).
"""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import quote

from .model_policy import ConfigurationError
from .project_evidence import retained_json
from . import project_supervisor as supervisor

SCHEMA = 'factory-improvements/v1'
AREAS = ('prompts', 'tooling', 'checks', 'workflow', 'models', 'environment', 'dashboard')
PRIORITIES = ('high', 'medium', 'low')
MAX_ITEMS = 30


def _text(value, limit):
    return ' '.join(str(value or '').split())[:limit]


def read_retro(artifacts):
    """(items, problem) from a retro's retained improvements.json. Lenient: an item needs only a title; unknown areas and priorities are
    normalised. No file is (None, None); an unreadable one is (None, reason)."""
    if not any(re.fullmatch(r'improvements(?:_[0-9]+)?\.json', Path(p).name) for p in artifacts):
        return None, None
    try:
        record = retained_json(artifacts, 'improvements.json')       # one file, no symlink, bounded size, strict JSON
    except ConfigurationError as error:
        return None, 'improvements.json is unreadable: ' + str(error)[:200]
    if not isinstance(record, dict) or record.get('schema') != SCHEMA:
        return None, 'improvements.json is not ' + SCHEMA
    raw = record.get('items')
    if not isinstance(raw, list):
        return None, 'improvements.json has no items list'
    items = []
    for item in raw[:MAX_ITEMS]:
        if not isinstance(item, dict) or not _text(item.get('title'), 200):
            continue
        evidence = item.get('evidence') if isinstance(item.get('evidence'), list) else [item.get('evidence')] if item.get('evidence') else []
        items.append(dict(title=_text(item['title'], 200), area=item.get('area') if item.get('area') in AREAS else 'workflow',
                          priority=item.get('priority') if item.get('priority') in PRIORITIES else 'medium',
                          observed=_text(item.get('observed'), 600), evidence=[_text(e, 200) for e in evidence[:8]],
                          proposal=_text(item.get('proposal'), 800), validation=_text(item.get('validation'), 400)))
    return items, None if items else 'improvements.json has no usable items'


def key_of(kind, title):
    """A stable identity for a backlog entry: the same problem named the same way in two runs is one entry."""
    return kind + ':' + ' '.join(re.findall(r'[a-z0-9]+', str(title).lower()))[:120]


def _signature(problem):
    """A stop's identity across runs: the supervisor's own stop text it matched (project_supervisor.RULES), else the reason without
    run-specific ids, hashes, paths and numbers."""
    text = str(problem or '')
    for _, markers in supervisor.RULES:
        for marker in markers:
            if marker in text:
                return marker
    text = re.sub(r'\bt_[0-9a-f]{6,}\b|\b[0-9a-f]{12,64}\b|/[^\s]+|\b\d+\b', ' ', text.split(' | Unfinished because of it')[0])
    return _text(text, 160)


def _documents(db_path):
    with closing(sqlite3.connect('file:' + quote(str(db_path)) + '?mode=ro', uri=True, timeout=10)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='factory_project_execution'").fetchone():
            return []
        return conn.execute('SELECT p.root_id, p.document, t.title FROM factory_project_execution p LEFT JOIN tasks t ON t.id=p.root_id').fetchall()


def board_paths(registry):
    """[(board_id, kanban.db)] for every board in the registry, an archived one at its archived path."""
    found = []
    for board in registry.list():
        meta = dict(board.meta)
        db = Path(meta['archived_path']) / 'kanban.db' if board.status == 'archived' and meta.get('archived_path') else Path(board.db_path)
        if db.is_file():
            found.append((board.board_id, db))
    return found


def load_status(status_path):
    try:
        status = json.loads(Path(status_path).read_text())
    except (OSError, ValueError):
        return {}
    return status if isinstance(status, dict) else {}


def collect(boards, status=None):
    """The backlog from [(board_id, db_path)]: entries merged across runs, open ones first (high priority, then most runs, then newest)."""
    entries = {}

    def add(key, kind, title, board_id, root_id, run, at, **fields):
        entry = entries.setdefault(key, dict(key=key, kind=kind, title=title, runs=[], count=0, first_seen=at, last_seen=at, evidence=[], **fields))
        entry['count'] += 1
        if run not in entry['runs']:
            entry['runs'].append(run)
        entry['first_seen'], entry['last_seen'] = min(entry['first_seen'], at), max(entry['last_seen'], at)
        for name, value in fields.items():
            if name == 'priority' and PRIORITIES.index(value) < PRIORITIES.index(entry.get('priority', 'low')):
                entry['priority'] = value       # the most urgent assessment wins
            elif value and not entry.get(name):
                entry[name] = value
        entry['evidence'] = entry['evidence'][-11:] + [dict(board=board_id, root=root_id)]

    for board_id, db_path in boards:
        try:
            documents = _documents(db_path)
        except sqlite3.Error:
            continue
        for root_id, document, title in documents:
            try:
                project = json.loads(document)
            except ValueError:
                continue
            run = (title or root_id or '').replace('FACTORY:', '').strip()[:80] or root_id
            retro = project.get('retro') or {}
            for item in retro.get('improvements') or []:
                add(key_of('retro', item['title']), 'retro proposal', item['title'], board_id, root_id, run, (project.get('terminal') or {}).get('at') or 0,
                    area=item['area'], priority=item['priority'], observed=item['observed'], proposal=item['proposal'], validation=item['validation'],
                    report=next((p for p in retro.get('artifacts', []) if Path(p).name.startswith('RETRO')), None))
            for action in (project.get('supervisor') or {}).get('actions') or []:
                category = action.get('category') or ''
                if action.get('action') == 'resolution':
                    # A stronger model had to diagnose this stop: the deterministic recovery did not cover it, so it is a candidate for one
                    # (mission §8: preserve the solution, then turn it into a tool). Each diagnosis is its own entry; the report says more.
                    diagnosis = _text(action.get('diagnosis') or action.get('detail'), 600)
                    add('resolution:' + ' '.join(re.findall(r'[a-z0-9]+', (str(root_id) + ' ' + str(action.get('signature') or action.get('n'))).lower())),
                        'AI resolution (' + (category or 'stop') + ')', _text(re.split(r'(?<=[.!?])\s', diagnosis)[0], 200), board_id, root_id, run,
                        action.get('at') or 0, area='workflow', priority='medium', observed=diagnosis,
                        proposal='the resolver decided: ' + str(action.get('decision') or 'unknown'), report=action.get('report'))
                    continue
                if action.get('action') != 'human' or category in ('', 'human'):
                    continue                    # automatic actions worked; creative and approval decisions are the owner's by design
                signature = _signature(action.get('problem') or action.get('detail'))   # records before 2026-12-08 kept only the detail
                defect = category == 'controller'
                add(key_of(category, signature), 'Factory defect stop' if defect else 'hand-over (' + category + ')', signature, board_id, root_id, run,
                    action.get('at') or 0, area='environment' if category in ('environment', 'configuration') else 'workflow',
                    priority='high' if defect else 'medium', observed=_text(action.get('detail'), 600))
            for issue in project.get('factory_issues') or []:
                add(key_of('issue', issue.get('kind')), 'Factory issue', str(issue.get('kind')), board_id, root_id, run, issue.get('at') or 0,
                    area='workflow', priority='medium', observed=_text(issue.get('reason'), 600))
    decided = status or {}
    for entry in entries.values():
        mark = decided.get(entry['key']) or {}
        entry['status'] = mark.get('status', 'open')
        if mark.get('status') == 'done' and entry['last_seen'] > mark.get('at', 0):
            entry['status'] = 'recurred'     # seen again after it was marked done: the fix did not hold
        entry['note'] = mark.get('note', '')
    order = {'recurred': 0, 'open': 1, 'done': 2, 'rejected': 3}
    return sorted(entries.values(), key=lambda e: (order.get(e['status'], 1), PRIORITIES.index(e.get('priority', 'medium')), -len(e['runs']), -e['last_seen']))


def mark(status_path, key, status, note=''):
    """Record the owner's (or the improvement lane's) decision on a backlog entry: done, rejected or open."""
    if status not in ('done', 'rejected', 'open'):
        raise ValueError('status is done, rejected or open')
    if not isinstance(key, str) or not re.fullmatch(r'[a-z_]+:[a-z0-9 ]{1,120}', key):
        raise ValueError('not a backlog key')
    path = Path(status_path)
    current = load_status(path)
    current[key] = dict(status=status, note=_text(note, 400), at=int(time.time()))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.' + path.name + '.new')
    temporary.write_text(json.dumps(current, indent=1, sort_keys=True) + '\n')
    temporary.replace(path)
    return current[key]

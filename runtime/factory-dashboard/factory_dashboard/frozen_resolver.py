"""Resolve managed attempts exclusively from immutable task associations."""
from dataclasses import asdict
import json
from pathlib import Path
import re
import sqlite3
from contextlib import closing
from urllib.parse import quote
from .factory_model_resolver import board_key
from .model_ladder import escalated
from .model_policy import ConfigurationError
from .task_settings import RoleSettings
import time
from .task_identity import is_root, root_id


class FrozenFactoryResolver:
    def __init__(self, store, board_path, board_id, validate_selection):
        self._store = store
        self._path = Path(board_path).resolve()
        self._board = board_id
        self._validate = validate_selection

    def resolve(self, task, board_path, board):
        if Path(board_path).resolve() != self._path or (board or 'default') != self._board:
            return None
        identity = board_key(self._path, self._board)
        snapshot = self._store.snapshot_for_task(identity, task['id'])
        if snapshot is None:
            title = task.get('title') or ''
            managed = is_root(task)
            if not managed and (re.search(r'\(t_[0-9a-f]+\)\s*$', title) or re.match(r'^\[t_[0-9a-f]+\]', title)):
                with closing(sqlite3.connect('file:' + quote(str(self._path)) + '?mode=ro', uri=True)) as conn:
                    conn.row_factory = sqlite3.Row
                    def lookup(tid):
                        row = conn.execute('SELECT * FROM tasks WHERE id=?', (tid,)).fetchone()
                        return dict(row) if row else None
                    referenced = root_id(task, lookup)
                    referenced_snapshot = self._store.snapshot_for_task(identity,referenced) if referenced else None
                    # Managed workflows use registered identity, never title references.
                    managed = referenced is not None and not (referenced_snapshot and referenced_snapshot.workflow)
            if managed:
                raise ConfigurationError('Factory task snapshot is missing; migration is required')
            return None
        role = task.get('assignee')
        choice = snapshot.legacy_card_settings.get(task['id']) or snapshot.roles.get(role)
        if choice is None:
            raise ConfigurationError('Profile was not captured in this task snapshot: ' + str(role))
        root = self._store.root_for_snapshot(identity, snapshot.id) or task['id']
        project = self._project(root)
        override = self._override_in(project, role)
        if override:
            choice = override
        base, applied = choice, 0
        level, stage_key = self._escalation(project, task['id'])
        if level:
            # The supervisor moved this stage up the model ladder after the cheaper model failed it. Only rungs the role's catalog allows
            # are used; when none is allowed the card keeps its own model.
            def allowed(candidate):
                try:
                    self._validate(candidate, role)
                    return True
                except ConfigurationError:
                    return False
            choice, applied = escalated(choice, level, allowed)
        for field, expected in [('model_override', choice.model), ('provider_override', choice.provider), ('reasoning_effort', choice.effort)]:
            if task.get(field) and task[field] != expected:
                raise ConfigurationError('Native card setting conflicts with immutable Factory snapshot: ' + field)
        self._validate(choice, role)
        source = ('escalated-' + str(applied)) if applied else 'human-override' if override else snapshot.origin
        if applied:
            self._record(dict(at=int(time.time()), board=self._board, root=root, task=task['id'], stage=stage_key, role=role, level=applied,
                              requested=level, base=f'{base.provider}/{base.model} ({base.effort})', model=f'{choice.provider}/{choice.model} ({choice.effort})'))
        return {**asdict(choice), 'source': source, 'revision': snapshot.defaults_revision,
                'root_id': root, 'snapshot_id': snapshot.id}

    def _project(self, root):
        try:
            with closing(sqlite3.connect('file:' + quote(str(self._path)) + '?mode=ro', uri=True)) as conn:
                row = conn.execute('SELECT document FROM factory_project_execution WHERE root_id=?', (root,)).fetchone()
            return json.loads(row[0]) if row else {}
        except (sqlite3.Error, ValueError):
            return {}

    @staticmethod
    def _override_in(project, role):
        spec = (project.get('model_overrides') or {}).get(role) if isinstance(project, dict) else None
        return RoleSettings(spec['provider'], spec['model'], spec.get('effort', 'high')) if spec else None

    def _escalation(self, project, task_id):
        """(level, stage key) the supervisor recorded for this card's stage, else (0, None)."""
        book = project.get('escalations') if isinstance(project, dict) else None
        if not book:
            return 0, None
        try:
            with closing(sqlite3.connect('file:' + quote(str(self._path)) + '?mode=ro', uri=True)) as conn:
                row = conn.execute('SELECT stage_key FROM factory_workflow_stages WHERE task_id=?', (task_id,)).fetchone()
        except sqlite3.Error:
            return 0, None
        entry = book.get(row[0]) if row else None
        return (int(entry.get('level', 0)), row[0]) if isinstance(entry, dict) else (0, row[0] if row else None)

    def _record(self, entry):
        """Escalated model assignments, for the dashboard: Hermes replaces a run's metadata when the worker completes."""
        try:
            folder = self._path.parent
            while folder != folder.parent and folder.name != 'kanban':
                folder = folder.parent
            target = (folder.parent if folder.name == 'kanban' else self._path.parent) / 'state' / 'factory' / 'model-escalations.jsonl'
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, 'a') as handle:
                handle.write(json.dumps(entry, sort_keys=True) + '\n')
        except OSError:
            pass

    def _human_override(self, root, role):
        """The model a human chose for this profile in this project (a recorded resume decision), else None. The snapshot stays immutable;
        the override is read from the project document and is validated by the catalog like any other choice."""
        try:
            with closing(sqlite3.connect('file:' + quote(str(self._path)) + '?mode=ro', uri=True)) as conn:
                row = conn.execute('SELECT document FROM factory_project_execution WHERE root_id=?', (root,)).fetchone()
            spec = (json.loads(row[0]).get('model_overrides') or {}).get(role) if row else None
        except (sqlite3.Error, ValueError, AttributeError):
            return None
        return RoleSettings(spec['provider'], spec['model'], spec.get('effort', 'high')) if spec else None

"""Bring a stored project document up to the current shape when the controller loads it.

Acceptance criteria were removed from the factory. A project recorded before that keeps its work: completed tasks, plans,
history, budgets and approvals are untouched. Only the retired structure goes:

- each task's ``acceptance`` map becomes part of its free-text ``description`` (the words stay, the numbered IDs do not);
- the final integration task's per-AC pointers are replaced by the integration goal;
- the project-wide ``ac_ids`` and ``uncovered_acs`` and the per-task repair ``attribution`` by criterion are dropped.

Findings, waivers, rulings and constraints recorded in the old format are read as they are (see findings.py,
project_decisions.constraint_view and finding_rulings.ruling_for), so they need no rewrite. The migration is idempotent and
recorded once in the orchestration log.
"""
import time

from .project_cards import INTEGRATION_GOAL
from .project_policy import describe_task

RETIRED = ('ac_ids', 'uncovered_acs')


def _work_records(project):
    if isinstance(project.get('work'), dict):
        yield project['work']
    for parked in (project.get('parked') or {}).values():
        if isinstance(parked, dict) and isinstance(parked.get('work'), dict):
            yield parked['work']


def migrate_project(project):
    if not isinstance(project, dict):
        return project
    changed = []
    for task in project.get('tasks') or []:
        if isinstance(task, dict) and 'acceptance' in task:
            describe_task(task)
            changed.append(task.get('id'))
    integration = project.get('integration')
    if isinstance(integration, dict) and 'acceptance' in integration:
        integration.pop('acceptance')
        integration['description'] = INTEGRATION_GOAL
        changed.append('integration')
    for key in RETIRED:
        if key in project:
            project.pop(key)
            changed.append(key)
    for work in _work_records(project):
        if work.pop('attribution', None) is not None:
            changed.append('attribution')
    if changed and not any(e.get('kind') == 'migrated_without_acceptance_criteria' for e in project.get('orchestration_log', [])):
        project.setdefault('orchestration_log', []).append(dict(kind='migrated_without_acceptance_criteria', changed=sorted({str(c) for c in changed}),
                                                                at=int(time.time())))
    return project

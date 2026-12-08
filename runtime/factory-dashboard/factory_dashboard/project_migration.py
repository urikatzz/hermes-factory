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
    _guidance_from_ledger(project)
    _pin_approved_mockup(project)
    escalations = project.get('escalations')
    if isinstance(escalations, dict) and not project.get('resolving'):
        for key in [k for k in escalations if k.startswith('project-resolve-')]:
            escalations.pop(key)   # a resolver's stronger model ends with its resolution (kept by mistake before 2026-12-08)
    return project


def _pin_approved_mockup(project):
    """An art plan approved before 2026-12-08 has no hash of the mockup the human approved it with. Pin the mockup's current bytes once (the board
    retains it read-only next to the plan), so the full-scene gate can compare the game with it. Idempotent; recorded in the orchestration log."""
    import hashlib
    from pathlib import Path
    approval = (project.get('approvals') or {}).get('art-director')
    art = next((p for p in project.get('plans') or [] if isinstance(p, dict) and p.get('profile') == 'art-director'), None)
    if not isinstance(approval, dict) or not art or not art.get('mockup') or approval.get('sha256') != art.get('sha256') or approval.get('mockup_sha256'):
        return
    try:
        approval['mockup_sha256'] = art.get('mockup_sha256') or hashlib.sha256(Path(art['mockup']).read_bytes()).hexdigest()
    except OSError:
        return
    approval['mockup'] = art['mockup']
    approval['mockup_pinned'] = 'migration'
    project.setdefault('orchestration_log', []).append(dict(kind='approved_mockup_pinned', mockup=art['mockup'], sha256=approval['mockup_sha256'], at=int(time.time())))


def _guidance_from_ledger(project):
    """An AI resolution applied before task_guidance existed: its diagnosis and report stay with the amended, unfinished task (once)."""
    if 'task_guidance' in project:
        return
    done = {t.get('id') for t in project.get('completed') or [] if isinstance(t, dict)}
    amended = {t['id'] for t in project.get('tasks') or [] if isinstance(t, dict) and (t.get('amended') or {}).get('by') == 'supervisor' and t.get('id') not in done}
    found = {}
    for action in (project.get('supervisor') or {}).get('actions') or []:
        if action.get('action') == 'resolution' and action.get('task') in amended and action.get('diagnosis'):
            found[action['task']] = dict(note='Factory supervisor (AI resolution): ' + action['diagnosis'], resolver_task=action.get('resolver_task'),
                                         report=action.get('report'), at=action.get('at'))
    if found:
        project['task_guidance'] = found
        project.setdefault('orchestration_log', []).append(dict(kind='guidance_from_ledger', tasks=sorted(found), at=int(time.time())))

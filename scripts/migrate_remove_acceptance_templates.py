#!/usr/bin/env python3
"""Save a new revision of every stored workflow template whose stage instructions still carry retired acceptance-criteria wording.

Acceptance criteria were removed from the factory. Stored templates keep their history: this writes one new revision per changed
template through the normal store API (optimistic revision check), replacing only the retired preset text (workflow_templates
.current_text). Running roots keep their pinned definition; card rendering applies the same mapping to them.

    migrate_remove_acceptance_templates.py --settings-db ~/.hermes/state/factory/task-settings.db [--dashboard-source DIR] [--dry-run]
"""
import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--settings-db', required=True)
    parser.add_argument('--dashboard-source', default=str(Path(__file__).resolve().parents[1] / 'runtime/factory-dashboard'))
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    sys.path.insert(0, args.dashboard_source)
    from factory_dashboard.task_settings_store import TaskSettingsStore
    from factory_dashboard.workflow_templates import WorkflowTemplates, current_text

    templates = WorkflowTemplates(TaskSettingsStore(args.settings_db, create=False))
    changed = []
    for listed in templates.list(include_archived=False):
        document = {k: v for k, v in listed.items() if k != 'archived'}
        before = json.dumps(document, sort_keys=True)
        for field in ('prepare', 'implement', 'verify', 'repair'):
            document[field] = dict(document[field], instructions=current_text(document[field].get('instructions', '')))
        document['reviewers'] = [dict(s, instructions=current_text(s.get('instructions', ''))) for s in document['reviewers']]
        if json.dumps(document, sort_keys=True) == before:
            continue
        changed.append(dict(template=document['template_id'], name=document['name'], from_revision=document['revision']))
        if not args.dry_run:
            saved = templates.save({k: v for k, v in document.items() if k != 'revision'}, document['revision'])
            changed[-1]['to_revision'] = asdict(saved)['revision']
    print(json.dumps(dict(dry_run=args.dry_run, changed=changed)))


if __name__ == '__main__':
    main()

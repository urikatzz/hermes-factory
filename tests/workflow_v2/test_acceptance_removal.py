"""Acceptance criteria were removed from the factory: nothing requires, tracks or validates them, and older records still load."""
import unittest

from factory_dashboard import findings
from factory_dashboard.project_migration import migrate_project
from factory_dashboard.workflow_handoffs import legacy_results, normalize_handoff


class FindingTests(unittest.TestCase):
    def test_the_current_and_the_older_shape_read_the_same(self):
        new = findings.parse('code-reviewer:F2|HIGH|src/a.py:10|Score never updates')
        old = findings.parse('code-reviewer:F2|HIGH|AC7a|src/a.py:10|Score never updates')
        self.assertEqual(new, old)
        self.assertEqual((new['source'], new['severity'], new['path']), ('code-reviewer', 'HIGH', 'src/a.py:10'))
        self.assertEqual(findings.file_of('F1|LOW|-|x.py|old'), 'x.py')

    def test_format_never_rejects_a_finding(self):
        out = findings.normalize(['the HUD overlaps the score', {'severity': 'high', 'file': 'Hud.cs', 'problem': 'overlap'}, 'F9|NIT|a|b', ''],
                                 changes_required=True)
        self.assertEqual(out, ['F1|HIGH|-|the HUD overlaps the score', 'F2|HIGH|Hud.cs|overlap', 'F9|NIT|a|b'])
        self.assertEqual(findings.normalize(['free text'])[0].split('|')[1], 'MEDIUM')   # a reader that did not ask for changes: recorded, not blocking
        self.assertTrue(findings.is_blocking('F1|BLOCKER|a|b'))
        self.assertFalse(findings.is_blocking('F1|MEDIUM|a|b'))


class LegacyVerifierTests(unittest.TestCase):
    def test_older_ac_results_keep_their_meaning(self):
        metadata = dict(ac_results={'AC1': 'pass', 'AC2': 'fail', 'AC3': 'unverified:harness', 'AC4': 'unverified:environment'})
        legacy_results(metadata)
        self.assertNotIn('ac_results', metadata)
        self.assertEqual(len(metadata['findings']), 1)
        self.assertIn('AC2 fail', metadata['findings'][0])
        self.assertEqual(metadata['harness_gaps'], ['AC3: no test or probe hook'])
        self.assertTrue(metadata['environment_blocked'])


def run(metadata, kind='implement'):
    stage = dict(kind=kind, profile='developer', root_id='t_1', stage_key='task-code-implement', cycle=0, active_run_id=1)
    base = dict(contract='factory-worker/v2', workflow_contract='factory-workflow/v1', root='t_1', stage_key='task-code-implement', cycle=1,
                verdict='DONE', manifest_sha12='abcdef123456')
    row = dict(id=1, task_id='t_x', profile='developer', claim_lock='l', outcome='completed', metadata={**base, **metadata})
    return normalize_handoff(dict(id='t_x', status='done', current_run_id=1), row, stage)


class HandoffTests(unittest.TestCase):
    def test_a_writer_needs_no_criteria_ids_no_artifacts_and_no_summary_header(self):
        result = run({})
        self.assertTrue(result.valid, result.reason)
        self.assertEqual(result.metadata['artifacts'], [])

    def test_older_criteria_fields_are_accepted_and_ignored(self):
        result = run(dict(ac_ids=['AC7a', 'ac-12', 'whatever'], style_acs=['AC3']))
        self.assertTrue(result.valid, result.reason)
        self.assertNotIn('ac_ids', result.metadata)

    def test_identity_and_the_manifest_digest_are_still_required(self):
        self.assertFalse(run(dict(root='t_2')).valid)
        self.assertIn('manifest', run(dict(manifest_sha12='nope')).reason)


class MigrationTests(unittest.TestCase):
    def stored(self):
        return dict(ac_ids=['AC1', 'AC7a'], uncovered_acs=['AC7a'],
                    tasks=[dict(id='code', title='Wire', owner='developer', dependencies=[], needs={}, acceptance={'AC1': 'Score shows', 'AC7a': 'Studs'})],
                    integration=dict(id='integration', acceptance={'AC1': 'Project PLAN.md: AC1'}),
                    work=dict(task='code', attribution={'AC1': ['code']}), completed=['art'], history=[dict(key='k')], replans=1)

    def test_a_stored_project_loses_only_the_retired_structure(self):
        project = migrate_project(self.stored())
        for key in ('ac_ids', 'uncovered_acs'):
            self.assertNotIn(key, project)
        self.assertEqual(project['tasks'][0]['description'], 'Score shows; Studs')
        self.assertNotIn('acceptance', project['integration'])
        self.assertNotIn('attribution', project['work'])
        self.assertEqual((project['completed'], project['history'], project['replans']), (['art'], [dict(key='k')], 1))   # completed work is untouched
        self.assertEqual([e['kind'] for e in project['orchestration_log']], ['migrated_without_acceptance_criteria'])

    def test_migration_is_idempotent(self):
        once = migrate_project(self.stored())
        snapshot = repr(once)
        self.assertEqual(repr(migrate_project(once)), snapshot)


class QueuedTicketTests(unittest.TestCase):
    def test_a_ticket_queued_with_user_acceptance_keeps_the_words_as_part_of_the_request(self):
        from pathlib import Path
        from types import SimpleNamespace
        from factory_dashboard.workflow_controller import WorkflowController
        task = SimpleNamespace(id='t_1', title='T', body='PROJECT_MODE: new\nUSER_ACCEPTANCE: the snake moves\nREQUEST: Build a snake game')
        context = WorkflowController._context(SimpleNamespace(_projects=Path('/tmp/p')), task)
        self.assertNotIn('USER_ACCEPTANCE', context['root_header'])
        self.assertIn('the snake moves', context['request'])


if __name__ == '__main__':
    unittest.main()

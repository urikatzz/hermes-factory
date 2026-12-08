"""A parked task restored after other tasks changed the project files, the AI guidance that follows a task, and the retry of a
Factory-defect stop after a new Factory deploy. These reproduce the snake run of 2026-12-08 (art-style-bible, board run-t_43b1c3ed)."""
import json
from unittest import mock

from autonomy_fixture import CODE, NEEDS, ProjectHarness
from factory_dashboard import project_supervisor as supervisor
from factory_dashboard.project_controller import ProjectController

CODE2 = dict(id='hud', title='Build the HUD', owner='developer', dependencies=[], needs=NEEDS)
DIAGNOSIS = 'The task asks src/hash.txt to hold the hash of itself; the hasher now leaves a recorded value out, so the value can be written.'
FIRST, OTHER, NEW = 'aaaaaaaaaaaa', 'bbbbbbbbbbbb', 'cccccccccccc'


class MovedTreeTest(ProjectHarness):
    autonomy = True

    def actions(self):
        return [(a['action'], a.get('category')) for a in self.project()['supervisor']['actions']]

    def save(self, project):
        self.conn.execute('UPDATE factory_project_execution SET document=?', (json.dumps(project),)); self.conn.commit()

    def pass_hud(self):
        """The independent task passes while the first one is parked: the project files move on to OTHER."""
        self.board.complete(self.ready('developer'), manifest_sha12=OTHER); self.tick()
        self.board.complete(self.only('verifier'), manifest_sha12=OTHER); self.tick()
        for row in self.board.ready():
            self.board.complete(row, manifest_sha12=OTHER)
        self.tick()

    def finish(self, writer, manifest):
        self.board.complete(self.only(writer), manifest_sha12=manifest); self.tick()
        self.board.complete(self.only('verifier'), manifest_sha12=manifest); self.tick()
        for row in self.board.ready():
            self.board.complete(row, manifest_sha12=manifest)
        self.tick()

    def test_a_task_parked_after_its_writer_finished_rewrites_on_the_current_files(self):
        self.plan([CODE, CODE2])
        self.board.complete(self.only('developer'), manifest_sha12=FIRST); self.tick()
        verify = self.only('verifier')
        self.board.give_up(verify, 'pid 9 exited with code 1: worker crashed')
        self.tick()
        self.assertEqual(self.project()['parked']['code']['work']['step'], 'verifying')
        self.pass_hud()   # nothing else can run: the supervisor brings the parked task back
        project = self.project()
        self.assertEqual(project['active_task'], 'code')
        self.assertEqual(self.phase(), 'project')
        developer = self.only('developer')   # its writer runs again on the files as they are now, not its old evidence
        self.assertEqual((developer['stage_key'], developer['evidence_retry']), ('task-code-implement', 1))
        body = self.board.cards[developer['task_id']]['body']
        self.assertIn('BASELINE ' + OTHER, body)
        self.assertNotIn('continues from the files the superseded attempt left', body)
        rewrite = [e for e in project['orchestration_log'] if e['kind'] == 'task_rewrite_on_moved_tree']
        self.assertEqual(rewrite[0]['stage'], 'task-code-implement:0')
        self.assertIn('task-code-verify:0', rewrite[0]['superseded'])
        self.finish('developer', NEW)
        done = {t['id']: t for t in self.project()['completed']}
        self.assertEqual(done['code']['manifest'], NEW)   # accepted only on evidence about the files it was judged on
        verifies = self.conn.execute("SELECT evidence_retry FROM factory_workflow_stages WHERE stage_key='task-code-verify' ORDER BY evidence_retry").fetchall()
        self.assertEqual([r[0] for r in verifies], [0, 1])   # the stale verification was superseded, not reused

    def test_a_parked_repair_runs_again_on_the_current_files_after_an_ai_amendment(self):
        self.plan([CODE, CODE2])
        self.board.complete(self.only('developer'), manifest_sha12=FIRST); self.tick()
        self.board.complete(self.only('verifier'), manifest_sha12=FIRST, verdict='FAIL', findings=['F1|HIGH|src/hash.txt|src/hash.txt does not hold its own hash']); self.tick()
        self.board.complete(self.only('fixer'), manifest_sha12=FIRST, verdict='BLOCKED', blocked_reason='Specification conflict: a file cannot hold its own hash',
                            plan_defect='self-referential hash')
        self.tick()
        self.assertEqual(self.project()['parked']['code']['work']['step'], 'repairing')
        self.pass_hud()
        resolver = self.only('architect')
        self.attach_json(resolver, 'resolution.json', dict(
            schema='factory-resolution/v1', diagnosis=DIAGNOSIS, decision='amend_task', task='code', escalate=0,
            note_to_worker='Compute the hash after the final edit and write only the 64 hex characters into src/hash.txt.',
            amend=dict(description='Build the code; src/hash.txt records the content hash of src/, which the hasher computes without the recorded value.')))
        self.tick()
        self.assertEqual(self.phase(), 'project')
        self.assertNotIn('project-resolve-1', self.project().get('escalations', {}))   # the resolver's stronger model ended with it
        fixer = self.only('fixer')   # the repair runs again; the stale evidence of cycle 0 is never judged again
        self.assertEqual((fixer['stage_key'], fixer['cycle'], fixer['evidence_retry']), ('task-code-repair-fixer', 1, 1))
        body = self.board.cards[fixer['task_id']]['body']
        self.assertIn('BASELINE ' + OTHER, body)
        self.assertIn('factory_guidance', body)
        self.assertIn('only the 64 hex characters', body)
        project = self.project()
        project['supervisor_note'] = 'Factory supervisor: a later retry of something else'   # a later note never replaces the task's guidance
        self.save(project)
        self.assertIn('only the 64 hex characters', json.dumps(self.project()['task_guidance']))
        self.finish('fixer', NEW)
        project = self.project()
        self.assertIn('code', {t['id'] for t in project['completed']})
        self.assertNotIn('code', project.get('task_guidance', {}))   # guidance ends when the task passes

    def test_guidance_of_a_resolution_applied_before_it_was_kept_is_recovered_from_the_ledger(self):
        from factory_dashboard.project_migration import migrate_project
        project = dict(tasks=[dict(CODE, amended=dict(by='supervisor')), dict(CODE2, amended=dict(by='supervisor'))], completed=[dict(id='hud')],
                       supervisor=dict(actions=[dict(action='resolution', task='code', diagnosis=DIAGNOSIS, report='/x/RESOLUTION.md', resolver_task='t_r', at=1),
                                                dict(action='resolution', task='hud', diagnosis=DIAGNOSIS, report=None, at=2)]))
        migrate_project(project)
        self.assertEqual(list(project['task_guidance']), ['code'])   # a passed task needs none
        self.assertEqual(project['task_guidance']['code']['report'], '/x/RESOLUTION.md')
        self.assertIn(DIAGNOSIS, project['task_guidance']['code']['note'])
        project['task_guidance'].clear()
        project['escalations'] = {'project-resolve-1': dict(level=2, task=None), 'task-code-implement': dict(level=1, task='code')}
        migrate_project(project)
        self.assertEqual(project['task_guidance'], {})   # once only: a guidance that ended is not brought back
        self.assertEqual(list(project['escalations']), ['task-code-implement'])   # a finished resolver's stronger model is gone

    def test_stale_writer_evidence_is_a_factory_defect(self):
        self.assertEqual(supervisor.classify('Captured writer evidence is no longer valid | Unfinished because of it: hud'), 'controller')


class DeployRetryTest(ProjectHarness):
    """A stop caused by a Factory defect needs a fixed Factory, not the owner: after the next deploy the run tries again by itself, once."""
    autonomy = True

    def actions(self):
        return [(a['action'], a.get('category')) for a in self.project()['supervisor']['actions']]

    def wants_revisit(self):
        return ProjectController(self.controller).wants_revisit(self.conn, self.state.read_root(self.conn, self.root))

    def stop_on_a_factory_defect(self):
        self.plan([CODE])
        self.board.complete(self.only('developer'), manifest_sha12=FIRST); self.tick()
        project = json.loads(self.conn.execute('SELECT document FROM factory_project_execution').fetchone()[0])
        project['work']['manifest'] = OTHER   # an inconsistent record, as the old rebase left it
        self.conn.execute('UPDATE factory_project_execution SET document=?', (json.dumps(project),)); self.conn.commit()
        for row in self.board.ready():
            self.board.complete(row, manifest_sha12=FIRST)
        self.tick()

    def test_a_factory_defect_waits_for_a_fix_and_is_retried_once_after_a_new_deploy(self):
        with mock.patch.object(supervisor, 'FACTORY_DEPLOY', 'deploy-1'):
            self.stop_on_a_factory_defect()
            project = self.project()
            self.assertIn('Captured writer evidence is no longer valid', project['terminal']['reason'])
            self.assertEqual(project['terminal']['factory'], 'deploy-1')
            self.assertEqual(self.actions(), [('human', 'controller')])   # no fix yet: retrying would repeat it
            brief = project['supervisor']['brief']
            self.assertEqual((brief['category'], brief['factory']), ('controller', 'deploy-1'))
            self.assertIn('tries again by itself', brief['recommendation'])
            self.assertFalse(self.wants_revisit())   # nothing new: not revisited
        with mock.patch.object(supervisor, 'FACTORY_DEPLOY', 'deploy-2'):
            project = self.project()
            project['work']['manifest'] = FIRST   # what the fix in deploy-2 does for this record
            self.conn.execute('UPDATE factory_project_execution SET document=?', (json.dumps(project),)); self.conn.commit()
            self.controller.revisit(self.conn, self.root)
            self.assertEqual(self.phase(), 'project')
            self.assertEqual(self.actions(), [('human', 'controller'), ('factory_update', 'controller'), ('retry', 'controller')])
            self.assertEqual(self.state.read_root(self.conn, self.root)['reason'], '')   # the run no longer reads "Needs you" once it is back at work
            self.only('verifier')

    def test_after_a_new_deploy_a_repeat_of_the_defect_goes_back_to_the_owner_once(self):
        with mock.patch.object(supervisor, 'FACTORY_DEPLOY', 'deploy-1'):
            self.stop_on_a_factory_defect()
        with mock.patch.object(supervisor, 'FACTORY_DEPLOY', 'deploy-2'):
            self.controller.revisit(self.conn, self.root)   # the fix did not cover it: the same stop comes back
            self.assertIn(self.phase(), ('blocked', 'human_review'))
            self.assertEqual([a for a, _ in self.actions()], ['human', 'factory_update', 'retry', 'human'])
            self.assertEqual(self.project()['supervisor']['brief']['factory'], 'deploy-2')
            self.assertFalse(self.wants_revisit())   # no further attempts until another deploy

    def test_a_decision_for_the_owner_is_never_retried_after_a_deploy(self):
        with mock.patch.object(supervisor, 'FACTORY_DEPLOY', 'deploy-1'):
            self.plan([CODE])
            self.board.complete(self.only('developer'), verdict='BLOCKED', blocked_reason='The task asks src/hash.txt to hold its own hash', plan_defect='self-reference')
            self.tick()
            self.attach_json(self.only('architect'), 'resolution.json', dict(
                schema='factory-resolution/v1', diagnosis=DIAGNOSIS, decision='escalate_to_human',
                human=dict(question='Should the integrity hash stay part of this game?', context='The plan asks a file to hold a hash of itself.',
                           options=[dict(label='Move the hash', consequence='It lives in .factory/'), dict(label='Drop the hash', consequence='No check')],
                           recommendation='Move the hash.')))
            self.tick()
        with mock.patch.object(supervisor, 'FACTORY_DEPLOY', 'deploy-2'):
            self.assertFalse(self.wants_revisit())

    def test_a_factory_defect_found_by_the_ai_resolution_waits_for_a_fix_and_reruns_the_stage_after_a_deploy(self):
        # snake, 2026-12-08: the resolver diagnosed a controller defect but could only escalate, and an escalation is never retried, so the
        # run stayed stopped after the fix was deployed until someone resumed it by hand.
        with mock.patch.object(supervisor, 'FACTORY_DEPLOY', 'deploy-1'):
            self.plan([CODE])
            self.board.complete(self.only('developer'), verdict='BLOCKED', blocked_reason='The task asks src/hash.txt to hold its own hash', plan_defect='self-reference')
            self.tick()
            resolver = self.only('architect')
            self.assertIn('factory_defect', self.board.cards[resolver['task_id']]['body'])
            self.attach_json(resolver, 'resolution.json', dict(
                schema='factory-resolution/v1', diagnosis=DIAGNOSIS, decision='factory_defect',
                defect=dict(where='project_controller.py replan check', fix='Compare passed tasks without the amendment record.',
                            what="The check compares the stored task with the Factory's own amendment record, which no plan can carry.")))
            self.tick()
            self.assertIn(self.phase(), ('blocked', 'human_review'))
            project = self.project()
            brief = project['supervisor']['brief']
            self.assertEqual((brief['category'], brief['factory'], brief['defect']['where']), ('controller', 'deploy-1', 'project_controller.py replan check'))
            self.assertNotIn('ai_decision', brief)
            self.assertIn('tries again by itself', brief['recommendation'])
            self.assertEqual(self.actions()[-1], ('human', 'controller'))
            self.assertTrue(project['supervisor']['actions'][-1]['problem'].startswith('Factory defect (AI resolution): The check compares'))
            self.assertFalse(self.wants_revisit())   # no fix yet: retrying would repeat it
        with mock.patch.object(supervisor, 'FACTORY_DEPLOY', 'deploy-2'):
            self.assertTrue(self.wants_revisit())
            self.controller.revisit(self.conn, self.root)
            self.assertEqual(self.phase(), 'project')
            self.assertEqual([a for a in self.actions()][-2:], [('factory_update', 'controller'), ('retry', 'controller')])
            self.only('developer')   # the stopped stage runs again on the fixed Factory

    def test_a_factory_defect_decision_without_its_details_is_sent_back(self):
        with mock.patch.object(supervisor, 'FACTORY_DEPLOY', 'deploy-1'):
            self.plan([CODE])
            self.board.complete(self.only('developer'), verdict='BLOCKED', blocked_reason='The task asks src/hash.txt to hold its own hash', plan_defect='self-reference')
            self.tick()
            self.attach_json(self.only('architect'), 'resolution.json', dict(schema='factory-resolution/v1', diagnosis=DIAGNOSIS, decision='factory_defect',
                                                                              defect=dict(where='x', what='short', fix='')))
            self.tick()
            body = self.board.cards[self.only('architect')['task_id']]['body']
            self.assertIn('defect.what', body)

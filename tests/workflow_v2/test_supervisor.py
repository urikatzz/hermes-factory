"""Autonomous recovery: the Factory recovers stops itself, within bounds, and asks a human only for what needs one."""
import json
import unittest

from autonomy_fixture import CODE, NEEDS, ProjectHarness
from factory_dashboard import project_supervisor as supervisor
from factory_dashboard.model_policy import ConfigurationError
from factory_dashboard.project_controller import ProjectController

CODE2 = dict(id='hud', title='Build the HUD', owner='developer', dependencies=[], needs=NEEDS)
DIAGNOSIS = 'The task requires src/hash.txt to contain the hash of itself, which no file can; the hash belongs outside the files it covers.'


class SupervisorTest(ProjectHarness):
    autonomy = True

    def actions(self):
        return [(a['action'], a.get('category')) for a in self.project()['supervisor']['actions']]

    def save(self, project):
        self.conn.execute('UPDATE factory_project_execution SET document=?', (json.dumps(project),)); self.conn.commit()

    # --- deterministic recovery ---------------------------------------------------------------------------------------------
    def test_a_crashed_worker_is_retried_without_a_human_and_without_spending_handoff_retries(self):
        self.plan([CODE])
        first = self.only('developer')
        self.board.give_up(first, "pid 123 exited with code 1 Worker's last output: 'segmentation fault'")
        self.tick()
        second = self.only('developer')
        self.assertNotEqual(second['task_id'], first['task_id'])
        self.assertEqual(second['evidence_retry'], 1)
        project = self.project()
        self.assertEqual(self.phase(), 'project')
        self.assertFalse(project.get('handoff_retries'))
        self.assertEqual(self.actions(), [('retry', 'infrastructure')])
        self.assertIn('outside the work itself', self.board.cards[second['task_id']]['body'])
        self.assertTrue(any(e['kind'] == 'worker_infrastructure_failure' for e in project['orchestration_log']))

    def test_a_crash_that_keeps_happening_goes_to_a_human_with_a_brief_after_two_retries(self):
        self.plan([CODE])
        for _ in range(3):
            self.board.give_up(self.only('developer'), 'pid 9 exited with code 1: worker crashed')
            self.tick()
        self.assertEqual(self.phase(), 'blocked')
        self.assertEqual(self.actions(), [('retry', 'infrastructure'), ('retry', 'infrastructure'), ('human', 'infrastructure')])
        brief = self.project()['supervisor']['brief']
        self.assertEqual(brief['category'], 'infrastructure')
        self.assertEqual([t['action'] for t in brief['tried']], ['retry', 'retry'])
        self.assertTrue(brief['options'] and brief['recommendation'])
        self.assertTrue(self.state.read_root(self.conn, self.root)['reason'].startswith('Needs you ('))

    def test_a_rate_limited_worker_waits_and_then_resumes_without_a_human(self):
        self.plan([CODE])
        self.board.give_up(self.only('developer'), 'pid 9 exited on a terminal provider error (exit 78): HTTP 429: The usage limit has been reached')
        self.tick()
        self.assertEqual(self.phase(), 'blocked')
        project = self.project()
        self.assertIn('waiting', project['supervisor'])
        self.assertNotIn('brief', project['supervisor'])
        self.assertTrue(self.state.read_root(self.conn, self.root)['reason'].startswith('Waiting, no action needed'))
        self.controller.revisit(self.conn, self.root)          # not due yet: nothing happens
        self.assertEqual(self.board.ready(), [])
        project['supervisor']['waiting']['retry_after'] = 1
        project['terminal']['at'] = 1
        self.save(project)
        self.controller.revisit(self.conn, self.root)
        self.only('developer')
        self.assertEqual(self.actions()[-1], ('retry', 'rate_limit'))

    def test_a_worker_that_repeats_a_malformed_handoff_is_moved_to_a_stronger_model(self):
        self.plan([CODE])
        for _ in range(4):
            row = self.only('developer')
            self.board.complete(row, contract='factory-worker/v1')
            self.tick()
            if self.project().get('escalations'):
                break
        project = self.project()
        self.assertEqual(project['escalations']['task-code-implement']['level'], 1)
        self.assertEqual(self.actions()[-1], ('escalate', 'worker_quality'))
        self.assertEqual(self.phase(), 'project')
        self.only('developer')

    def test_the_repair_limit_grants_one_more_repair_on_a_stronger_model(self):
        self.plan([CODE])
        self.board.complete(self.only('developer')); self.tick()
        fixers = verifiers = 0
        for _ in range(8):
            ready = [r['profile'] for r in self.board.ready()]
            if ready == ['verifier']:
                verifiers += 1
                self.board.complete(self.only('verifier'), verdict='FAIL', findings=['F1|HIGH|src/game.js|the score never increases']); self.tick()
            elif ready == ['fixer']:
                fixers += 1
                if fixers == 3:
                    break
                self.board.complete(self.only('fixer')); self.tick()
            else:
                break
        self.assertEqual(fixers, 3)   # the third repair exists only because the supervisor granted it
        self.assertEqual(verifiers, 3)   # the grant re-judged the last verification; it never ran the verifier again for nothing
        project = self.project()
        self.assertEqual(project['work']['extra_repairs'], 1)
        self.assertEqual(project['escalations']['task-code-repair-fixer']['level'], 1)
        self.assertEqual(self.actions(), [('extra_repairs', 'repair_limit')])

    def test_a_passed_task_drops_its_escalations(self):
        self.plan([CODE, CODE2])
        project = self.project()
        project['escalations'] = {'task-code-implement': dict(level=1, task='code'), 'task-hud-implement': dict(level=1, task='hud')}
        self.save(project)
        self.pass_task('developer')
        self.assertEqual(list(self.project()['escalations']), ['task-hud-implement'])

    # --- AI resolution ------------------------------------------------------------------------------------------------------
    def blocked_on_a_plan_defect(self):
        self.plan([CODE])
        self.board.complete(self.only('developer'), verdict='BLOCKED', blocked_reason='The task asks src/hash.txt to contain the hash of itself',
                            plan_defect='self-referential hash requirement')
        self.tick()
        resolver = self.only('architect')
        self.assertEqual(resolver['stage_key'], 'project-resolve-1')
        return resolver

    def test_a_blocked_task_is_resolved_by_an_ai_decision_that_amends_it(self):
        resolver = self.blocked_on_a_plan_defect()
        body = self.board.cards[resolver['task_id']]['body']
        self.assertIn('"recovery"', body)
        self.assertIn('self-referential hash requirement', body)
        self.assertEqual(self.project()['escalations']['project-resolve-1']['level'], 2)
        self.assertNotIn('PROJECT_HISTORY', body)   # the dossier carries the relevant evidence; the retro card keeps the whole history
        self.attach_json(resolver, 'resolution.json', dict(
            schema='factory-resolution/v1', diagnosis=DIAGNOSIS, decision='amend_task', task='code', escalate=1,
            note_to_worker='Record the hash in .factory/hash.txt; never write it into a file it covers.',
            amend=dict(description='Build the code and record the content hash of src/ in .factory/hash.txt, outside the hashed files.')))
        self.tick()
        developer = self.only('developer')
        project = self.project()
        self.assertIn('.factory/hash.txt', project['tasks'][0]['description'])
        self.assertEqual(project['tasks'][0]['amended']['by'], 'supervisor')
        self.assertEqual(project['amendments'][0]['previous']['description'], '')
        body = self.board.cards[developer['task_id']]['body']
        self.assertIn('.factory/hash.txt', body)
        self.assertIn('amended by the Factory', body)
        self.assertEqual(project['escalations']['task-code-implement']['level'], 1)
        self.assertEqual(self.phase(), 'project')
        self.assertEqual(self.actions(), [('resolve', 'judgment'), ('resolution', 'judgment')])

    def test_an_unusable_resolution_is_corrected_once_and_then_handed_to_a_human(self):
        resolver = self.blocked_on_a_plan_defect()
        self.attach_json(resolver, 'resolution.json', dict(schema='factory-resolution/v1', decision='retry'))
        self.tick()
        again = self.only('architect')
        self.assertEqual(again['evidence_retry'], 1)
        self.assertIn('resolution.json rejected', self.board.cards[again['task_id']]['body'])
        self.attach_json(again, 'resolution.json', dict(schema='factory-resolution/v1', decision='retry'))
        self.tick()
        self.assertEqual(self.phase(), 'blocked')
        project = self.project()
        self.assertIn('The automatic resolution failed', project['terminal']['reason'])
        self.assertEqual(project['supervisor']['brief']['category'], 'judgment')
        self.assertEqual(self.board.ready(), [])

    def test_a_resolution_that_asks_the_owner_produces_a_decision_brief(self):
        resolver = self.blocked_on_a_plan_defect()
        self.attach_json(resolver, 'resolution.json', dict(
            schema='factory-resolution/v1', diagnosis=DIAGNOSIS, decision='escalate_to_human',
            human=dict(question='Should the integrity hash stay part of this game?', context='The plan asks a file to hold a hash of itself, which cannot exist.',
                       options=[dict(label='Move the hash', consequence='The hash lives in .factory/ and keeps protecting src/'),
                                dict(label='Drop the hash', consequence='No integrity check for src/')],
                       recommendation='Move the hash: it keeps the check and removes the contradiction.')))
        self.tick()
        self.assertEqual(self.phase(), 'blocked')
        brief = self.project()['supervisor']['brief']
        self.assertEqual(brief['question'], 'Should the integrity hash stay part of this game?')
        self.assertEqual([c['label'] for c in brief['choices']], ['Move the hash', 'Drop the hash'])
        self.assertTrue(brief['recommendation'].startswith('Move the hash'))
        self.assertEqual(self.board.ready(), [])

    def test_a_resolution_may_not_change_a_tasks_owner_or_skip_its_work(self):
        resolver = self.blocked_on_a_plan_defect()
        self.attach_json(resolver, 'resolution.json', dict(schema='factory-resolution/v1', diagnosis=DIAGNOSIS, decision='amend_task', task='code',
                                                           note_to_worker='The artist should do it instead of the developer.',
                                                           amend=dict(description='x' * 50, owner='artist')))
        self.tick()
        body = self.board.cards[self.only('architect')['task_id']]['body']
        self.assertIn('amend', body.split('previous_handoff_rejected', 1)[1][:400])
        self.assertIn('may change only', body)
        self.assertNotIn('Create PLAN.md with your plan', body)
        self.assertNotIn('.factory/include.txt', body)
        self.assertEqual(self.project()['tasks'][0]['owner'], 'developer')

    def test_security_and_art_findings_are_never_dismissed_automatically(self):
        controller = ProjectController(self.controller)
        project = dict(tasks=[CODE], completed=[], history=[dict(task='code', blocking=['security-reviewer:F1|HIGH|src/a.js|eval of user input'])])
        with self.assertRaisesRegex(ConfigurationError, 'never dismissed automatically'):
            controller._check_dismissals(project, 'code', [dict(finding='security-reviewer:F1', path='src/a.js', claim=['eval'], reason='it is fine really',
                                                                evidence=[dict(kind='file', ref='src/a.js', summary='looked at it')])], dict(project_dir=self.temp.name))

    # --- stalls, revisits and the off switch --------------------------------------------------------------------------------
    def test_a_parked_task_is_recovered_when_nothing_else_can_run(self):
        self.plan([CODE, CODE2])
        self.board.give_up(self.only('developer'), 'pid 9 exited with code 1: worker crashed')
        self.tick()
        self.assertIn('code', self.project()['parked'])   # the crash parked it; the independent task goes on
        self.pass_task('developer')
        project = self.project()
        self.assertNotIn('parked', project)
        self.assertEqual(project['active_task'], 'code')
        self.only('developer')
        self.assertEqual(self.actions(), [('retry', 'infrastructure')])

    def test_a_stall_whose_diagnosis_failed_names_the_parked_task_and_offers_to_bring_it_back(self):
        self.plan([CODE, CODE2])
        self.board.complete(self.only('developer'), verdict='BLOCKED', blocked_reason='The task asks for a file that hashes itself', plan_defect='self-reference')
        self.tick()   # parked: the independent task goes on
        self.pass_task('developer')
        resolver = self.only('architect')   # nothing else can run: the parked task is diagnosed
        self.attach_json(resolver, 'resolution.json', dict(schema='factory-resolution/v1', decision='retry'))
        self.tick()
        again = self.only('architect')
        self.attach_json(again, 'resolution.json', dict(schema='factory-resolution/v1', decision='retry'))
        self.tick()
        brief = self.project()['supervisor']['brief']
        self.assertEqual((brief['category'], brief['task']), ('stall', 'code'))
        self.assertEqual([o['action'] for o in brief['options']], ['resume_task', 'reevaluate'])

    def test_creative_and_factory_defects_always_go_to_a_human(self):
        self.assertEqual(supervisor.classify('Approved references changed during the run. A human must re-approve them'), 'human')
        self.assertEqual(supervisor.classify('Project transition limit exceeded'), 'controller')
        self.assertEqual(supervisor.classify('Repair limit reached for task code after 2 product repair(s)'), 'repair_limit')
        self.assertEqual(supervisor.classify('Stage blocked: needs a decision'), 'judgment')


class ControlViewTest(ProjectHarness):
    """What the owner sees on the runs page: whether the Factory handles it, or what it needs from them."""
    autonomy = True

    def view(self):
        return supervisor.control_view(self.project(), self.phase())

    def summary(self):
        from types import SimpleNamespace
        from factory_dashboard.run_boards import RunBoards
        board = SimpleNamespace(db_path=self.board.directory / 'board.db', status='active', meta={}, public=lambda: dict(board_id='run-x', status='active'))
        return RunBoards.summary(SimpleNamespace(), board)

    def test_a_crash_the_factory_retried_needs_nothing_from_the_owner(self):
        self.plan([CODE])
        self.board.give_up(self.only('developer'), 'pid 9 exited with code 1: worker crashed')
        self.tick()
        view = self.view()
        self.assertEqual((view['state'], view['needs_you']), ('working', False))
        self.assertTrue(view['now'].startswith('Building "Build code"'))
        self.assertEqual(view['counts']['automatic'], 1)
        self.assertEqual(view['recent'][0]['words'], 'Ran the stopped stage again')

    def test_a_provider_limit_is_waiting_not_a_repair(self):
        self.plan([CODE])
        self.board.give_up(self.only('developer'), 'HTTP 429: The usage limit has been reached')
        self.tick()
        view = self.view()
        self.assertEqual((view['state'], view['needs_you']), ('waiting', False))
        summary = self.summary()
        self.assertFalse(summary['needs_intervention'])
        self.assertEqual(summary['factory']['state'], 'waiting')

    def test_a_card_held_by_a_quota_wall_reads_waiting_not_working(self):
        # snake run, 2026-12-08: Hermes requeued a verifier at a provider's quota wall eight times from 02:43 to 05:41 while the page read "Running".
        self.plan([CODE])
        card = self.only('developer')
        for at in (1000, 2500, 4000):
            self.conn.execute('INSERT INTO task_runs(task_id,profile,outcome,error,ended_at) VALUES(?,?,?,?,?)',
                              (card['task_id'], 'developer', 'rate_limited', 'exited rate-limited (quota wall)', at))
        self.conn.commit()
        summary = self.summary()
        wait = summary['quota_wait']
        self.assertEqual((wait['tries'], wait['since'], wait['next_try'], wait['retrying']), (3, 1000, 5500, False))
        self.assertEqual((summary['factory']['state'], summary['factory']['needs_you'], summary['needs_intervention']), ('waiting', False, False))
        self.assertIn('usage limit', summary['factory']['now'])
        self.conn.execute('INSERT INTO task_runs(task_id,profile) VALUES(?,?)', (card['task_id'], 'developer')); self.conn.commit()
        self.assertTrue(self.summary()['quota_wait']['retrying'])          # trying again now: no next-try estimate
        self.conn.execute("UPDATE task_runs SET outcome='completed',ended_at=5600 WHERE outcome IS NULL"); self.conn.commit()
        summary = self.summary()
        self.assertNotIn('quota_wait', summary)                             # an attempt got through: back to working
        self.assertEqual(summary['factory']['state'], 'working')

    def test_a_diagnosis_in_progress_is_shown_as_recovering(self):
        self.plan([CODE])
        self.board.complete(self.only('developer'), verdict='BLOCKED', blocked_reason='The task contradicts itself', plan_defect='self-referential requirement')
        self.tick()
        view = self.view()
        self.assertEqual((view['state'], view['recovering']['task'], view['needs_you']), ('recovering', 'code', False))
        self.assertEqual([e['stage'] for e in view['escalations']], ['project-resolve-1'])

    def test_a_hand_over_shows_the_brief_and_needs_the_owner(self):
        self.plan([CODE])
        for _ in range(3):
            self.board.give_up(self.only('developer'), 'pid 9 exited with code 1: worker crashed')
            self.tick()
        view = self.view()
        self.assertEqual((view['state'], view['needs_you']), ('needs_you', True))
        self.assertEqual(view['brief']['category'], 'infrastructure')
        self.assertEqual(view['counts'], dict(automatic=2, handed_to_you=1, diagnoses=0, amendments=0))
        summary = self.summary()
        self.assertTrue(summary['needs_intervention'])
        self.assertTrue(summary['factory']['needs_you'])


class RevisitTest(ProjectHarness):
    autonomy = None

    def test_a_run_stopped_before_autonomy_was_on_is_revisited_once(self):
        self.plan([CODE])
        self.board.give_up(self.only('developer'), 'pid 9 exited with code 1: worker crashed')
        self.tick()
        self.assertEqual(self.phase(), 'blocked')
        self.assertNotIn('supervisor', self.project())
        self.controller.autonomy = True
        self.controller.revisit(self.conn, self.root)
        self.only('developer')
        self.assertEqual(self.phase(), 'project')


    def test_an_archived_stopped_root_is_history_and_never_revisited(self):
        self.plan([CODE])
        self.board.give_up(self.only('developer'), 'pid 9 exited with code 1: worker crashed')
        self.tick()
        self.assertEqual(self.state.stopped_roots(self.conn), [self.root])
        self.conn.execute("UPDATE tasks SET status='archived' WHERE id=?", (self.root,)); self.conn.commit()
        self.assertEqual(self.state.stopped_roots(self.conn), [])


if __name__ == '__main__':
    unittest.main()

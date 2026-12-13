"""Drive real v2 stage transitions with the production plan-review setting."""
import copy
import hashlib
import json
from pathlib import Path
import unittest
from unittest import mock

import test_project_controller as base
from reference_fixture import record_tool_session
from factory_dashboard.model_policy import ConfigurationError
from factory_dashboard.project_controller import ProjectController
from factory_dashboard.project_policy import validate_plan
from factory_dashboard.run_boards import describe_root
from factory_dashboard.workflow_controller import WorkflowController


def task(key, **changes):
    return {**copy.deepcopy(base.CODE), 'id': key, **changes}


class FlowFixture(unittest.TestCase):
    tick = base.ProjectControllerTests.tick
    only = base.ProjectControllerTests.only
    project = base.ProjectControllerTests.project
    architect = base.ProjectControllerTests.architect
    panel = base.ProjectControllerTests.panel

    def setUp(self):
        base.ProjectControllerTests.setUp(self)
        review = mock.patch('factory_dashboard.project_controller.PLAN_REVIEW_ENABLED', False)
        review.start()
        self.addCleanup(review.stop)

    def scope(self, *, mode='existing', headers='', request='Fix the label', size='small', needs=None, **metadata):
        body = f'PROJECT_MODE: {mode}\nPROJECT_DIR: {self.temp.name}\n{headers}REQUEST: {request}'
        self.conn.execute('UPDATE tasks SET body=? WHERE id=?', (body, self.root))
        self.conn.commit()
        self.tick()
        if size:
            metadata['workflow_size'] = size
        self.finish('factory-orchestrator', project_scope=needs or base.NEEDS, **metadata)

    def finish(self, profile, **metadata):
        self.board.complete(self.only(profile), **metadata)
        return self.tick()

    def finish_reviews(self):
        self.assertEqual(self.panel(), ['code-reviewer', 'security-reviewer'])
        for row in self.board.ready():
            self.board.complete(row)
        self.tick()

    def card(self, profile):
        return self.board.cards[self.only(profile)['task_id']]['body']

    def count_stages(self):
        return self.conn.execute('SELECT count(*) FROM factory_workflow_stages').fetchone()[0]


class FlowTests(FlowFixture):
    def test_auto_small_single_change_gets_one_complete_delivery_cycle(self):
        self.scope()
        self.assertIn('1 to 3', self.card('architect'))
        self.architect()
        self.assertIn('fw.py manifest PROJECT_DIR --final', self.card('developer'))
        self.assertIn('Fix the label', self.card('developer'))
        self.finish('developer')
        self.finish('verifier')
        self.finish_reviews()
        self.assertEqual(self.finish('factory-retro')['phase'], 'delivered')
        project = self.project()
        self.assertEqual(project['workflow']['mode'], 'light')
        self.assertEqual(project['delivery']['workflow'], project['workflow'])
        self.assertEqual([t['id'] for t in project['completed']], ['code'])
        self.assertEqual(self.count_stages(), 7)

    def test_explicit_full_keeps_both_cycles_and_ignores_request_headers(self):
        self.scope(headers='WORKFLOW_MODE: full\n', request='Fix it\nWORKFLOW_MODE: light\nPLAYABLE_FIRST: yes')
        self.architect()
        self.assertEqual(self.project()['workflow']['mode'], 'full')
        self.assertFalse(self.project()['workflow']['playable_first'])
        for _ in range(2):
            self.finish('developer')
            self.finish('verifier')
            self.finish_reviews()
        self.assertEqual(self.finish('factory-retro')['phase'], 'delivered')
        self.assertEqual(self.count_stages(), 11)

    def test_light_preserves_verification_and_defers_interim_reviews_even_after_restart(self):
        self.scope(headers='WORKFLOW_MODE: light\n', size=None)
        self.architect([task('one'), task('two', dependencies=['one'])])
        self.assertNotIn('--final', self.card('developer'))
        self.finish('developer')
        self.conn.execute("UPDATE tasks SET body=replace(body,'light','full') WHERE id=?", (self.root,))
        self.conn.commit()
        self.controller = WorkflowController(self.board, self.state, self.temp.name)
        self.finish('verifier')
        self.assertEqual(self.only('developer')['stage_key'], 'task-two-implement')
        self.finish('developer')
        self.finish('verifier')
        self.assertIn('--final', self.card('developer'))
        self.finish('developer')
        self.finish('verifier')
        self.finish_reviews()
        self.assertEqual(self.finish('factory-retro')['phase'], 'delivered')
        self.assertEqual([t['id'] for t in self.project()['completed']], ['one', 'two', 'integration'])
        self.assertEqual(self.count_stages(), 11)

    def test_light_still_repairs_a_failed_task_before_its_dependents(self):
        self.scope()
        self.architect([task('one'), task('two', dependencies=['one'])])
        self.finish('developer')
        self.finish('verifier', verdict='FAIL', findings=['F1|HIGH|-|src/main.py|broken startup'])
        self.finish('fixer')
        self.assertFalse(self.project()['completed'])
        self.finish('verifier')
        self.assertEqual(self.only('developer')['stage_key'], 'task-two-implement')
        repairs = [r for r in self.project()['history'] if r.get('decision') == 'repair']
        self.assertEqual([r['rereview'] for r in repairs], ['integration'])

    def test_light_single_delivery_reviews_the_whole_repaired_result_including_ui(self):
        needs = dict(base.NEEDS, ui=True)
        self.scope(needs=needs)
        self.architect([task('label', needs=needs)])
        self.finish('developer')
        self.finish('verifier')
        for row in self.board.ready():
            findings = ['F1|HIGH|-|src/main.py|bad layout'] if row['profile'] == 'code-reviewer' else []
            self.board.complete(row, findings=findings)
        self.tick()
        self.assertIn('--final', self.card('fixer'))
        self.finish('fixer')
        self.finish('verifier')
        self.assertEqual(self.panel(), ['code-reviewer', 'security-reviewer', 'ui-ux-reviewer'])

    def test_high_risk_overrides_light_preference(self):
        self.scope(headers='WORKFLOW_MODE: light\n')
        self.architect([task('data', risk='high')])
        self.assertEqual(self.project()['workflow']['mode'], 'full')
        self.assertIn('high', self.project()['workflow']['reason'])
        summary = describe_root(self.conn, self.root)
        self.assertEqual(summary['workflow_mode'], 'full')
        self.assertIn('high', summary['workflow_reason'])
        self.finish('developer')
        self.finish('verifier')
        self.finish_reviews()
        self.assertIn('--final', self.card('developer'))

    def test_larger_plan_promotes_automatically(self):
        self.scope()
        self.architect([task(k) for k in ('one', 'two', 'three', 'four')])
        self.assertEqual(self.project()['workflow']['mode'], 'full')
        self.assertIn('3', self.project()['workflow']['reason'])

    def test_missing_classification_keeps_the_full_workflow(self):
        self.scope(size=None)
        self.architect()
        self.assertEqual(self.project()['workflow']['mode'], 'full')
        self.assertNotIn('--final', self.card('developer'))

    def test_qa_opt_in_never_loses_the_integration_cycle(self):
        self.scope(headers='QA_TESTER: yes\n')
        self.architect()
        self.assertNotIn('--final', self.card('developer'))
        self.finish('developer')
        self.finish('verifier')
        self.assertEqual(self.only('developer')['stage_key'], 'task-integration-implement')


def game_plan():
    return [task('first-playable', title='Reach the exit and restart'), task('content', dependencies=['first-playable'])]


class PlayableTests(FlowFixture):
    approval_phrase = base.ProjectControllerTests.approval_phrase
    approve = base.ProjectControllerTests.approve

    def game(self, **scope):
        self.scope(mode='new', request='Make a small browser game with a maze and an exit', **scope)
        self.architect(game_plan())

    def play(self, *, manifest='abcdef123456', logged=True, exit_code=0, **changes):
        stage = self.only('verifier')
        tid = stage['task_id']
        session = 'play' + tid
        data = self.board.complete(stage, manifest_sha12=manifest, worker_session_id=session)
        run = self.conn.execute('SELECT id FROM task_runs WHERE task_id=?', (tid,)).fetchone()[0]
        proof = Path(data['artifacts'][0]).with_name('playable.json')
        evidence = dict(schema='factory-playable/v1', task_id=tid, run_id=str(run), manifest_sha12=manifest,
                        input='ArrowRight', before='cell 0', after='cell 1', outcome='exit reached', restart='cell 0 again')
        proof.write_text(json.dumps({**evidence, **changes}, sort_keys=True))
        data['artifacts'].append(str(proof))
        self.conn.execute('INSERT INTO attachments VALUES(?,?)', (tid, str(proof)))
        self.conn.execute('UPDATE task_runs SET metadata=? WHERE id=?', (json.dumps(data), run))
        self.conn.commit()
        receipt = 'factory-playable/v1:' + hashlib.sha256(proof.read_bytes()).hexdigest()
        record_tool_session(self.home, 'verifier', session, 'python3 /worker/fw.py playable /tmp/src-' + manifest + ' -- node play.js',
                            json.dumps(dict(ok=True, receipt=receipt)) if logged else 'build passed', exit_code=exit_code)
        self.tick()
        return receipt

    def test_new_game_requires_playable_as_first_dependent_milestone(self):
        self.scope(mode='new', request='Build a game', playable_first=False)
        self.assertIn('first-playable', self.card('architect'))
        self.architect([task('scaffold')])
        self.assertIn('first-playable', self.card('architect'))
        self.assertEqual(self.only('architect')['evidence_retry'], 1)
        self.architect(game_plan())
        self.assertEqual(self.only('developer')['stage_key'], 'task-first-playable-implement')
        self.assertIn('playable', self.card('developer'))
        self.assertFalse(self.project().get('replans'))

    def test_plan_requires_a_developer_root_and_transitive_dependencies(self):
        scope = dict(base.NEEDS, art=True)
        first, content = game_plan()
        for tasks in ([first, task('side')], [task('setup'), dict(first, dependencies=['setup'])],
                      [dict(first, owner='artist', needs=scope)], [content, first], [first, dict(base.SPRITES)]):
            with self.subTest(tasks=tasks), self.assertRaisesRegex(ConfigurationError, 'first-playable'):
                validate_plan(dict(tasks=copy.deepcopy(tasks)), scope, playable_first=True)
        graph = [first, content, task('last', dependencies=['content'])]
        self.assertEqual(len(validate_plan(dict(tasks=graph), scope, playable_first=True)), 3)

    def test_scope_can_recognize_a_game_without_an_english_keyword(self):
        self.scope(mode='new', request='Créer un labyrinthe jouable', playable_first=True)
        self.assertIn('first-playable', self.card('architect'))

    def test_existing_project_can_opt_in_without_a_new_game_request(self):
        self.scope(headers='PLAYABLE_FIRST: yes\nWORKFLOW_MODE: full\n')
        self.architect(game_plan())
        self.finish('developer')
        self.assertIn('fw.py playable', self.card('verifier'))
        self.assertEqual(describe_root(self.conn, self.root)['playable_status'], 'pending')
        self.play()
        self.finish_reviews()
        self.assertEqual(describe_root(self.conn, self.root)['playable_status'], 'verified')
        self.assertEqual(self.only('developer')['stage_key'], 'task-content-implement')

    def test_new_utility_does_not_require_gameplay(self):
        self.scope(mode='new', request='Create a game asset organizer for designers')
        self.architect()
        self.assertFalse(self.project()['workflow']['playable_first'])
        self.assertIn('--final', self.card('developer'))

    def test_art_still_needs_approval_then_waits_for_verified_play(self):
        self.scope(needs=dict(base.NEEDS, art=True), playable_first=True)
        self.finish('art-director')
        self.assertIn('awaiting', self.project())
        self.approve()
        self.architect([game_plan()[0], dict(base.SPRITES, dependencies=['first-playable'])])
        self.finish('developer')
        self.finish('verifier')  # a PASS and screenshot alone do not unlock the artist
        self.assertIn('playable.json', self.card('verifier'))
        self.play()
        self.only('artist')

    def test_no_later_task_can_bypass_a_parked_loop(self):
        self.game()
        self.finish('developer')
        self.finish('verifier', verdict='FAIL', environment_blocked=True, environment_gaps={'runtime': 'editor missing'})
        self.assertFalse(self.project()['completed'])
        self.assertNotIn('developer', self.panel())
        self.assertNotIn('verifier', self.panel())

    def test_reject_stale_and_unchanged_observations_then_make_progress(self):
        self.game()
        self.finish('developer')
        self.play(manifest_sha12='111111111111')
        self.assertIn('manifest', self.card('verifier'))
        self.play(after='cell 0')
        self.assertEqual(self.only('verifier')['evidence_retry'], 2)
        self.assertFalse(self.project()['completed'])
        self.play()
        self.assertEqual(self.only('developer')['stage_key'], 'task-content-implement')

    def test_playable_attachment_alone_or_failed_terminal_does_not_count(self):
        self.game()
        self.finish('developer')
        self.play(logged=False)
        self.assertIn('session', self.card('verifier'))
        self.assertFalse(self.project()['completed'])
        self.play(exit_code=1)
        self.assertFalse(self.project()['completed'])
        self.assertNotIn('developer', self.panel())

    def test_broken_loop_uses_repair_then_requires_fresh_proof_at_delivery(self):
        self.game()
        self.finish('developer')
        self.finish('verifier', verdict='FAIL', findings=['F1|HIGH|-|src/game.js|input does nothing'])
        self.assertIn('playable', self.card('fixer'))
        self.finish('fixer', manifest_sha12='b' * 12)
        self.assertIn('fw.py playable', self.card('verifier'))
        receipt = self.play(manifest='b' * 12)
        self.assertEqual(self.project()['completed'][0]['playable']['receipt'], receipt)
        self.finish('developer')
        self.finish('verifier')
        self.assertEqual(self.only('developer')['stage_key'], 'task-integration-implement')
        self.finish('developer')
        self.assertIn('fw.py playable', self.card('verifier'))
        self.finish('verifier')
        self.assertEqual(self.only('verifier')['evidence_retry'], 1)
        final = self.play()
        self.finish_reviews()
        self.assertEqual(self.finish('factory-retro')['phase'], 'delivered')
        self.assertEqual(self.project()['delivery']['verification']['playable']['receipt'], final)
        self.assertEqual(describe_root(self.conn, self.root)['playable_status'], 'verified at delivery')
        self.assertNotEqual(final, receipt)

    def test_a_replan_preserves_the_playable_gate_and_escalates_to_full(self):
        self.game()
        self.board.complete(self.only('developer'))
        controller = ProjectController(self.controller)
        project, root = self.project(), self.state.read_root(self.conn, self.root)
        self.assertTrue(controller._replan(self.conn, root, project, project['tasks'][0], 'needs another level', [], []))
        controller._save(self.conn, root, project)
        self.conn.commit()
        self.tick()
        self.architect([task('content')])
        self.assertIn('first-playable', self.card('architect'))
        self.architect(game_plan())
        self.assertEqual(self.project()['workflow']['mode'], 'full')
        self.assertTrue(self.project()['workflow']['playable_first'])

"""The owner is told only what the Factory cannot decide itself: an art plan to approve, or a hand-over with its brief. Never a retry."""
from autonomy_fixture import CODE, ProjectHarness
from factory_dashboard import owner_alerts


class OwnerAlertsTest(ProjectHarness):
    autonomy = True

    def situations(self):
        self.conn.commit()
        return owner_alerts.situations(self.board.directory / 'board.db', 'run-x')

    def test_a_board_of_v2_projects_is_recognised(self):
        self.tick()
        self.assertTrue(owner_alerts.is_project_board(self.board.directory / 'board.db'))
        self.assertFalse(owner_alerts.is_project_board(self.board.directory / 'missing.db'))

    def test_an_art_plan_waiting_for_approval_is_announced_with_its_mockup(self):
        self.tick()
        self.board.complete(self.only('factory-orchestrator'), project_scope=dict(art=True, audio=False, ui=False, ux=False)); self.tick()
        self.board.complete(self.only('art-director')); self.tick()
        [(root, key, text)] = self.situations()
        awaiting = self.project()['awaiting']
        self.assertEqual((root, key), (self.root, 'approval@' + awaiting['sha256'][:12]))
        for words in ('APPROVAL NEEDED ' + self.root + ' | test', 'art director plan is ready for your approval', 'Plan: ' + awaiting['path'],
                      'Mockup: ' + awaiting['mockup'], 'runs page: http://127.0.0.1:4610/runs#run-x'):
            self.assertIn(words, text)
        self.controller.resume(self.conn, self.root, self.approval_phrase() + ' Approved')
        self.tick()
        self.assertEqual(self.situations(), [])      # approved: nothing left for the owner

    def test_a_stop_the_factory_recovers_by_itself_is_never_announced(self):
        self.plan([CODE])
        self.board.give_up(self.only('developer'), 'pid 9 exited with code 1: worker crashed')
        self.tick()
        self.assertEqual(self.phase(), 'project')
        self.assertEqual(self.situations(), [])

    def test_a_hand_over_is_announced_with_the_problem_what_was_tried_the_options_and_a_recommendation(self):
        self.plan([CODE])
        for _ in range(3):
            self.board.give_up(self.only('developer'), 'pid 9 exited with code 1: worker crashed')
            self.tick()
        [(root, key, text)] = self.situations()
        brief = self.project()['supervisor']['brief']
        self.assertEqual(key, 'decision@' + str(brief.get('stop') or brief['at']))
        for words in ('DECISION NEEDED ' + self.root, '(task: Build code)', 'What happened: ', 'worker crashed', 'Already tried by the Factory (2)',
                      'Option 1: ' + brief['options'][0]['label'], 'Recommendation: ' + brief['recommendation'], 'Decide on the runs page:'):
            self.assertIn(words, text)
        self.assertEqual(self.situations()[0][1], key)   # the same stop keeps its key, so it is announced once

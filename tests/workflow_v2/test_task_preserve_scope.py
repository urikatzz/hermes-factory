"""A task's preserve list binds that task only: the task that creates those paths is never blocked by it (the snake-run incident)."""
import unittest

from autonomy_fixture import NEEDS, ProjectHarness
from factory_dashboard.project_decisions import constraints_of

STYLE = dict(id='style-bible', title='Write the style bible', owner='artist', dependencies=[], needs={**NEEDS, 'art': True})
RENDER = dict(id='render-board', title='Render the board', owner='developer', dependencies=['style-bible'], needs={**NEEDS, 'art': True},
              preserve=['art/style/STYLE.md'])
FINDING = 'F1|HIGH|art/style/STYLE.md|the style bible records a placeholder hash instead of the computed one'


class TaskPreserveScopeTest(ProjectHarness):
    def test_constraints_of_a_task_lists_only_its_own_preserve(self):
        project = dict(tasks=[STYLE, RENDER])
        self.assertEqual(constraints_of(project, 'style-bible'), [])
        self.assertEqual([c['preserve'] for c in constraints_of(project, 'render-board')], [['art/style/STYLE.md']])
        self.assertEqual(len(constraints_of(project)), 1)   # every id is still known for lookups

    def test_the_task_that_owns_a_path_another_task_preserves_is_repaired_not_blocked(self):
        self.plan([STYLE, RENDER], art=True)
        card = self.board.cards[self.only('artist')['task_id']]['body']
        self.assertNotIn('"constraints"', card)   # the artist's card lists no constraint: render-board's preserve list is not its own
        self.board.complete(self.only('artist')); self.tick()
        self.board.complete(self.only('verifier'), verdict='FAIL', findings=[FINDING]); self.tick()
        project = self.project()
        self.assertNotIn('terminal', project)
        self.assertEqual(project['work']['step'], 'repairing')
        self.only('artist')

    def test_a_reported_conflict_with_another_tasks_preserve_list_does_not_stop_the_task(self):
        self.plan([STYLE, RENDER], art=True)
        foreign = constraints_of(dict(tasks=[RENDER]))[0]['id']
        self.board.complete(self.only('artist')); self.tick()
        self.board.complete(self.only('verifier'), verdict='FAIL', findings=[FINDING],
                            spec_conflicts=[dict(constraint=foreign, reason='render-board keeps the style bible unchanged', finding='verifier:F1')])
        self.tick()
        project = self.project()
        self.assertNotIn('terminal', project)
        self.assertEqual(project['work']['step'], 'repairing')

    def test_a_writer_blocked_on_another_tasks_preserve_list_is_a_plain_block_not_a_spec_conflict(self):
        self.plan([STYLE, RENDER], art=True)
        foreign = constraints_of(dict(tasks=[RENDER]))[0]['id']
        self.board.complete(self.only('artist'), verdict='BLOCKED', blocked_reason='STYLE.md cannot hold a hash of itself; record it elsewhere',
                            spec_conflicts=[dict(constraint=foreign, reason='render-board keeps the style bible unchanged')])
        self.tick()
        project = self.project()
        self.assertTrue(project['terminal']['reason'].startswith('Stage blocked: STYLE.md cannot hold a hash of itself'))
        self.assertTrue(any(e['kind'] == 'spec_conflict_not_binding' for e in project['orchestration_log']))

    def test_the_task_that_declares_preserve_is_still_bound_by_it(self):
        own = dict(STYLE, preserve=['art/style/STYLE.md'])
        self.plan([own], art=True)
        self.board.complete(self.only('artist')); self.tick()
        self.board.complete(self.only('verifier'), verdict='FAIL', findings=[FINDING]); self.tick()
        self.assertIn('Specification conflict', self.project()['terminal']['reason'])


if __name__ == '__main__':
    unittest.main()

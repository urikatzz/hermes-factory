import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime/factory-dashboard'))

from factory_dashboard.model_policy import ConfigurationError
from factory_dashboard.workflow_templates import _preset
from factory_dashboard.workflow_types import WorkflowDefinition


class ProjectPolicyTests(unittest.TestCase):
    def test_v2_definition_is_captured_without_reinterpreting_v1(self):
        old = _preset('feature')
        self.assertEqual(WorkflowDefinition.from_document(old).execution_version, 1)
        updated = {**old, 'execution_version': 2}
        definition = WorkflowDefinition.from_document(updated)
        self.assertEqual(definition.execution_version, 2)

    def test_scope_selects_only_relevant_directors_before_architecture(self):
        from factory_dashboard.project_policy import planning_profiles
        self.assertEqual(planning_profiles(dict(art=False, audio=False, ui=False, ux=False)), ['architect'])
        self.assertEqual(planning_profiles(dict(art=True, audio=True, ui=True, ux=True)),
                         ['art-director', 'audio-director', 'architect'])

    def test_task_graph_rejects_cycles_and_missing_asset_dependencies(self):
        from factory_dashboard.project_policy import validate_plan
        scope = dict(art=True, audio=False, ui=True, ux=True)
        plan = dict(tasks=[
            dict(id='assets', title='Create sprites', owner='artist', dependencies=[],
                 acceptance={'AC1': 'Sprite exists'}, needs=dict(art=True, audio=False, ui=False, ux=False)),
            dict(id='code', title='Integrate sprites', owner='developer', dependencies=['assets'],
                 acceptance={'AC2': 'Sprite renders in game'}, needs=scope),
        ])
        self.assertEqual(len(validate_plan(plan, scope)), 2)
        bad = copy.deepcopy(plan)
        bad['tasks'][0]['dependencies'] = ['code']
        with self.assertRaisesRegex(ConfigurationError, 'cycle'):
            validate_plan(bad, scope)
        bad = copy.deepcopy(plan)
        bad['tasks'][1]['dependencies'] = []
        with self.assertRaisesRegex(ConfigurationError, 'depend'):
            validate_plan(bad, scope)

    def test_a_task_needs_no_criteria_and_extra_detail_becomes_its_description(self):
        from factory_dashboard.project_policy import validate_plan
        scope = dict(art=False, audio=False, ui=False, ux=False)
        bare = validate_plan(dict(tasks=[dict(id='code', title='Wire the score', owner='developer', needs=scope)]), scope)
        self.assertEqual(bare[0]['dependencies'], [])
        self.assertNotIn('description', bare[0])
        # An older plan's numbered map, or any other extra field, is kept as prose for the worker; nothing is required of its shape.
        old = validate_plan(dict(tasks=[dict(id='code', title='Wire', owner='developer', dependencies=[], needs=scope,
                                             acceptance={'AC1': 'Score shows', 'AC7a': 'Bricks look studded'}, notes=['keep it fast'])]), scope)[0]
        self.assertNotIn('acceptance', old)
        self.assertEqual(old['description'], 'Score shows; Bricks look studded notes: keep it fast')
        self.assertNotIn('AC1', old['description'])

    def test_a_task_still_needs_its_identity_owner_and_scope(self):
        from factory_dashboard.project_policy import validate_plan
        scope = dict(art=False, audio=False, ui=False, ux=False)
        with self.assertRaisesRegex(ConfigurationError, 'missing title'):
            validate_plan(dict(tasks=[dict(id='code', owner='developer', needs=scope)]), scope)
        with self.assertRaisesRegex(ConfigurationError, 'owner'):
            validate_plan(dict(tasks=[dict(id='code', title='x', owner='painter', needs=scope)]), scope)

    def test_plan_ignores_extra_top_level_keys_but_requires_tasks(self):
        from factory_dashboard.project_policy import validate_plan
        scope = dict(art=False, audio=False, ui=False, ux=False)
        task = dict(id='code', title='Wire scene', owner='developer', dependencies=[],
                    acceptance={'AC1': 'Room plays'}, needs=scope)
        self.assertEqual(len(validate_plan(dict(plan='x', root='y', tasks=[task]), scope)), 1)
        with self.assertRaises(ConfigurationError):
            validate_plan(dict(plan='x'), scope)

    def test_overlong_task_title_is_trimmed_not_rejected(self):
        from factory_dashboard.project_policy import validate_plan
        scope = dict(art=False, audio=False, ui=False, ux=False)
        task = dict(id='code', title='x' * 300, owner='developer', dependencies=[],
                    acceptance={'AC1': 'Room plays'}, needs=scope)
        plan = validate_plan(dict(tasks=[task]), scope)
        self.assertLessEqual(len(plan[0]['title']), 200)

    def test_integration_only_art_plan_needs_no_artist_task(self):
        from factory_dashboard.project_policy import validate_plan
        scope = dict(art=True, audio=False, ui=True, ux=False)
        task = dict(id='integrate', title='Tint existing sprites', owner='developer', dependencies=[],
                    acceptance={'AC1': 'Colours match'}, needs=scope)
        self.assertEqual(len(validate_plan(dict(tasks=[task]), scope)), 1)

    def test_each_task_selects_code_security_and_relevant_specialist_reviews(self):
        from factory_dashboard.project_policy import review_profiles
        self.assertEqual(review_profiles(dict(art=False, audio=False, ui=False, ux=False)),
                         ['code-reviewer', 'security-reviewer'])
        self.assertEqual(review_profiles(dict(art=True, audio=True, ui=True, ux=True)),
                         ['code-reviewer', 'security-reviewer', 'ui-ux-reviewer', 'art-reviewer'])
        # One UI/UX reviewer covers either need on its own.
        for need in ('ui', 'ux'):
            self.assertEqual(review_profiles(dict(art=False, audio=False, ui=need == 'ui', ux=need == 'ux')),
                             ['code-reviewer', 'security-reviewer', 'ui-ux-reviewer'])

    def test_specialist_findings_route_to_asset_producers_not_code_fixer(self):
        from factory_dashboard.project_policy import repair_profiles
        self.assertEqual(repair_profiles(['art-reviewer:F1|HIGH|AC1|sprite.png|Wrong silhouette'], 'developer'), ['artist'])
        self.assertEqual(repair_profiles(['security-reviewer:F1|HIGH|AC1|load.py|Unsafe path'], 'artist'), ['fixer'])
        self.assertEqual(repair_profiles(['art-reviewer:F1|HIGH|AC1|a|Wrong'], 'developer', repair_domains=['audio']),
                         ['artist', 'sound-designer', 'fixer'])


    def test_rereview_covers_finding_sources_and_the_repaired_discipline(self):
        from factory_dashboard.project_policy import rereview_profiles
        panel = ['code-reviewer', 'security-reviewer', 'ui-ux-reviewer', 'art-reviewer']
        self.assertEqual(rereview_profiles(panel, ['art-reviewer:F1|HIGH|AC1|a.png|Wrong'], ['artist']), ['art-reviewer'])
        self.assertEqual(rereview_profiles(panel, ['ui-ux-reviewer:F1|HIGH|AC1|menu|Overlap'], ['fixer']),
                         ['code-reviewer', 'security-reviewer', 'ui-ux-reviewer'])
        self.assertEqual(rereview_profiles(panel, ['AC1: fail'], ['artist', 'fixer']),
                         ['code-reviewer', 'security-reviewer', 'art-reviewer'])

    def test_integration_failures_route_to_the_producer_of_the_file_they_name(self):
        from factory_dashboard.project_policy import repair_profiles
        producers = {'artist', 'sound-designer'}
        self.assertEqual(repair_profiles(['verifier:F1|HIGH|Assets/Art/brick.png|cropped at the edge'], 'developer', (), producers), ['artist'])
        self.assertEqual(repair_profiles(['verifier:F1|HIGH|Assets/Scripts/Snake.cs|dies on start'], 'developer', (), producers), ['fixer'])
        self.assertEqual(repair_profiles(['verifier:F1|HIGH|Assets/Art/brick.png|cropped', 'verifier:F2|HIGH|Assets/Audio/eat.wav|clips'], 'developer', (), producers),
                         ['artist', 'sound-designer', 'fixer'])
        self.assertEqual(repair_profiles(['Verifier checks failed'], 'developer', (), producers), ['fixer'])
        # A producer the project does not have cannot be summoned: the code fixer takes it.
        self.assertEqual(repair_profiles(['verifier:F1|HIGH|Assets/Audio/eat.wav|clips'], 'developer', (), {'artist'}), ['fixer'])
        self.assertEqual(repair_profiles(['verifier:F1|HIGH|Assets/Art/brick.png|cropped'], 'developer', ['code'], producers), ['fixer'])

    def test_plan_accepts_optional_risk_and_scope_only_widens(self):
        from factory_dashboard.project_policy import scope_additions, validate_plan
        scope = dict(art=False, audio=False, ui=False, ux=False)
        task = dict(id='code', title='Build', owner='developer', dependencies=[], acceptance={'AC1': 'Works'}, needs=scope)
        self.assertEqual(validate_plan(dict(tasks=[{**task, 'risk': 'high'}]), scope)[0]['risk'], 'high')
        with self.assertRaisesRegex(ConfigurationError, 'risk'):
            validate_plan(dict(tasks=[{**task, 'risk': 'extreme'}]), scope)
        self.assertEqual(scope_additions(['art'], scope), ['art'])
        self.assertEqual(scope_additions(None, scope), [])
        for bad in (['art', 'art'], ['video'], 'art'):
            with self.assertRaises(ConfigurationError):
                scope_additions(bad, scope)
        with self.assertRaises(ConfigurationError):
            scope_additions(['art'], {**scope, 'art': True})


if __name__ == '__main__':
    unittest.main()

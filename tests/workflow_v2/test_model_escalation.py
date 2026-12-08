"""The model ladder and the resolver's per-card escalation: a stage the supervisor moved up runs on a stronger allowed model, others do not."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime/factory-dashboard'))
from factory_dashboard.frozen_resolver import FrozenFactoryResolver  # noqa: E402
from factory_dashboard.model_ladder import DEFAULT_LADDERS, escalated, ladders  # noqa: E402
from factory_dashboard.model_policy import ConfigurationError  # noqa: E402
from factory_dashboard.task_settings import RoleSettings  # noqa: E402

HAIKU = RoleSettings('anthropic', 'claude-haiku-5-5', 'low')
LUNA = RoleSettings('openai-codex', 'gpt-6-luna', 'low')


class LadderTest(unittest.TestCase):
    def test_each_level_climbs_one_rung_with_its_effort(self):
        self.assertEqual(escalated(HAIKU, 1), (RoleSettings('anthropic', 'claude-sonnet-5-5', 'medium'), 1))
        self.assertEqual(escalated(HAIKU, 2), (RoleSettings('anthropic', 'claude-opus-5-5', 'high'), 2))
        self.assertEqual(escalated(LUNA, 1), (RoleSettings('openai-codex', 'gpt-6.1-terra', 'medium'), 1))
        self.assertEqual(escalated(HAIKU, 0), (HAIKU, 0))

    def test_the_top_rung_and_unknown_providers_stay_as_they_are(self):
        opus = RoleSettings('anthropic', 'claude-opus-5-5', 'high')
        self.assertEqual(escalated(opus, 2), (opus, 0))
        other = RoleSettings('openrouter', 'some/model', 'low')
        self.assertEqual(escalated(other, 2), (other, 0))
        self.assertEqual(escalated(RoleSettings('copilot', 'gpt-x', 'low'), 2)[1], 0)

    def test_a_rung_the_catalog_refuses_is_skipped_downwards(self):
        refuse_opus = lambda c: c.model != 'claude-opus-5-5'
        self.assertEqual(escalated(HAIKU, 2, refuse_opus), (RoleSettings('anthropic', 'claude-sonnet-5-5', 'medium'), 1))
        self.assertEqual(escalated(HAIKU, 2, lambda c: False), (HAIKU, 0))

        def raising(choice):
            raise ConfigurationError('not in the catalog')
        self.assertEqual(escalated(HAIKU, 1, raising), (HAIKU, 0))

    def test_a_ladder_file_overrides_one_provider_and_never_adds_copilot(self):
        with tempfile.TemporaryDirectory() as home:
            folder = Path(home) / 'state' / 'factory'
            folder.mkdir(parents=True)
            (folder / 'escalation.json').write_text(json.dumps(dict(ladders={'anthropic': [['claude-haiku-5-5', 'low'], ['claude-opus-5-5', 'xhigh']],
                                                                              'copilot': [['gpt-x', 'low'], ['gpt-y', 'high']]})))
            found = ladders(home)
            self.assertEqual(found['anthropic'], (('claude-haiku-5-5', 'low'), ('claude-opus-5-5', 'xhigh')))
            self.assertEqual(found['openai-codex'], DEFAULT_LADDERS['openai-codex'])
            self.assertNotIn('copilot', found)


class Snapshot:
    id = 'snap1'; origin = 'captured'; defaults_revision = 3; legacy_card_settings = {}

    def __init__(self):
        self.roles = {'developer': LUNA, 'verifier': HAIKU}


class Store:
    def snapshot_for_task(self, identity, task_id):
        return Snapshot()

    def root_for_snapshot(self, identity, snapshot_id):
        return 'root1'


class ResolverEscalationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'kanban.db'
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('CREATE TABLE factory_project_execution(root_id TEXT PRIMARY KEY, document TEXT)')
            conn.execute('CREATE TABLE factory_workflow_stages(task_id TEXT PRIMARY KEY, stage_key TEXT)')
            conn.execute("INSERT INTO factory_workflow_stages VALUES('t_dev', 'task-code-implement'), ('t_ver', 'task-code-verify')")
        self.allowed = None
        self.resolver = FrozenFactoryResolver(Store(), self.db, 'default', self.validate)

    def validate(self, choice, role):
        if self.allowed is not None and choice.model not in self.allowed:
            raise ConfigurationError('Model is not configured and compatible for every affected profile')

    def document(self, **document):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute('INSERT OR REPLACE INTO factory_project_execution VALUES(?,?)', ('root1', json.dumps(document)))

    def resolve(self, card, role):
        return self.resolver.resolve(dict(id=card, assignee=role, title='x'), self.db, 'default')

    def test_only_the_escalated_stage_runs_on_the_stronger_model(self):
        self.document(escalations={'task-code-implement': dict(level=1, task='code')})
        developer, verifier = self.resolve('t_dev', 'developer'), self.resolve('t_ver', 'verifier')
        self.assertEqual((developer['model'], developer['effort'], developer['source']), ('gpt-6.1-terra', 'medium', 'escalated-1'))
        self.assertEqual((verifier['model'], verifier['source']), ('claude-haiku-5-5', 'captured'))
        log = [json.loads(line) for line in (Path(self.temp.name) / 'state' / 'factory' / 'model-escalations.jsonl').read_text().splitlines()]
        self.assertEqual([(e['task'], e['stage'], e['level']) for e in log], [('t_dev', 'task-code-implement', 1)])

    def test_an_escalation_the_catalog_refuses_keeps_the_cards_own_model(self):
        self.allowed = {'gpt-6-luna'}
        self.document(escalations={'task-code-implement': dict(level=2, task='code')})
        found = self.resolve('t_dev', 'developer')
        self.assertEqual((found['model'], found['source']), ('gpt-6-luna', 'captured'))

    def test_escalation_climbs_from_a_human_override(self):
        self.document(model_overrides=dict(developer=dict(provider='openai-codex', model='gpt-6.1-terra', effort='medium')),
                      escalations={'task-code-implement': dict(level=1, task='code')})
        found = self.resolve('t_dev', 'developer')
        self.assertEqual((found['model'], found['effort'], found['source']), ('gpt-6.1-sol', 'high', 'escalated-1'))


if __name__ == '__main__':
    unittest.main()

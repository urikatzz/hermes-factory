"""The improvement backlog: what each run taught about the Factory is kept, merged across runs, and never holds a game back."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from autonomy_fixture import CODE, ProjectHarness
from factory_dashboard import improvements

ITEM = dict(title='Writer evidence goes stale when a parked task is restored', area='workflow', priority='high', observed='render-board stopped for a human',
            evidence=['t_3f0dd6df'], proposal='re-run the writer stage on the moved tree', validation='a restored task passes without a human')


def board(folder, name, project, title='FACTORY: snake'):
    path = Path(folder) / name / 'kanban.db'
    path.parent.mkdir(parents=True)
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE tasks(id TEXT PRIMARY KEY, title TEXT)')
        conn.execute('CREATE TABLE factory_project_execution(root_id TEXT PRIMARY KEY, document TEXT)')
        conn.execute('INSERT INTO tasks VALUES(?,?)', ('t_' + name, title))
        conn.execute('INSERT INTO factory_project_execution VALUES(?,?)', ('t_' + name, json.dumps(project)))
    return name, path


class ReadRetroTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def write(self, content):
        path = Path(self.temp.name) / 'improvements.json'
        path.write_text(content if isinstance(content, str) else json.dumps(content))
        return [str(Path(self.temp.name) / 'RETRO.md'), str(path)]

    def test_proposals_are_read_leniently(self):
        items, problem = improvements.read_retro(self.write(dict(schema='factory-improvements/v1', items=[ITEM, dict(title='Unknown area', area='magic', priority='urgent'), dict(area='x')])))
        self.assertIsNone(problem)
        self.assertEqual([(i['title'], i['area'], i['priority']) for i in items],
                         [(ITEM['title'], 'workflow', 'high'), ('Unknown area', 'workflow', 'medium')])   # untitled items are dropped, unknown values normalised

    def test_no_file_and_a_bad_file_are_told_apart(self):
        self.assertEqual(improvements.read_retro([str(Path(self.temp.name) / 'RETRO.md')]), (None, None))
        self.assertIn('unreadable', improvements.read_retro(self.write('{broken'))[1])
        self.assertIn('factory-improvements/v1', improvements.read_retro(self.write(dict(items=[ITEM])))[1])


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_the_same_problem_in_two_runs_is_one_entry_and_a_fix_that_did_not_hold_shows_as_recurred(self):
        defect = dict(action='human', category='controller', at=200, detail='1 automatic attempt(s) did not fix it',
                      problem='Captured writer evidence is no longer valid (t_3f0dd6df, manifest 1d042490162f) | Unfinished because of it: x')
        unknown = dict(action='human', category='judgment', at=210, detail='AI resolution: which board size?', problem='Board size 20 in t_1234abcd differs from /p/PLAN.md')
        boards = [board(self.temp.name, 'run-a', dict(retro=dict(improvements=[ITEM], artifacts=['/r/RETRO.md']), terminal=dict(at=100),
                                                     supervisor=dict(actions=[defect, dict(defect, action='retry'), unknown, dict(unknown, category='human')]))),
                  board(self.temp.name, 'run-b', dict(retro=dict(improvements=[dict(ITEM, priority='low')]), terminal=dict(at=300),
                                                     factory_issues=[dict(kind='retro_unavailable', reason='no RETRO.md', at=300)]))]
        entries = {e['kind']: e for e in improvements.collect(boards)}
        retro = entries['retro proposal']
        self.assertEqual((retro['count'], len(retro['runs']), retro['priority'], retro['report']), (2, 1, 'high', '/r/RETRO.md'))   # same run title, merged
        self.assertEqual(entries['Factory defect stop']['title'], 'Captured writer evidence is no longer valid')     # the supervisor's own stop text
        self.assertEqual(entries['hand-over (judgment)']['title'], 'Board size in differs from')                     # an unknown stop, ids and paths removed
        self.assertEqual(len(entries), 4)                                    # automatic retries and creative decisions are not backlog items
        self.assertEqual(entries['Factory issue']['title'], 'retro_unavailable')
        status = Path(self.temp.name) / 'status.json'
        improvements.mark(status, retro['key'], 'done', 'fixed by the moved-tree rewrite')
        marked = json.loads(status.read_text())
        marked[retro['key']]['at'] = 150          # marked done before run-b saw it again
        self.assertEqual({e['key']: e['status'] for e in improvements.collect(boards, marked)}[retro['key']], 'recurred')
        marked[retro['key']]['at'] = 400
        self.assertEqual({e['key']: e['status'] for e in improvements.collect(boards, marked)}[retro['key']], 'done')

    def test_every_ai_resolution_is_its_own_entry_with_its_diagnosis_and_report(self):
        resolution = dict(action='resolution', category='judgment', at=300, decision='replan', signature='judgment:99ed968795ab', report='/r/RESOLUTION.md',
                          diagnosis='No repair can ever be accepted. The controller derives OWNED_PATHS from the findings only.')
        boards = [board(self.temp.name, 'run-c', dict(supervisor=dict(actions=[resolution, dict(resolution, action='resolve')])))]
        [entry] = improvements.collect(boards)
        self.assertEqual((entry['kind'], entry['title'], entry['report'], entry['proposal']),
                         ('AI resolution (judgment)', 'No repair can ever be accepted.', '/r/RESOLUTION.md', 'the resolver decided: replan'))
        self.assertEqual(entry['key'], 'resolution:t run c judgment 99ed968795ab')
        improvements.mark(Path(self.temp.name) / 's.json', entry['key'], 'rejected')             # a key the owner can decide on


class RunsPageHealthTest(unittest.TestCase):
    """The runs page shows the Factory's tools and backlog, and records the owner's decision on an entry (token-protected like every mutation)."""
    def test_health_and_decisions_over_http(self):
        import http.client
        import threading
        from types import SimpleNamespace
        from unittest import mock
        from factory_dashboard.http_server import create_server
        from factory_dashboard.runs_service import RunsService
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name) / 'home'
        board_id, path = board(temp.name, 'run-a', dict(supervisor=dict(actions=[dict(action='human', category='environment', at=50, detail='x',
                                                                                      problem='Review requires unavailable tools: scene_score.py')])))
        installed = home / 'factory-skills/worker/factory-worker/scripts/fw.py'
        installed.parent.mkdir(parents=True)
        installed.write_text('# fw\n')
        registry = mock.Mock()
        registry.list.return_value = [SimpleNamespace(board_id=board_id, db_path=path, status='active', meta=())]
        server = create_server(object(), '127.0.0.1', 0)
        server.runs = RunsService(SimpleNamespace(registry=registry), home)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def request(method, route, body=None, token=True):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=60)
            headers = {'Origin': 'http://127.0.0.1:%d' % server.server_port, 'X-Factory-Token': server.token, 'Content-Type': 'application/json'} if token else {}
            conn.request(method, route, body=json.dumps(body) if body is not None else None, headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read() or b'null')

        status, health = request('GET', '/api/runs/factory/health')
        self.assertEqual(status, 200, health)
        tools = {t['name']: t['installed'] for t in health['tools']}
        self.assertTrue(tools['fw.py'])
        self.assertFalse(tools['scene_score.py'])                       # not installed in this home: the page names it
        [entry] = health['improvements']
        self.assertEqual((entry['kind'], entry['title']), ('hand-over (environment)', 'Review requires unavailable tools'))
        self.assertEqual(request('POST', '/api/runs/factory/improvements', dict(key=entry['key'], status='done'), token=False)[0], 403)
        self.assertEqual(request('POST', '/api/runs/factory/improvements', dict(key=entry['key'], status='maybe'))[0], 400)
        self.assertEqual(request('POST', '/api/runs/factory/improvements', dict(key='../../etc', status='done'))[0], 400)
        self.assertEqual(request('POST', '/api/runs/factory/improvements', dict(key=entry['key'], status='done', extra=1))[0], 400)
        status, decided = request('POST', '/api/runs/factory/improvements', dict(key=entry['key'], status='done', note='scene_score installed by deploy'))
        self.assertEqual((status, decided['status']), (200, 'done'), decided)
        status, health = request('GET', '/api/runs/factory/health')
        self.assertEqual((health['improvements'], health['counts']['done']), ([], 1))
        self.assertEqual(json.loads((home / 'state/factory/improvement-status.json').read_text())[entry['key']]['note'], 'scene_score installed by deploy')


class RetroKeepsProposalsTest(ProjectHarness):
    autonomy = True

    def deliver(self, retro_files):
        self.plan([CODE])
        self.pass_task('developer')
        self.board.complete(self.only('developer')); self.tick()
        self.board.complete(self.only('verifier')); self.tick()
        for row in self.board.ready():
            self.board.complete(row)
        self.tick()
        retro = self.only('factory-retro')
        folder = Path(self.temp.name) / 'retro'
        folder.mkdir()
        (folder / 'RETRO.md').write_text('# Retro\n')
        for name, content in retro_files.items():
            (folder / name).write_text(content)
        self.board.complete(retro, artifacts=[str(folder / n) for n in ['RETRO.md', *retro_files]])
        self.tick()
        return self.project()

    def test_the_retros_proposals_are_kept_for_the_backlog(self):
        project = self.deliver({'improvements.json': json.dumps(dict(schema='factory-improvements/v1', items=[ITEM]))})
        self.assertEqual(project['terminal']['phase'], 'delivered')
        self.assertEqual([i['title'] for i in project['retro']['improvements']], [ITEM['title']])

    def test_a_broken_proposals_file_never_holds_the_game_back(self):
        project = self.deliver({'improvements.json': '{broken'})
        self.assertEqual(project['terminal']['phase'], 'delivered')
        self.assertIn('unreadable', project['retro']['improvements_problem'])
        self.assertNotIn('improvements', project['retro'])


if __name__ == '__main__':
    unittest.main()

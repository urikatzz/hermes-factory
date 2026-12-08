"""A web game with no approved reference image is scored, at final integration, against the mockup the human approved with the art plan.

The human approves the art plan by looking at its mockup, so that image is the game's visual source of truth (mission §6). A real browser capture of the
game's own code is scored against it; below 80 the ranked differences go back to whoever draws them; a score against any other image, or against a
mockup whose bytes changed after approval, is never accepted.
"""
import copy
import hashlib
import json
from pathlib import Path
import unittest

from factory_dashboard import scene_loop
from factory_dashboard.project_migration import migrate_project
import test_project_controller as base   # the module, not the class: its tests must not run twice

SPRITES = base.SPRITES

DIFFS = [dict(aspect='color', description='the baseplate is far darker than the bright green of the mockup', impact=5, responsible='render.js', repair='use the mockup baseplate green'),
         dict(aspect='layout', description='the HUD bar is missing above the board', impact=4, responsible='hud.js', repair='draw the score bar across the top')]
DIAGNOSIS = 'The board colour and the missing HUD bar carry most of the difference; the brick snake already matches and must be kept.'


class WebSceneFlow(unittest.TestCase):
    setUp = base.ProjectControllerTests.setUp
    tick = base.ProjectControllerTests.tick
    only = base.ProjectControllerTests.only
    architect = base.ProjectControllerTests.architect
    plan = base.ProjectControllerTests.plan
    approval_phrase = base.ProjectControllerTests.approval_phrase
    approve = base.ProjectControllerTests.approve
    project = base.ProjectControllerTests.project

    def web(self):
        (Path(self.temp.name) / 'index.html').write_text('<!doctype html><canvas id="board"></canvas><script src="main.js"></script>\n')

    def mockup(self):
        return next(p for p in self.project()['plans'] if p['profile'] == 'art-director')['mockup']

    def reach_integration(self):
        """Plan with an approved art plan, finish the one asset task, then stop at the final integration writer."""
        self.plan(art=True, tasks=[SPRITES])
        self.board.complete(self.only('artist')); self.tick()
        self.board.complete(self.only('verifier')); self.tick()
        for row in self.board.ready():
            self.board.complete(row)
        self.tick()
        return self.only('developer')

    def reach_integration_review(self):
        writer = self.reach_integration()
        self.board.complete(writer); self.tick()
        self.board.complete(self.only('verifier')); self.tick()
        for row in self.board.ready():
            if row['profile'] != 'art-reviewer':
                self.board.complete(row)
        return self.only('art-reviewer')

    def scene_review(self, row, score=86, reference_sha=None, findings=None):
        director = next(p for p in self.project()['plans'] if p['profile'] == 'art-director')
        folder = Path(self.temp.name) / f'scene-{row["task_id"]}'
        folder.mkdir()
        shot = folder / 'scene.png'
        shot.write_bytes(b'\x89PNG\r\n\x1a\n' + b'\0\0\0\rIHDR' + (1280).to_bytes(4, 'big') + (720).to_bytes(4, 'big') + bytes([score]) * 30000)
        digest = hashlib.sha256(shot.read_bytes()).hexdigest()
        passing = score >= 80
        comparison = dict(schema='factory-comparison/v1', plan_sha256=director['sha256'], manifest_sha12='abcdef123456', mode='rendered_in_engine', source='tool',
                          outcome='pass' if passing else 'fail', evidence=[str(shot)],
                          criteria=[dict(rule='SCENE: the whole screen scores at least 80 against the approved mockup', expected='>= 80', observed=str(score), outcome='pass' if passing else 'fail')])
        render = dict(schema='factory-scene-render/v1', renderer='chrome-headless', command=['web_scene_capture.py', '--project', 'src'], exit_code=0, scene='index.html?scene=approved',
                      project_dir=self.temp.name, screenshot='scene.png', screenshot_sha256=digest, width=1280, height=720, captured_at=1,
                      engine=dict(screenshot_sha256=digest, graphics_device='ANGLE (Apple, Apple M1 Max)', engine_version='Chrome/158.0.8127.108', page_errors=[]),
                      completeness=dict(required=[], missing=[], complete=True),
                      presentation=dict(normal_page='index.html', normal_steps=[], normal_screenshot='normal-play.png', differences=[], same=True))   # looks like normal play
        similarity = dict(schema='factory-scene-similarity/v1', model='m', threshold=80, reference=dict(path=director['mockup'], sha256=reference_sha or hashlib.sha256(Path(director['mockup']).read_bytes()).hexdigest()),
                          screenshot=dict(path=str(shot), sha256=digest), score=score, differences=[] if passing else DIFFS, diagnosis='' if passing else DIAGNOSIS,
                          status='pass' if passing else 'fail', problems=[])
        files = []
        for name, record in (('comparison.json', comparison), ('scene-render.json', render), ('scene-similarity.json', similarity)):
            (folder / name).write_text(json.dumps(record))
            files.append(str(folder / name))
        if findings is None:
            findings = [] if passing else [f'F{i}|HIGH|{d["responsible"]}|[scene] {d["impact"]}/5 {d["aspect"]}: {d["description"]} | responsible: {d["responsible"]} | repair: {d["repair"]}'
                                           for i, d in enumerate(DIFFS, 1)]
        self.board.complete(row, artifacts=[*files, str(shot)], findings=findings)
        return self.tick()

    def finish_retro(self):
        for row in self.board.ready():
            if row['profile'] == 'factory-retro':
                self.board.complete(row)
        return self.tick()


class WebSceneCardTests(WebSceneFlow):
    def test_the_web_integration_writer_is_told_to_make_the_mockup_capturable(self):
        self.web()
        card = self.board.cards[self.reach_integration()['task_id']]['body']
        for text in ('Visual check (final integration of a web game)', self.mockup(), '(1280x720)', 'art/scene/web-capture.json', '"width":1280,"height":720',
                     'web_scene_capture.py --project PROJECT_DIR', 'never by copying the mockup', 'never draws, loads or embeds the mockup image',
                     'it never changes how the page looks', '"normal_steps":[]', 'fix every entry of presentation.differences'):
            self.assertIn(text, card)

    def test_the_final_art_reviewer_scores_the_web_game_against_the_approved_mockup(self):
        self.web()
        card = self.board.cards[self.reach_integration_review()['task_id']]['body']
        for text in ('Full-scene similarity gate', 'the mockup of the art plan the human approved', 'web_scene_capture.py --project <src_dir>', '--reference ' + self.mockup() + ' --out',
                     'scene_score.py --reference ' + self.mockup(), 'never trust the writer', 'Never estimate or invent the score', 'mode "rendered_in_engine"', 'page_errors',
                     'when presentation.differences is not empty', 'never advise hiding, resizing or restyling anything only in the capture'):
            self.assertIn(text, card)
        self.assertNotIn('unity_scene_capture.py', card)

    def test_a_game_that_is_not_a_web_page_gets_no_mockup_gate(self):
        card = self.board.cards[self.reach_integration()['task_id']]['body']     # no index.html: not a browser game
        self.assertNotIn('Visual check (final integration of a web game)', card)
        self.board.complete(self.only('developer')); self.tick()
        self.assertNotIn('never narrower than 500px', self.board.cards[self.only('verifier')['task_id']]['body'])

    def test_every_reader_of_a_web_game_screenshots_a_size_exactly_never_through_a_narrow_window(self):
        # snake, 2026-12-08: a 390px headless Chrome window was 500px wide, and its crop gave a false "button clipped" HIGH finding.
        self.web()
        self.board.complete(self.reach_integration()); self.tick()
        verifier = self.only('verifier')
        readers = [verifier]
        self.board.complete(verifier); self.tick()
        readers += self.board.ready()
        self.assertTrue({'verifier', 'code-reviewer', 'art-reviewer'} <= {r['profile'] for r in readers}, [r['profile'] for r in readers])
        for row in readers:
            card = self.board.cards[row['task_id']]['body']
            for text in ('web_scene_capture.py --project <the snapshot src_dir>', '--page index.html --width W --height H', 'never narrower than 500px', '--steps'):
                self.assertIn(text, card, row['profile'])


class WebSceneGateTests(WebSceneFlow):
    def test_a_web_scene_at_80_against_the_approved_mockup_is_delivered(self):
        self.web()
        self.scene_review(self.reach_integration_review(), score=80)
        scene = self.project()['scene']
        self.assertEqual((scene['attempts'][0]['score'], scene['attempts'][0]['status']), (80, 'pass'))
        self.assertTrue(scene_loop.passed(scene))
        self.finish_retro()
        self.assertEqual(self.project()['terminal']['phase'], 'delivered')

    def test_a_web_scene_below_80_goes_back_to_the_code_that_draws_it_with_the_ranked_diagnosis(self):
        self.web()
        (Path(self.temp.name) / '.factory').mkdir()
        (Path(self.temp.name) / '.factory/SHA256SUMS').write_text('a' * 64 + '  render.js\n' + 'b' * 64 + '  art/style/STYLE.md\n')
        self.scene_review(self.reach_integration_review(), score=62)
        self.assertEqual([r['profile'] for r in self.board.ready()], ['fixer'])
        attempt = self.project()['scene']['attempts'][0]
        self.assertEqual((attempt['score'], attempt['status'], [d['impact'] for d in attempt['differences']]), (62, 'fail', [5, 4]))
        self.assertEqual(sorted(attempt['assets_sha256']), ['art/style/STYLE.md', 'render.js'])   # a web game draws its look in code: the code is part of the result
        card = self.board.cards[self.only('fixer')['task_id']]['body']
        for text in ('SCENE SCORE HISTORY', 'attempt 1: 62', 'responsible render.js', 'metadata.scene_repair_plan'):
            self.assertIn(text, card)

    def test_a_score_against_any_other_image_is_never_accepted(self):
        self.web()
        self.scene_review(self.reach_integration_review(), score=95, reference_sha='f' * 64)
        terminal = self.project()['terminal']
        self.assertIn('not scored against a human-approved reference', terminal['reason'])
        self.assertNotIn('scene', self.project())

    def test_a_mockup_changed_after_approval_is_never_the_target(self):
        self.web()
        self.plan(art=True, tasks=[SPRITES])
        with open(self.mockup(), 'ab') as image:
            image.write(b'repainted after approval')
        self.board.complete(self.only('artist')); self.tick()
        self.board.complete(self.only('verifier')); self.tick()
        for row in self.board.ready():
            self.board.complete(row)
        self.tick()
        self.assertIn('changed after the human approved it', self.project()['terminal']['reason'])


class ApprovedMockupPinTests(WebSceneFlow):
    def test_approving_the_art_plan_pins_the_mockup_the_human_saw(self):
        self.plan(art=True, tasks=[SPRITES])
        approval = self.project()['approvals']['art-director']
        self.assertEqual(approval['mockup'], self.mockup())
        self.assertEqual(approval['mockup_sha256'], hashlib.sha256(Path(self.mockup()).read_bytes()).hexdigest())

    def test_an_approval_from_before_the_pin_is_pinned_once_by_migration(self):
        self.plan(art=True, tasks=[SPRITES])
        legacy = copy.deepcopy(self.project())
        for key in ('mockup', 'mockup_sha256'):
            legacy['approvals']['art-director'].pop(key)
        for plan in legacy['plans']:
            plan.pop('mockup_sha256', None)
        migrated = migrate_project(copy.deepcopy(legacy))
        approval = migrated['approvals']['art-director']
        self.assertEqual((approval['mockup_sha256'], approval['mockup_pinned']), (hashlib.sha256(Path(self.mockup()).read_bytes()).hexdigest(), 'migration'))
        self.assertEqual(migrate_project(copy.deepcopy(migrated)), migrated)   # idempotent
        self.assertEqual([e['kind'] for e in migrated['orchestration_log'] if e['kind'] == 'approved_mockup_pinned'], ['approved_mockup_pinned'])

    def test_with_approved_reference_images_the_mockup_is_never_the_target(self):
        from factory_dashboard import project_references as refs
        self.plan(art=True, tasks=[SPRITES])
        project = self.project()
        self.assertEqual(refs.approved_mockup(project)['id'], 'approved-mockup')
        project['reference_records'] = [dict(id='ref', path='docs/look/reference.png', sha256='e' * 64, roles=['visual_reference'], authority='human_approved', requirements=[], deferrals=[])]
        self.assertIsNone(refs.approved_mockup(project))


if __name__ == '__main__':
    unittest.main()

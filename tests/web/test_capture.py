"""factory_web.capture: a real headless-Chrome capture of a web game, framed like the approved image, that scene_score.py accepts as an attested render.

The spec checks run everywhere. The browser tests need Google Chrome (or FACTORY_CHROME) and Node.js 22+, and are skipped without them.
"""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from factory_web.capture import CaptureError, capture, find_chrome, find_node   # noqa: E402

GAME = '''<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;background:#ddd}canvas{display:block}</style></head>
<body><canvas id="c" width="320" height="240"></canvas><script type="module" src="./main.js"></script></body></html>
'''
MAIN = '''const c = document.getElementById('c').getContext('2d');
let x = new URLSearchParams(location.search).get('scene') === 'approved' ? 160 : 20;
function draw() { c.fillStyle = '#00852B'; c.fillRect(0, 0, 320, 240); c.fillStyle = '#C91A09'; c.fillRect(x, 100, 40, 40); }
addEventListener('keydown', (e) => { if (e.key === 'ArrowRight') { x += 40; draw(); } if (e.key === 'x') { throw new Error('boom from the game'); } });
draw();
'''


def png(path, width, height, rgb=(200, 200, 200)):
    raw = b''.join(b'\x00' + bytes(rgb) * width for _ in range(height))
    chunk = lambda kind, data: struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))
    return Path(path)


def pixel(path, x, y):
    """RGB of one pixel of an 8-bit RGB/RGBA PNG (enough for Chrome's screenshots)."""
    data = Path(path).read_bytes()
    width, height, depth, kind = struct.unpack('>IIBB', data[16:26])
    position, idat = 8, b''
    while position < len(data):
        length, name = struct.unpack('>I4s', data[position:position + 8])
        if name == b'IDAT':
            idat += data[position + 8:position + 8 + length]
        position += 12 + length
    channels = {2: 3, 6: 4}[kind]
    stride = width * channels
    raw, rows, previous = zlib.decompress(idat), [], bytearray(stride)
    for row in range(y + 1):
        line = raw[row * (stride + 1):(row + 1) * (stride + 1)]
        mode, current = line[0], bytearray(line[1:])
        for i in range(stride):
            left = current[i - channels] if i >= channels else 0
            up, corner = previous[i], previous[i - channels] if i >= channels else 0
            if mode == 1:
                current[i] = (current[i] + left) & 255
            elif mode == 2:
                current[i] = (current[i] + up) & 255
            elif mode == 3:
                current[i] = (current[i] + (left + up) // 2) & 255
            elif mode == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                current[i] = (current[i] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 255
        previous = current
    return tuple(previous[x * channels:x * channels + 3])


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / 'game'
        self.project.mkdir()
        (self.project / 'index.html').write_text(GAME)
        self.out = Path(temp.name) / 'out'
        self.reference = png(Path(temp.name) / 'mockup.png', 640, 360)


class SpecTests(Fixture):
    def refused(self, spec=None, **kw):
        if spec is not None:
            (self.project / 'art/scene').mkdir(parents=True, exist_ok=True)
            (self.project / 'art/scene/web-capture.json').write_text(spec if isinstance(spec, str) else json.dumps(spec))
        with self.assertRaises(CaptureError) as caught:
            capture(self.project, self.out, reference=self.reference, chrome='/nonexistent/chrome', node='/nonexistent/node', **kw)
        return caught.exception

    def test_a_bad_spec_is_refused_before_any_browser_starts(self):
        for spec, words in ((dict(schema='other/v1'), 'factory-web-capture/v1'), (dict(schema='factory-web-capture/v1', paint='mockup.png'), 'unknown capture spec fields: paint'),
                            ('{not json', 'not valid JSON'), (dict(schema='factory-web-capture/v1', page='../outside.html'), 'inside the project'),
                            (dict(schema='factory-web-capture/v1', page='https://example.com/'), 'relative to the project'),
                            (dict(schema='factory-web-capture/v1', steps=[dict(click=[1, 2])]), 'each step'),
                            (dict(schema='factory-web-capture/v1', steps=[dict(wait_ms=999999)]), 'wait_ms'),
                            (dict(schema='factory-web-capture/v1', width=50, height=50), 'from 200 to 4096'),
                            (dict(schema='factory-web-capture/v1', width=800, height=600), 'not framed like the reference 640x360')):
            error = self.refused(spec)
            self.assertEqual(error.stage, 'spec', spec)
            self.assertIn(words, str(error))

    def test_a_missing_page_or_missing_tools_never_produce_a_capture(self):
        error = self.refused(dict(schema='factory-web-capture/v1', page='play.html?scene=approved'))
        self.assertEqual((error.stage, 'play.html' in str(error)), ('page', True))
        (self.project / 'art/scene/web-capture.json').unlink()
        error = self.refused(None)    # no spec: index.html at the reference's size, but no browser here
        self.assertEqual(error.stage, 'environment')
        self.assertFalse((self.out / 'scene-render.json').exists())

    def test_a_project_that_ships_the_reference_image_is_never_captured(self):
        (self.project / 'assets').mkdir()
        (self.project / 'assets' / 'board.png').write_bytes(self.reference.read_bytes())
        error = self.refused(None)
        self.assertEqual(error.stage, 'integrity')
        self.assertIn('assets/board.png', str(error))

    def test_the_cli_reports_a_refusal_as_json_and_exits_3(self):
        done = subprocess.run([sys.executable, str(REPO / 'scripts/web_scene_capture.py'), '--project', str(self.project / 'missing'), '--out', str(self.out)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 3)
        self.assertEqual(json.loads(done.stdout)['captured'], False)
        for steps, words in (('not json', '--steps is not valid JSON'), ('[{"click": [1, 2]}]', 'each step')):   # a reviewer's own steps are checked like the spec's
            done = subprocess.run([sys.executable, str(REPO / 'scripts/web_scene_capture.py'), '--project', str(self.project), '--out', str(self.out),
                                   '--width', '390', '--height', '844', '--steps', steps], capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, json.loads(done.stdout)['stage']), (3, 'spec'), done.stdout)
            self.assertIn(words, json.loads(done.stdout)['error'])


class NodeTests(unittest.TestCase):
    @staticmethod
    def fake_node(folder, version):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / 'node'
        path.write_text(f'#!/bin/sh\necho v{version}\n'); path.chmod(0o755)
        return path

    def test_an_old_node_on_path_is_passed_over_for_the_factorys_own_newest_runtime(self):
        # snake, 2026-12-08: PATH gave Node 20.18 and the capture failed until an agent put Node 26 on PATH by hand.
        import os
        from unittest import mock
        import factory_web.capture as module
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            old = self.fake_node(home / 'bin', '20.18.0')
            self.fake_node(home / '.hermes/tools/node-26.7.0-darwin-arm64/bin', '26.7.0')
            newest = self.fake_node(home / '.hermes/tools/node-26.12.1-darwin-arm64/bin', '26.12.1')
            with mock.patch.dict(os.environ, dict(PATH=str(home / 'bin'), HOME=str(home))), mock.patch.object(module, 'NODE_PLACES', ()):
                os.environ.pop('FACTORY_NODE', None)
                self.assertEqual(find_node(), str(newest))
                with self.assertRaisesRegex(CaptureError, r'Node\.js 22 or newer: .*\(Node 20\)'):   # a named binary is used as given, and refused when too old
                    find_node(str(old))
                (home / '.hermes/tools').rename(home / 'gone')
                with self.assertRaisesRegex(CaptureError, r'no Node\.js 22 or newer was found .*too old: .*\(Node 20\)'):
                    find_node()


def _browser():
    try:
        find_chrome(), find_node()
        return True
    except CaptureError:
        return False


@unittest.skipUnless(_browser(), 'needs Chrome and Node.js 22+')
class BrowserCaptureTests(Fixture):
    def test_the_capture_is_a_real_render_of_the_game_in_its_capture_state_at_the_reference_size(self):
        (self.project / 'main.js').write_text(MAIN)
        (self.project / 'art/scene').mkdir(parents=True)
        (self.project / 'art/scene/web-capture.json').write_text(json.dumps(dict(schema='factory-web-capture/v1', page='index.html?scene=approved', wait_ms=200,
                                                                                  steps=[dict(key='ArrowRight', wait_ms=100)])))
        record = capture(self.project, self.out, reference=self.reference)
        shot = self.out / 'scene.png'
        self.assertEqual((record['width'], record['height']), (640, 360))                        # framed like the approved image
        self.assertEqual(pixel(shot, 210, 120), (201, 26, 9))                                     # the brick moved from 160 to 200 by the key press
        self.assertEqual(pixel(shot, 170, 120), (0, 133, 43))                                     # and the baseplate shows where it was
        self.assertEqual(record['screenshot_sha256'], hashlib.sha256(shot.read_bytes()).hexdigest())
        self.assertEqual(record['engine']['screenshot_sha256'], record['screenshot_sha256'])
        self.assertTrue(record['engine']['engine_version'].startswith(('Chrome/', 'HeadlessChrome/', 'Chromium/')))
        self.assertEqual(record['engine']['page_errors'], [])
        self.assertEqual(record['layout_sha256'], hashlib.sha256((self.project / 'art/scene/web-capture.json').read_bytes()).hexdigest())
        from factory_art.scene_score import validate_render
        problems, _, _ = validate_render(json.loads((self.out / 'scene-render.json').read_text()), str(shot), str(self.reference), (), require_engine=True)
        self.assertEqual(problems, [])                                                            # the scorer accepts it as an attested render

    HUD_PAGE = '''<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;background:#ddd;font-family:sans-serif} #hud{font-size:20px;padding:8px} canvas{display:block} .help{font-size:14px}
#start{position:absolute;top:100px;left:100px;background:#fff}
%s</style></head>
<body><div id="hud">SCORE <span id="score">0</span></div><div id="board"><canvas id="c" width="320" height="240"></canvas></div>
<p class="help">Arrow keys to move</p><div id="start">Press an arrow key</div><script type="module" src="./hud.js"></script></body></html>
'''
    HUD_JS = '''const capture = new URLSearchParams(location.search).get('scene') === 'approved';
const state = { score: capture ? 3 : 0, playing: capture, x: capture ? 160 : 20 };
if (capture) document.body.dataset.scene = 'approved';
const c = document.getElementById('c').getContext('2d');
function draw() {
  c.fillStyle = '#00852B'; c.fillRect(0, 0, 320, 240); c.fillStyle = '#C91A09'; c.fillRect(state.x, 100, 40, 40);
  document.getElementById('score').textContent = String(state.score);
  document.getElementById('start').hidden = state.playing;
}
addEventListener('keydown', (e) => { if (e.key.startsWith('Arrow')) { state.playing = true; draw(); } });
draw();
'''

    def hud_game(self, capture_only_css='', normal_steps=None):
        (self.project / 'index.html').write_text(self.HUD_PAGE % capture_only_css)
        (self.project / 'hud.js').write_text(self.HUD_JS)
        (self.project / 'art/scene').mkdir(parents=True, exist_ok=True)
        spec = dict(schema='factory-web-capture/v1', page='index.html?scene=approved', wait_ms=200)
        if normal_steps is not None:
            spec['normal_steps'] = normal_steps
        (self.project / 'art/scene/web-capture.json').write_text(json.dumps(spec))
        return capture(self.project, self.out, reference=self.reference)['presentation']

    def test_a_capture_state_that_only_sets_game_state_looks_like_normal_play(self):
        shown = self.hud_game(normal_steps=[dict(key='ArrowRight', wait_ms=100)])
        self.assertEqual(shown['differences'], [])                       # the score text and the canvas drawing are game state
        self.assertTrue(shown['same'])
        self.assertEqual((shown['normal_page'], shown['normal_page_errors']), ('index.html', []))
        self.assertTrue(Path(shown['normal_screenshot']).is_file())

    def test_normal_play_is_compared_in_the_capture_status_the_spec_reaches_with_normal_steps(self):
        shown = self.hud_game()                                          # without the key press normal play still shows its start overlay
        self.assertEqual(len(shown['differences']), 1, shown['differences'])
        self.assertIn('div#start', shown['differences'][0])
        self.assertIn('hidden in the capture, shown in normal play', shown['differences'][0])

    def test_presentation_that_exists_only_in_the_capture_is_named(self):
        # snake, 2026-12-08: the capture's HUD was 48px against 30px in play and its help line was hidden only in the capture.
        shown = self.hud_game('[data-scene=approved] #hud{font-size:40px} [data-scene=approved] .help{display:none}', [dict(key='ArrowRight', wait_ms=100)])
        self.assertFalse(shown['same'])
        found = shown['differences']
        hud = [d for d in found if 'div#hud' in d]
        self.assertEqual(len(hud), 1, found)                              # the HUD's span inherits its font: only the top element is named
        self.assertIn('font-size 40px in the capture, 20px in normal play', hud[0])
        self.assertIn('body>p:2 "Arrow keys to move": hidden in the capture, shown in normal play', found)
        self.assertTrue(any('div#board' in d and 'box' in d for d in found), found)   # and the bigger HUD pushes the board down: it is named too

    def test_a_restyled_container_never_hides_a_difference_inside_it(self):
        # snake, 2026-12-08: the board section's capture-only margin hid that its start overlay showed only in normal play (fixed by normal_steps).
        shown = self.hud_game('body[data-scene=approved]{margin-top:12px}')
        found = shown['differences']
        self.assertTrue(any(d.startswith('body "') and 'margin-top 12px in the capture, 0px in normal play' in d for d in found), found)
        self.assertTrue(any('div#start' in d and 'hidden in the capture, shown in normal play' in d for d in found), found)
        self.assertFalse(any('canvas' in d for d in found), found)        # the canvas moved with its container: not a difference of its own

    def test_a_capture_that_moves_the_board_is_named_by_its_box(self):
        shown = self.hud_game('[data-scene=approved] #board{position:relative;left:30px}', [dict(key='ArrowRight', wait_ms=100)])
        self.assertTrue(any('div#board' in d for d in shown['differences']), shown['differences'])

    def test_a_capture_without_a_query_is_normal_play_and_has_nothing_to_compare(self):
        (self.project / 'main.js').write_text(MAIN)
        record = capture(self.project, self.out, reference=self.reference, wait_ms=100)
        self.assertNotIn('presentation', record)

    def test_page_errors_are_reported_not_hidden(self):
        (self.project / 'main.js').write_text(MAIN)
        record = capture(self.project, self.out, reference=self.reference, wait_ms=100, steps=[dict(key='x', wait_ms=100)])
        self.assertTrue(any('boom from the game' in e for e in record['engine']['page_errors']), record['engine']['page_errors'])

    def test_a_page_that_never_loads_its_script_still_captures_and_names_the_error(self):
        record = capture(self.project, self.out, reference=self.reference, wait_ms=100)       # main.js does not exist
        self.assertTrue(any('main.js' in e for e in record['engine']['page_errors']), record['engine']['page_errors'])


if __name__ == '__main__':
    unittest.main()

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

    def test_page_errors_are_reported_not_hidden(self):
        (self.project / 'main.js').write_text(MAIN)
        record = capture(self.project, self.out, reference=self.reference, wait_ms=100, steps=[dict(key='x', wait_ms=100)])
        self.assertTrue(any('boom from the game' in e for e in record['engine']['page_errors']), record['engine']['page_errors'])

    def test_a_page_that_never_loads_its_script_still_captures_and_names_the_error(self):
        record = capture(self.project, self.out, reference=self.reference, wait_ms=100)       # main.js does not exist
        self.assertTrue(any('main.js' in e for e in record['engine']['page_errors']), record['engine']['page_errors'])


if __name__ == '__main__':
    unittest.main()

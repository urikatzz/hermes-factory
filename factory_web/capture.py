"""Capture a web game's page with headless Chrome: a real browser render of the game's own code, framed like the approved reference.

The page is served from the project folder (a reviewer passes its frozen snapshot copy) by a static server on 127.0.0.1 with an ephemeral port, so module
scripts load as they do from any web server. A capture spec (factory-web-capture/v1, art/scene/web-capture.json in the project) may name the page (with a
query that puts the game in a fixed state rendered by its own code), the viewport, a wait and key presses. The viewport defaults to the reference's size.

Writes OUT/scene.png, OUT/browser.json and OUT/scene-render.json (factory-scene-render/v1). Its `engine` block is the browser's own account of itself
(product, GPU) and of the screenshot it produced; `layout_sha256` is the capture spec's hash. A web capture has no reference requirement ids to account
for, so its completeness lists none. Raises CaptureError (the CLI exits 3) when Chrome or Node is missing, the page does not load, or the screenshot is not
the requested size: no screenshot, no score.

A page with a capture query is also opened without it (normal play, after the spec's `normal_steps`), and the record's `presentation` lists every way the
capture looks different: an element shown or hidden only in one, a computed style that differs, or the box of an element without text. The capture state
may set game state (where the pieces are, the HUD numbers); a capture that restyles, resizes or hides the page is scored on a screen no player sees
(snake, 2026-12-08: a 48px HUD and a hidden help line only in the capture), so the gate never lets it pass.
"""
from functools import partial
import hashlib
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time

SPEC_SCHEMA = 'factory-web-capture/v1'
RENDER_SCHEMA = 'factory-scene-render/v1'
DEFAULT_SPEC = 'art/scene/web-capture.json'
DRIVER = Path(__file__).with_name('cdp_capture.mjs')
CHROMES = ('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/Applications/Chromium.app/Contents/MacOS/Chromium')
MAX_WAIT_MS = 20000
ASPECT_TOLERANCE = 0.01   # as factory_art.scene_score: the capture must be framed like the reference
MAX_STEPS = 40
BOX_TOLERANCE = 2         # CSS pixels: subpixel layout rounding, never a resized element
MAX_DIFFERENCES = 30


class CaptureError(Exception):
    def __init__(self, stage, message):
        super().__init__(message)
        self.stage = stage


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()


def png_size(path):
    data = Path(path).read_bytes()[:24]
    if len(data) < 24 or data[:8] != b'\x89PNG\r\n\x1a\n' or data[12:16] != b'IHDR':
        raise CaptureError('reference', f'{path} is not a PNG image')
    return struct.unpack('>II', data[16:24])


def _executable(candidates, what, variable):
    named = next((c for c in candidates[:2] if c), None)    # an explicit path or the environment variable is used as given, never silently replaced
    for candidate in ([named] if named else candidates[2:]):
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    raise CaptureError('environment', f'{named} is not an executable {what}' if named else f'no {what} was found (set {variable} to its binary)')


def find_chrome(explicit=None):
    return _executable([explicit, os.environ.get('FACTORY_CHROME'), *CHROMES, shutil.which('google-chrome'), shutil.which('chromium'), shutil.which('chrome')],
                       'Chrome or Chromium browser', 'FACTORY_CHROME')


NODE_MAJOR = 22    # the driver uses Node's built-in WebSocket
NODE_PLACES = ('/opt/homebrew/bin/node', '/usr/local/bin/node')


def node_major(path):
    """The major version of the Node.js binary at `path`, or None when it does not answer like Node."""
    try:
        out = subprocess.run([str(path), '--version'], capture_output=True, text=True, timeout=15).stdout.strip()
        return int(out.lstrip('v').split('.')[0])
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _runtime_version(path):
    found = re.search(r'node-(\d+)\.(\d+)\.(\d+)', str(path))
    return tuple(int(n) for n in found.groups()) if found else (0, 0, 0)


def find_node(explicit=None):
    """A Node.js 22 or newer. An explicit path or $FACTORY_NODE is used as given and refused when older; otherwise the first new enough of
    node on PATH, the usual install places and the Factory's own runtimes in ~/.hermes/tools, newest first (snake, 2026-12-08: PATH gave
    Node 20.18, the capture failed, and an agent had to put Node 26 on PATH by hand)."""
    named = explicit or os.environ.get('FACTORY_NODE')
    runtimes = sorted((str(p) for p in (Path.home() / '.hermes/tools').glob('node-*/bin/node')), key=_runtime_version, reverse=True)
    candidates = [named] if named else [shutil.which('node'), str(Path.home() / '.local/bin/node'), *NODE_PLACES, *runtimes]
    too_old = []
    for candidate in dict.fromkeys(c for c in candidates if c):
        if Path(candidate).is_file() and os.access(candidate, os.X_OK):
            major = node_major(candidate)
            if major is not None and major >= NODE_MAJOR:
                return str(candidate)
            too_old.append(f'{candidate} (Node {major})' if major is not None else candidate)
    if named:
        raise CaptureError('environment', f'{named} is not an executable Node.js {NODE_MAJOR} or newer' + (f': {too_old[0]}' if too_old else ''))
    raise CaptureError('environment', f'no Node.js {NODE_MAJOR} or newer was found (set FACTORY_NODE to its binary)' + (f'; too old: {", ".join(too_old)}' if too_old else ''))


def load_spec(project, spec):
    """The capture spec as a dict ({} when the project has none at the default path). An explicit spec that is missing or malformed is an error."""
    path = Path(spec) if spec and Path(spec).is_absolute() else project / (spec or DEFAULT_SPEC)
    if not path.is_file():
        if spec:
            raise CaptureError('spec', f'the capture spec {path} does not exist')
        return {}, None
    try:
        found = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise CaptureError('spec', f'the capture spec {path} is not valid JSON: {error}') from error
    if not isinstance(found, dict) or found.get('schema') != SPEC_SCHEMA:
        raise CaptureError('spec', f'the capture spec must be a JSON object with "schema": "{SPEC_SCHEMA}"')
    unknown = set(found) - {'schema', 'page', 'width', 'height', 'wait_ms', 'steps', 'normal_steps', 'note'}
    if unknown:
        raise CaptureError('spec', 'unknown capture spec fields: ' + ', '.join(sorted(unknown)))
    return found, hashlib.sha256(path.read_bytes()).hexdigest()


IMAGE_SUFFIXES = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.avif', '.bmp')
SKIP_DIRS = ('node_modules', '.git', '.factory')


def reference_copies(project, reference):
    """Files in the project whose bytes are the reference image: a page could show them instead of drawing the game, so no capture is made."""
    digest = hashlib.sha256(Path(reference).read_bytes()).hexdigest()
    found = []
    for path in sorted(project.rglob('*')):
        if path.suffix.lower() in IMAGE_SUFFIXES and path.is_file() and not any(part in SKIP_DIRS for part in path.relative_to(project).parts):
            if hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                found.append(path.relative_to(project).as_posix())
    return found


def _steps(steps):
    if not isinstance(steps, list) or len(steps) > MAX_STEPS:
        raise CaptureError('spec', f'steps must be a list of at most {MAX_STEPS} {{"key": ...}} or {{"wait_ms": ...}} entries')
    clean = []
    for step in steps:
        if not isinstance(step, dict) or not set(step) <= {'key', 'wait_ms'} or not step:
            raise CaptureError('spec', 'each step is {"key": "<key name>"} and/or {"wait_ms": <milliseconds>}')
        if 'key' in step and (not isinstance(step['key'], str) or not step['key'] or len(step['key']) > 20):
            raise CaptureError('spec', 'a step key is a key name such as ArrowUp, Space, Enter or a single character')
        if 'wait_ms' in step and (type(step['wait_ms']) is not int or not 0 <= step['wait_ms'] <= MAX_WAIT_MS):
            raise CaptureError('spec', f'a step wait_ms is an integer from 0 to {MAX_WAIT_MS}')
        clean.append(step)
    return clean


def _page(project, page):
    if not isinstance(page, str) or not page.strip() or '://' in page or page.startswith('/'):
        raise CaptureError('spec', 'page is a path relative to the project, optionally with a ?query, such as index.html?scene=approved')
    path, _, query = page.partition('?')
    target = (project / path).resolve()
    if project != target and project not in target.parents:
        raise CaptureError('spec', 'the page must be inside the project')
    if not target.is_file():
        raise CaptureError('page', f'the page {path} does not exist in {project}')
    return target.relative_to(project).as_posix() + ('?' + query if query else '')


INHERITED = {'font-size', 'font-weight', 'font-family', 'font-style', 'line-height', 'letter-spacing', 'text-transform', 'text-align', 'color'}


def compare_layouts(scene, normal):
    """How the capture presents the page differently from normal play, one line per difference. Game state is not a difference: text (the HUD
    numbers) and what a canvas draws are not compared, and the box of an element with text may follow that text, so only its style counts. An element
    hidden or absent in one page speaks for its whole subtree; a style change speaks for the inherited values below it; a box is compared within its
    parent, so a moved container does not move every child. An animated element counts only for being shown or hidden."""
    def label(path, item):
        return path + (' "' + item['text'][:40] + '"' if item.get('text') else '')

    def parent(path):
        return path.rpartition('>')[0]

    def relative(item, items):
        outer = items.get(parent(item['path']))
        box = item['box']
        return box if outer is None else [box[0] - outer['box'][0], box[1] - outer['box'][1], box[2], box[3]]
    scene_items, normal_items = {i['path']: i for i in scene}, {i['path']: i for i in normal}
    differences, gone, restyled = [], [], {}
    for item in scene:
        path, other = item['path'], normal_items.get(item['path'])
        if any(path.startswith(top + '>') for top in gone):
            continue
        if other is None or item['shown'] != other['shown']:
            if other is None and not item['shown']:
                continue
            differences.append(label(path, item) + (': shown in the capture, absent in normal play' if other is None else
                                                     ': shown in the capture, hidden in normal play' if item['shown'] else ': hidden in the capture, shown in normal play'))
            gone.append(path)
            continue
        if not item['shown'] or item.get('animated') or other.get('animated'):
            continue
        changed = [k for k in item['style'] if item['style'][k] != other['style'].get(k)]
        above, up = set(), parent(path)
        while up:
            above |= restyled.get(up, set())
            up = parent(up)
        own = [k for k in changed if not (k in INHERITED and k in above)]
        if changed:
            restyled[path] = set(changed)
        if own:
            differences.append(label(path, item) + ': ' + '; '.join(f"{k} {item['style'][k]} in the capture, {other['style'].get(k)} in normal play" for k in own[:4]))
        elif (not item.get('text') and not other.get('text') and parent(path) not in restyled
              and any(abs(a - b) > BOX_TOLERANCE for a, b in zip(relative(item, scene_items), relative(other, normal_items)))):
            differences.append(label(path, item) + f": box {item['box']} in the capture, {other['box']} in normal play (left, top, width, height)")
    for other in normal:
        if other['path'] not in scene_items and other['shown'] and not any(other['path'].startswith(top + '>') for top in gone):
            differences.append(label(other['path'], other) + ': shown in normal play, absent in the capture')
            gone.append(other['path'])
    return differences[:MAX_DIFFERENCES]


def capture(project, out, spec=None, reference=None, page=None, width=None, height=None, wait_ms=None, steps=None, chrome=None, node=None, timeout=120, command=None):
    """Capture the page; returns the render record (also written to OUT/scene-render.json)."""
    started = time.time()
    project = Path(project).resolve()
    if not project.is_dir():
        raise CaptureError('project', f'{project} is not a directory')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    found, spec_hash = load_spec(project, spec)
    if reference:
        ref_width, ref_height = png_size(reference)
    width = width or found.get('width') or (ref_width if reference else None)
    height = height or found.get('height') or (ref_height if reference else None)
    if type(width) is not int or type(height) is not int or not (200 <= width <= 4096 and 200 <= height <= 4096):
        raise CaptureError('spec', 'the viewport needs a width and a height from 200 to 4096 pixels (from --reference, the spec or --width/--height)')
    if reference and abs(width / height - ref_width / ref_height) > ASPECT_TOLERANCE * ref_width / ref_height:
        # The scorer refuses a capture that is not framed like the reference: say so now, while the spec can still be fixed.
        raise CaptureError('spec', f'the viewport {width}x{height} is not framed like the reference {ref_width}x{ref_height}: use the same aspect ratio '
                                   f'(leave width and height out of the spec to take the reference size)')
    wait = wait_ms if wait_ms is not None else found.get('wait_ms', 1500)
    if type(wait) is not int or not 0 <= wait <= MAX_WAIT_MS:
        raise CaptureError('spec', f'wait_ms is an integer from 0 to {MAX_WAIT_MS}')
    steps = _steps(steps if steps is not None else found.get('steps', []))
    normal_steps = _steps(found.get('normal_steps', []))
    page = _page(project, page or found.get('page') or 'index.html')
    normal_page = page.partition('?')[0] if '?' in page else None     # no query: the capture is normal play itself
    copies = reference_copies(project, reference) if reference else []
    if copies:
        raise CaptureError('integrity', 'the project contains the reference image itself (' + ', '.join(copies[:5]) + '): the game must draw its own screen, '
                                        'so remove the copy; the score compares the game with the approved image, never the image with itself')
    browser, runtime = find_chrome(chrome), find_node(node)
    shot, info_path = out / 'scene.png', out / 'browser.json'
    normal_shot, normal_info = out / 'normal-play.png', out / 'normal-browser.json'
    scene_layout, normal_layout = out / 'scene-layout.json', out / 'normal-layout.json'
    for stale in (shot, info_path, out / 'scene-render.json', normal_shot, normal_info, scene_layout, normal_layout):
        stale.unlink(missing_ok=True)

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), partial(_Quiet, directory=str(project)))
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    profile = tempfile.mkdtemp(prefix='factory-web-capture-')
    process = None
    try:
        process = subprocess.Popen([browser, '--headless=new', '--remote-debugging-port=0', f'--user-data-dir={profile}', '--no-first-run', '--no-default-browser-check',
                                    '--hide-scrollbars', '--mute-audio', '--disable-extensions', '--disable-background-networking', '--disable-sync',
                                    '--force-device-scale-factor=1', f'--window-size={width},{height}', 'about:blank'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        active = Path(profile) / 'DevToolsActivePort'
        for _ in range(200):
            if active.is_file() and active.read_text().strip():
                break
            if process.poll() is not None:
                raise CaptureError('browser', f'Chrome exited with code {process.returncode} before it opened the DevTools port')
            time.sleep(0.1)
        else:
            raise CaptureError('browser', 'Chrome did not open its DevTools port within 20 seconds')
        port = active.read_text().split()[0]

        def drive(target, run_steps, png, info, layout, what):
            url = f'http://127.0.0.1:{server.server_address[1]}/{target}'
            try:
                done = subprocess.run([runtime, str(DRIVER), '--port', port, '--url', url, '--width', str(width), '--height', str(height), '--wait', str(wait),
                                       '--steps', json.dumps(run_steps), '--out', str(png), '--info', str(info), '--layout', str(layout), '--timeout', str(timeout * 1000)],
                                      capture_output=True, text=True, timeout=timeout + 15)
            except subprocess.TimeoutExpired as error:
                raise CaptureError('capture', f'the browser capture of {what} timed out') from error
            if done.returncode != 0 or not png.is_file() or not info.is_file() or not layout.is_file():
                raise CaptureError('capture', what + ': ' + (done.stderr or done.stdout or 'the browser capture failed').strip()[-500:])
        drive(page, steps, shot, info_path, scene_layout, 'the capture')
        if normal_page:
            drive(normal_page, normal_steps, normal_shot, normal_info, normal_layout, 'normal play (the page without its capture query, after normal_steps)')
    finally:
        server.shutdown()
        server.server_close()
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
        shutil.rmtree(profile, ignore_errors=True)

    try:
        shot_width, shot_height = png_size(shot)
    except CaptureError as error:
        raise CaptureError('capture', 'the browser wrote no usable PNG: ' + str(error)) from error
    if (shot_width, shot_height) != (width, height):
        raise CaptureError('capture', f'the screenshot is {shot_width}x{shot_height}, not the requested {width}x{height}')
    info = json.loads(info_path.read_text())
    digest = hashlib.sha256(shot.read_bytes()).hexdigest()
    record = dict(schema=RENDER_SCHEMA, renderer='chrome-headless', command=list(command or ['web_scene_capture.py', '--project', str(project)]), exit_code=0,
                  scene=page, project_dir=str(project), screenshot=str(shot), screenshot_sha256=digest, width=width, height=height, captured_at=int(time.time()),
                  engine=dict(screenshot_sha256=digest, graphics_device=str(info.get('gpu') or 'software renderer (headless)'),
                              engine_version=str(info.get('product') or ''), user_agent=info.get('user_agent'), page_url=info.get('url'),
                              page_errors=list(info.get('errors') or [])[:20], steps=steps, wait_ms=wait),
                  completeness=dict(required=[], missing=[], complete=True, basis='a web capture has no reference requirement ids to account for'),
                  duration_seconds=round(time.time() - started, 1))
    if spec_hash:
        record['layout_sha256'] = spec_hash
    if normal_page:
        differences = compare_layouts(json.loads(scene_layout.read_text()), json.loads(normal_layout.read_text()))
        record['presentation'] = dict(normal_page=normal_page, normal_steps=normal_steps, normal_screenshot=str(normal_shot), differences=differences,
                                      same=not differences, normal_page_errors=list(json.loads(normal_info.read_text()).get('errors') or [])[:10],
                                      rule='the capture state sets game state only; every difference here is the capture looking unlike normal play')
    if not record['engine']['engine_version']:
        raise CaptureError('capture', 'the browser did not report its version, so the capture cannot be attested')
    (out / 'scene-render.json').write_text(json.dumps(record, indent=2) + '\n')
    return record

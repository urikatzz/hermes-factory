#!/usr/bin/env python3
"""Capture a web game's page with headless Chrome for the full-scene visual gate (the game's own code renders; nothing is painted or copied).

Writes OUT/scene.png and OUT/scene-render.json (factory-scene-render/v1 with the browser's attestation) for scene_score.py. The viewport defaults to the
reference's size so the framing matches. A capture spec art/scene/web-capture.json (factory-web-capture/v1) in the project may set the page (for example
index.html?scene=approved, a fixed state the game renders with its own code), width, height, wait_ms and steps ([{"key": "Space"}, {"wait_ms": 300}]).
Exit 0 captured; 3 not captured (no browser or Node, a bad spec, the page did not load, or the screenshot is unusable)."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from factory_web.capture import CaptureError, capture


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', required=True, help='the web game folder (a reviewer passes its snapshot src_dir)')
    parser.add_argument('--out', required=True, help='output directory')
    parser.add_argument('--reference', help='the approved reference image: the viewport takes its size unless the spec sets one')
    parser.add_argument('--spec', help='capture spec (default: art/scene/web-capture.json in the project, when present)')
    parser.add_argument('--page', help='page to open, relative to the project (default: the spec\'s page, else index.html)')
    parser.add_argument('--width', type=int)
    parser.add_argument('--height', type=int)
    parser.add_argument('--wait-ms', type=int, help='milliseconds to wait after the page loads (default 1500)')
    parser.add_argument('--chrome', help='Chrome or Chromium binary (default: $FACTORY_CHROME, then the installed Google Chrome)')
    parser.add_argument('--node', help='Node.js 22+ binary (default: $FACTORY_NODE, else the first Node 22+ on PATH, in the usual places or in ~/.hermes/tools)')
    parser.add_argument('--timeout', type=int, default=120)
    parser.add_argument('--steps', help='JSON list of steps to run before the screenshot, as in the spec: key presses and waits (default: the spec\'s steps)')
    args = parser.parse_args()
    try:
        try:
            steps = None if args.steps is None else json.loads(args.steps)
        except ValueError:
            raise CaptureError('spec', '--steps is not valid JSON: give a list of steps such as key presses and waits')
        record = capture(args.project, args.out, args.spec, args.reference, args.page, args.width, args.height, args.wait_ms, steps, args.chrome, args.node,
                         args.timeout, command=[Path(sys.argv[0]).name, *sys.argv[1:]])
    except CaptureError as error:
        print(json.dumps(dict(captured=False, stage=error.stage, error=str(error))))
        sys.exit(3)
    errors = record['engine']['page_errors']
    print(json.dumps(dict(captured=True, screenshot=record['screenshot'], render_record=str(Path(args.out) / 'scene-render.json'), width=record['width'],
                          height=record['height'], page=record['scene'], browser=record['engine']['engine_version'], page_errors=len(errors),
                          **({'first_page_error': errors[0][:300]} if errors else {}))))


if __name__ == '__main__':
    main()

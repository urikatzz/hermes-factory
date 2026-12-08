---
name: web-scene
description: Capture a browser game in real headless Chrome, framed like the approved image, and hand the capture to the full-scene similarity gate. Project-agnostic.
---

# Web game capture

Use this at final integration of a browser game (HTML, CSS and JavaScript). The result is judged on a **real browser render of the game's own code**, never on an image anybody painted, generated or copied.

`CAPTURE` = `python3 ${HERMES_SKILL_DIR}/scripts/web_scene_capture.py`

## 1. The capture spec (`art/scene/web-capture.json`, schema `factory-web-capture/v1`)

```json
{"schema": "factory-web-capture/v1", "page": "index.html?scene=approved", "width": 1672, "height": 941, "wait_ms": 1000, "steps": [{"key": "Space"}, {"wait_ms": 300}]}
```

- `page` is relative to the project and may carry a query. A query such as `?scene=approved` puts the game in a fixed state with the approved image's composition (where the pieces are, the HUD values it shows). The game's own code draws that state; the query never draws, loads or embeds the approved image or a copy of it, and it never changes how the page looks: no CSS or code keyed on the query hides, moves, resizes or restyles anything. Every look the image needs belongs in normal play.
- `width` and `height` are the viewport in CSS pixels at scale 1. Leave them out to take the reference image's size, so the framing matches.
- `wait_ms` (default 1500, at most 20000) waits after the page's load event; `steps` (at most 40) press keys (`ArrowUp`, `Space`, `Enter`, `Escape`, a single character) and wait.
- `normal_steps` (like `steps`) bring normal play to the status the capture holds, for example past a start screen: `[{"key": "ArrowRight"}, {"wait_ms": 200}]`.
- No spec: the capture opens `index.html` at the reference's size.

## 2. Capture

`CAPTURE --project PROJECT_DIR --reference <the approved image> --out <workspace>/scene`

It serves the folder on 127.0.0.1 at a free port (modules and fetches load as from any web server), opens the page in a fresh headless Chrome profile at the exact viewport, waits, presses the keys, and saves the screenshot. Output: `scene.png`, `browser.json` and `scene-render.json` (factory-scene-render/v1, renderer `chrome-headless`, with the browser's own attestation: version, GPU, the screenshot's hash, and every page error and exception in `engine.page_errors`).

With a capture query it also opens the page without the query (normal play, after `normal_steps`) and saves `normal-play.png`. `scene-render.json` `presentation.differences` lists every way the capture looks different from normal play: an element shown or hidden in only one of them, a computed style that differs, or the moved box of an element without text. Text and what a canvas draws are game state and are not compared. A capture with differences is scored, but it never passes: fix them in the capture state.

Any page at any size (a layout check, a phone width): `CAPTURE --project <src_dir> --page index.html --width 390 --height 844 --out <folder>`, with `--steps '<JSON list of steps>'` to reach the state you check (they replace the spec's steps). The page is laid out at exactly that size through device emulation. A headless Chrome window is never narrower than 500px, so `--window-size` below 500 screenshots a crop of a 500px-wide page and what sits at its right edge looks clipped when it is not.

Node.js 22 or newer runs the driver: `$FACTORY_NODE` or `--node` is used as given, otherwise the first new enough of node on PATH, the usual install places and `~/.hermes/tools/node-*`.

Exit 0: captured. Exit 3: not captured (`stage` says why: environment, spec, page, browser, capture, or integrity when the project contains the reference image itself). Never substitute another image; report the stage and message. A page error is a defect to fix, not noise.

## 3. Score and repair

The reviewer captures again in its own snapshot copy and scores `scene.png` against the approved image with the art-review skill's `scene_score.py` (pass is 80/100). Below 80 the ranked differences name the responsible file: an asset, or the source file that draws it. Repair those and capture again. A repair changes only what was blamed, and repairs how the game draws itself, never the score.

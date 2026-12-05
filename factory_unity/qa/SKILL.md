---
name: unity-qa
description: Play-test a Factory Unity game with the Unity CLI (never MCP) - check the behaviour the GDD and the request describe, a live smoke run and optional exploration, then report review findings with reproducible evidence. Project-agnostic.
---

# Unity QA tester

Spec: `docs/factory-qa-tester.md`. You test; you do not fix. Every failure becomes a review finding (F1|HIGH|<responsible file>|...) with a seed, an input log and evidence.

Rules:
- Drive Unity only with the `unity` CLI. Pass `--project-path P` on **every** call; parse stdout only (`2>err.txt`). `qa` commands return a JSON string: decode twice.
- CLI options before `--`, command parameters after it: `unity command qa seed --project-path P -- --seed 42`. Write scripts in bash or Python, not zsh.
- Never steer in real time over the CLI (0.5-1 s per call). Pause the game and advance it with `qa cheat -- --name tick`.
- Never close, play or reconfigure an Editor a person is using. If `editor status` shows `playMode` not `stopped` and you did not start it, report and stop.
- Never edit scene, prefab or asset YAML. Never weaken a check to make it pass.

## 0. Preconditions
`unity auth status` must be signed in (the Pipeline package will not download otherwise). `unity status --until-ready --project-path P --format json`. Safe Mode → file one `compile` bug with `safeMode.compileErrors`, stop. `STATUS_PIPELINE_LOAD_PENDING` that does not clear → block as infrastructure. Then `unity command --query "qa state" --project-path P`; if the `qa` group is missing, block the card: the QAHook contract is not installed.

## 1. Deterministic tier
Generate PlayMode tests from `qa/checks.json` into `Assets/Tests/QA/Generated/`, then:
`unity test P --mode PlayMode --report-format nunit,junit --output qa/results.xml --timeout 900`
With an Editor open: `unity command test run --project-path P -- --mode playmode --async-tests true`, then poll `unity command test status --project-path P` until `status` is `completed`.
- exit 0: pass. exit 8: each failing test → bug. Anything else: retry once, then block as infrastructure.

## 2. Smoke tier
```
unity command editor set_auto_tick --project-path P
unity command editor.playmode set_run_in_background --project-path P
unity command editor.playmode start --project-path P
unity status --until-ready --project-path P
unity command qa seed --project-path P -- --seed <seed>        # after start: Play mode resets statics
unity command qa input --project-path P -- --action restart
unity command job wait --project-path P -- --condition '{"member":"UnityEngine.Time.frameCount","op":"changed"}' --timeout 10
```
Timeout on the frame wait = frozen game → bug. Wait ~1.5 s with no input: the game must not have progressed or failed on its own. Then `qa state`, `qa errors`, `capture game_view -- --source camera --output-path qa/shots/<n>.png` (camera, not screen: screen stretches to the docked Game view). Fail on exceptions, NaN, out-of-bounds player, fps below floor.

## 3. Exploration tier (only when the card says `tier: explore`)
`qa cheat -- --name pause`, then loop `qa state → pick action → qa input → qa cheat -- --name tick --args n=1` toward the GDD goals on the card. Log every action with its step. No progress for a bounded number of ticks = soft-lock → bug. Reference: `tools/qa_explore.py` in snake-qa. The QA hook package the game must contain is `qahook/` beside this file.

## 4. Teardown (always, even after failure)
`editor.playmode stop`, `editor set_auto_tick -- --enabled false`, `editor.playmode set_run_in_background -- --enabled false`. Run it in a `finally`; a teardown error must not hide the original one.

## 5. Output
Write `qa/report.json` (`factory-qa-report/v1`). Each finding names the responsible source file, and the report carries its check id, seed, input log, state before/after, screenshot paths, the JUnit/console excerpt. Done when the report exists and every failure is a finding; tool gaps go to tool_incidents.

A timed-out command, an Editor that never reaches ready, or one that quits: report what you ran and what failed; do not loop retries or switch Editors.

# Factory QA tester (Unity CLI)

Status: wired into the Factory controller (opt-in, see section 6), with a working reference implementation in the `snake-qa` repo (`~/orca/projects/snake-qa`: `Packages/com.factory.qahook`, `Assets/Tests/QA`, `tools/qa_smoke.sh`, `tools/qa_explore.py`). Driving is **Unity CLI only** (`unity command`, `unity test`, `unity status`); no MCP.

## Goal

Every Unity game the Factory builds can be play-tested by an agent: deterministic checks against the GDD's acceptance criteria, a live smoke run, and optional goal-driven exploration. Failures become review findings with reproducible evidence that the Factory repair loop fixes.

## 1. QAHook package (added to every game)

A small UPM package, `com.factory.qahook`, installed by the Factory next to `com.unity.pipeline` (`unity pipeline install --project-path <proj>` first). Its Editor assembly references **both** `Unity.Pipeline` and `Unity.Pipeline.Attributes` (`[CliCommand]`/`[CliArg]` live in the latter, namespace `Unity.Pipeline.Commands`).

### 1.1 Game-side contract

The game exposes its state through one interface; build cards must implement it (it is part of the game's definition of done, like the references contract):

```csharp
namespace Factory.QA {
  public interface IQAStateProvider {
    string Id { get; }                                  // "player", "score", "level"...
    IReadOnlyDictionary<string, object> Snapshot();     // JSON-serialisable values only
  }
  public interface IQAActionSink {                       // optional, for scripted input
    bool Perform(string action, IReadOnlyDictionary<string, string> args);
  }
}
```

Providers register with `QARegistry.Register(this)` in `OnEnable` and unregister in `OnDisable`. Input should go through the game's normal input path (Input System virtual device), not by setting state directly, so QA exercises real code.

### 1.2 CLI commands (`[CliCommand]`, group `qa`)

Signature: `[CliCommand("qa", "state", "...")]`, args via `[CliArg("name", "help")]`. Each command returns a JSON **string** (the CLI prints it JSON-encoded; decode twice). Commands tagged `runtime` would also work against a built player via `--runtime <GameName>`; the reference package does not do this yet (its commands live in an Editor assembly).

| Command | Args | Returns |
|---|---|---|
| `qa state` | `--ids` (optional filter) | `{frame, time, scene, providers:{id:snapshot}, ui:{visibleRoots,[buttons]}, errors:[last N exceptions]}` |
| `qa input` | `--action <name>`, `--args k=v;k=v` | `{accepted, frame}` |
| `qa cheat` | `--name <name>`, `--args k=v;k=v`. Every game must support `pause`, `resume` and `tick n=N` (advance N logic steps) | `{ok, frame}` |
| `qa seed` | `--seed`, `--timescale` | `{seed, timescale}` (seeds `UnityEngine.Random` and `QARegistry.Rng`) |
| `qa errors` | `--since_frame` | exceptions and error logs since frame, with stack |
| `qa reset` | | reloads the first scene with the current seed |

Exceptions are collected by a `Application.logMessageReceived` hook installed by the package at load.

Cheats are compiled only in Editor and `DEVELOPMENT_BUILD`; they never ship.

## 2. Acceptance checks from the GDD

A planner card turns each GDD feature into checks, stored in `qa/checks.json`:

```json
{"schema":"factory-qa-checks/v1","checks":[
 {"id":"C1","feature":"coins","given":{"cheat":["load_scene",{"scene":"Level1"}]},
  "do":[{"input":"move","args":{"x":1},"frames":60}],
  "expect":[{"path":"score.value","op":"greaterThan","value":0}]}]}
```

The QA worker generates PlayMode tests from these checks (`Assets/Tests/QA/Generated/`), which call the same `QARegistry` the CLI commands use. Hand-written tests for the same features are allowed next to the generated ones.

## 3. QA worker loop

Every call pins `--project-path <proj>` (one Editor per worktree). CLI options (`--project-path`, `--caller`, `--format`) go **before** `--`; command parameters go after it. Anything after `--` is handed to the Editor command, so a misplaced `--project-path` silently becomes a command argument. Scripts are bash or Python, not zsh (zsh does not word-split `$CMD`).

1. **Gate.** `unity status --until-ready --project-path P --format json`. If the Editor is in Safe Mode, file a `compile` bug with `safeMode.compileErrors` and stop. `STATUS_PIPELINE_LOAD_PENDING` that does not clear means the Pipeline server never started: block as infrastructure (see section 6).
2. **Deterministic tier.** No Editor holds the project: `unity test P --mode PlayMode --report-format nunit,junit --output qa/results.xml --timeout 900` (exit 0 pass, 8 failing checks, other = infrastructure). An Editor is open: `unity command test run --project-path P -- --mode playmode --async-tests true`, then poll `unity command test status` until `status: completed`. Never close a person's Editor to make room.
3. **Live smoke** (an Editor we opened, not a user's play session):
   - `editor set_auto_tick` and `editor.playmode set_run_in_background`
   - `editor.playmode start`, then `unity status --until-ready`
   - **then** `qa seed -- --seed <seed>` and `qa input -- --action restart`. Statics reset on entering Play mode, so a seed set before `start` is lost.
   - `job wait -- --condition '{"member":"UnityEngine.Time.frameCount","op":"changed"}' --timeout 10`. A timeout means the game froze at frame 1 → bug.
   - Idle check: wait ~1.5 s with no input and read `qa state`. The game must not have progressed or failed on its own (the reference run found exactly this bug: the snake died before the first input).
   - `qa state` + `qa errors` + `capture game_view -- --source camera --output-path qa/shots/<n>.png`. Use `source=camera`: `source=screen` renders at the docked Game view's aspect and stretches it, which looks like a layout bug.
4. **Exploration** (milestones only). **Never steer in real time over the CLI**: each call costs 0.5-1 s, so by the time a second turn arrives the game has moved on (in the reference run, the snake hit the wall between two calls). Instead: `qa cheat -- --name pause`, then loop `qa state → decide → qa input → qa cheat -- --name tick --args n=1`. The decision is the agent's (LLM) or a scripted policy; `tools/qa_explore.py` is the reference loop with a greedy policy. About 3 CLI calls ≈ 2.7 s per step, so a 30-step goal takes ~80 s. Soft-lock = no progress for a bounded number of ticks (snake: a full board).
5. **Teardown, in a `finally`.** `editor.playmode stop`, `editor set_auto_tick -- --enabled false`, `editor.playmode set_run_in_background -- --enabled false`. The parameter is `--enabled`, not `--enable`. A teardown failure must not hide the original error.

## 4. Outputs and board integration

- `qa/report.json` (`factory-qa-report/v1`): per check pass/fail, seed, input log, state diffs, screenshot paths, JUnit path, engine version.
- Every failure is a review finding against the responsible file, carrying seed + input log (enough to replay with `qa reset` + the same `qa input` sequence).
- Human rulings use the existing scoped finding rulings (`won't fix`, `expected`).
- Screenshots from the smoke run can feed the existing scene-similarity gate against `docs/references.json`.

## 5. Card shape

There is no separate `qa` card type: the QA tester runs as a review stage of the final integration task (section 6). It runs all three tiers, retains `qa/report.json` and the screenshots, and reports each defect as a review finding; the Factory's repair loop, not a bug card, takes it from there.

## 6. How it runs in the Factory

- **Opt-in per run.** The root card header line `QA_TESTER: yes` turns it on. Runs without it, and runs already in progress, are unchanged.
- **Unity only.** The controller checks that PROJECT_DIR (or a folder one level below it) has `ProjectSettings/ProjectVersion.txt` (`project_policy.unity_project`).
- **Final integration only.** No small task is play-tested. The integration developer gets `INTEGRATION_QA`: install `com.unity.pipeline` and the QA hook (copied from `~/.hermes/factory-skills/worker/unity-qa/qahook`), implement the contract, support `pause`/`resume`/`tick`.
- **A reviewer like the others.** `qa-tester` is a `review` profile in the integration panel, with the `unity-qa` skill and the `QA_TESTER` card instructions. Its findings name the responsible source file, so code findings route to the fixer, and a fixer repair re-runs the QA tester (`REPAIR_REVIEWERS`). Tool gaps go to `tool_incidents` and block, never pass.
- **Setup.** `scripts/install_unity_qa.sh` installs the skill, `SOUL.md` and the hook package. The `qa-tester` Hermes profile and a `qa-tester` role in the Factory model defaults must exist, or a run that opts in fails when the stage card is resolved.

## 7. Infrastructure prerequisites (found in the reference run)

- `com.unity.pipeline` downloads only with a signed-in Unity account (`unity auth status`). Signed out, package resolution fails, the hook's Editor assembly does not compile, and the Editor offers Safe Mode. The Factory checks `unity auth status` before creating or opening a game project and blocks with a clear message if the session expired.
- After the package is added to an open Editor, its server starts only after the Editor refreshes, which needs window focus; `unity close` can be blocked by a save dialog. For unattended runs, add the package **before** the first open (`unity pipeline install` then `unity open`), and do the QA in an Editor the Factory opened itself.
- `unity recompile` can report `compilationFailed: true` with zero errors after a previous failed compile; confirm by calling a `qa` command, not by reading old `error CS` lines in `Editor.log`, which are never cleared.

## Open questions

- Ship `com.factory.qahook` as a local package in `factory_unity/qahook/` (copied in) or as a git UPM dependency?
- FPS floor and smoke duration per platform target.
- Whether exploration uses the worker's own model or a cheaper one per step.

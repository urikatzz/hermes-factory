# Project workflows v2

Version 2 introduces project planning above small, dependent task cycles. `execution_version: 2` is captured in immutable workflow revisions. Definitions without the field remain version 1 and continue through the original controller, including its original review/verification sequencing.

## Project planning

1. `factory-orchestrator` inspects the request/project read-only, retains `PLAN.md`, and records `project_scope` with `art`, `audio`, `ui`, and `ux` booleans.
2. Relevant `art-director` and `audio-director` stages retain their plans. They only read the request and scope, so both cards are created together and run concurrently. With no art or audio, it goes directly to architecture.
   The art director's plan needs a human decision before architecture starts. Once every director has finished, the project pauses as `blocked` with the plan's path as the reason; no retro runs and nothing is retired. Decide with `resume_factory_workflow.py --note`: a note beginning `REJECT:` returns the plan to the art director with the rest of the note as feedback, and the revised plan waits for a decision again; only the exact phrase `APPROVE <root id> <first 12 hex of the plan SHA256> <first 12 hex of the references digest, or none>` (optionally followed by a comment) approves that exact plan and is passed to the architect; the stop message prints the phrase. Any other note, including a recovery note, is refused and approves nothing. A recovery after the approved references changed needs `APPROVE-REFERENCES <first 12 hex of the new digest>` in the note; recovery alone never re-approves them. Audio-only projects have no such pause.
3. `architect` receives all those retained plans and writes the project architecture and `project-plan.json`.
4. There is no independent plan review: a structurally valid plan goes straight to task execution (`PLAN_REVIEW_ENABLED = False` in `project_controller.py`; the `project_plan_approved` event records `review: disabled`). The deterministic approved-reference scan at plan capture still rejects plans that forbid, defer or weaken an approved requirement. The reviewer stage, its findings and plan correction are kept behind that switch for projects already mid-flight and can be restored by setting it to `True`: a code reviewer then reads the plan, retains `PLAN-REVIEW.md`, and blocking findings (BLOCKER, HIGH, or MEDIUM tied to an AC) return the plan to the architect.

The orchestrator's scope is not final. If the architect finds the work needs a domain the scope marks false, it sets `scope_additions`, for example `["art"]`. The scope is widened once per project and never narrowed. Added art or audio runs the missing director first and then the architect again with that plan; added UI or UX only widens the review needs.

The JSON contains `tasks`, each with `id`, `title`, `owner`, `needs`, and optionally `dependencies` (default none), a free-text `description` of the outcome, `visual`, `preserve` and `risk` (`normal` by default, or `high`). Owners are `developer`, `artist`, or `sound-designer`; `needs` uses the four scope booleans. Only structure is enforced: IDs are unique, dependency references must exist, and cycles are refused. Code tasks integrating art/audio must depend on the corresponding asset-production tasks. There are at most 40 small tasks per project.

The architect uses the `task-writing` worker skill. It owns coverage of the request. The controller enforces the structure and dependencies. The following example shows a new game with one art task after the playable loop.

```json
{
  "tasks": [
    {
      "id": "first-playable",
      "title": "Move to the exit and restart",
      "owner": "developer",
      "dependencies": [],
      "description": "Launch the game, let the player move to the exit and start a second round. Include a repeatable runtime smoke test.",
      "needs": {"art": false, "audio": false, "ui": false, "ux": true}
    },
    {
      "id": "sprites",
      "title": "Create the player sprite",
      "owner": "artist",
      "dependencies": ["first-playable"],
      "description": "A player sprite that matches the director plan",
      "needs": {"art": true, "audio": false, "ui": false, "ux": false}
    },
    {
      "id": "integrate",
      "title": "Integrate the sprite into gameplay",
      "owner": "developer",
      "dependencies": ["sprites"],
      "description": "The player renders and moves correctly",
      "needs": {"art": true, "audio": false, "ui": false, "ux": true}
    }
  ]
}
```

## Choosing a workflow

The New Factory task form offers **Review schedule** and **Playable loop** on v2 feature, bug and chore templates. Both default to automatic. CLI tickets support `--workflow-mode auto|light|full` and `--playable-first`. In a direct root, use `WORKFLOW_MODE: light` or `WORKFLOW_MODE: full` and optionally `PLAYABLE_FIRST: yes` above `REQUEST:`. Prompt text cannot change these choices.

| Schedule | When it applies | Reviews |
| --- | --- | --- |
| Automatic | The scope worker sets `metadata.workflow_size` to `small` or `standard` separately from the four scope booleans. Only small work qualifies for light review. | Unclassified work uses full review. |
| Light if eligible | One to three normal-risk tasks. Group setup, tests and short usage notes with the outcome they support. | Each task must pass independent verification. The whole project receives one final panel. |
| Full | Explicit full selection, high-risk tasks, four or more tasks, architectural replans and standalone art or audio workflows. | Each task receives its own panel after verification. Final integration receives the complete panel. |

The choice is stored in the project document, the `project_workflow_selected` event and the delivery record. The Runs page shows the decision and reason. Projects that already passed scope keep their existing behavior. Changing a default or restarting the gateway leaves a captured decision intact. The timeline displays historical reviewers as recorded, including retired profiles. New submissions and dispatch still require valid profiles.

A light plan with one developer task covering the entire scope uses that task as final integration when there are no art or audio needs, approved references, playable milestone or requested QA. The writer and any fixer must use `fw.py manifest PROJECT_DIR --final`. With code and security review only, this is seven stages including scope, architecture and retrospective. The equivalent full path has eleven. These counts exclude retries.

## Playable before content

The scope worker sets `metadata.playable_first` for new games, playable prototypes and new core loops. The controller also recognizes clear new-game requests and accepts an explicit opt-in for existing projects. Routine edits to a game and standalone asset work do not need this milestone. Human approval of the art plan still comes before implementation.

The first entry in `project-plan.json` must be `first-playable`, owned by a developer, with no dependencies and no art or audio needs. Every later entry must depend on it directly or transitively. This prevents a stalled or parked gameplay task from releasing asset and polish work. A malformed plan returns to the architect for bounded correction. Replanning preserves the requirement.

The developer supplies an actual playable loop and a smoke test that drives the target runtime. The verifier reads the test, makes any independent checks needed and runs it in the fresh snapshot from the verifier's terminal. For a Node-based example, replace the smoke command with the project's own runner.

```sh
python3 "${HERMES_SKILL_DIR}/scripts/fw.py" playable "$SRC_DIR" -- node tests/play.js
```

The command must fail on broken play. Its last line is a JSON object of observed strings.

```json
{"input":"ArrowRight","before":"cell 0","after":"cell 1","outcome":"exit reached","restart":"back at cell 0"}
```

The helper checks the snapshot manifest before and after the test and writes `playable.json` to the scratch workspace. Attach it alongside `report.md` and the usual snapshot. A PASS requires one retained result with a changed state, the correct manifest, task and run, and a matching digest from a successful terminal call in the verifier's session. The controller never executes project code. The verifier remains responsible for checking that the test exercises real player controls and the intended experience.

Broken play goes through repair. Missing evidence retries the verifier. An unavailable runtime stops the task. Integration must repeat the check, including after repairs. The `project_playable_verified` event records each passed milestone. The Runs page distinguishes pending, verified and verified at delivery.

## Task execution and repairs

Dependency-ready tasks run serially because they write into one shared project directory and each writer rebuilds one cumulative manifest. Running independent tasks concurrently would need a separate workspace and manifest per task plus a merge step; that is not implemented. Every task inherits the captured director and architecture plans, dependencies, task description and model snapshot. Each task has separate stage keys, worker attempts, gate events and a bounded repair count; these live under the project root rather than creating independent untracked root cards.

Every writer goes to an independent verifier. Verification requires an explicit PASS on the matching manifest with the required checks available. Review starts only after verification. Light projects defer intermediate panels to integration.

Panels include `code-reviewer` and `security-reviewer`. One `ui-ux-reviewer` covers layout and user flows when the task needs either. Art review is a final gate on the assembled result. The sound designer and verifier run the audio lint gate, and code review covers recipes and cue sheets.

Blocking findings route to the owning specialist: art-reviewer → artist, and code/security/UI/UX findings → fixer. The verifier can declare `repair_domains: ["code", "art", "audio"]` to identify asset failures. Mixed repairs run serially and finish with a cumulative implementation manifest.

Every repair restarts verification. Within a full workflow, task reviews after repairs cover the reviewers who raised findings, the disciplines the repair touched and any reviews still owed. The repair event records `rereview`, including `integration` for light intermediate tasks. A repaired delivery always gets the complete panel again on the exact manifest being delivered.

The captured template's repair limit applies to each task and final integration separately.

A task that exhausts its repair limit stops for a human; it never goes back to the architect. The stop names the task, the unresolved findings and the options: resume with `extra_repairs` (1 to 2) and, to try a stronger model, `model_overrides` (`{"fixer": {"provider": "...", "model": "...", "effort": "high"}}`), or change the plan in a new task. A worker that thinks the plan is wrong finishes `VERDICT=BLOCKED` with a reason, and that also stops for a human; `plan_defect` is no longer a routing signal. Missing tools/environment block the workflow. After explicit recovery, `resume_factory_workflow.py` requires a human note and creates fresh verification/review evidence without consuming an implementation repair cycle. It cannot waive a defect or change scope.

## Outcomes, not criteria

The factory has no acceptance criteria. Nothing generates, numbers, tracks, maps or checks them. A task says what it must achieve in plain words (`title`, `description`); the verifier decides how to check that, records what it ran in `metadata.verification`, and reports defects as findings `F<n>|SEVERITY|file[:line]|problem`. Something it could not check is a `harness_gaps` entry (the project lacks a test or probe hook; repaired off the product budget) or, with `environment_blocked`, an `environment_gaps` entry (the run stops for the environment).

What blocks: BLOCKER and HIGH findings, and MEDIUM findings of a reader that asked for changes (`CHANGES_REQUIRED`/`FAIL`). A reader that asks for changes with no finding still blocks, with its retained report as the reason. Format never rejects work: free-text findings are kept as written, older five-field findings (`F1|HIGH|AC3|path|text`) read the same way, and a reader's extra findings are counted as truncated. Handoffs check only identity, the stage verdict, the manifest digest and (for planning stages) the attached plan.

The same rejection twice is not retried: a worker that resubmits with the same problem after being told exactly what was wrong is stopped for a human with "Repeated rejection", because the instruction, validator or tooling is the likelier cause. Recover with `--reevaluate` after fixing the cause (the kept output is re-judged without re-running the stage), `--retry-stage`, or an `extra_handoff_retries` grant.

Projects recorded before the removal are migrated when the controller loads them: each task's `acceptance` text joins its `description`, and `ac_ids`, `uncovered_acs` and repair attribution are dropped; completed work, history, budgets and approvals are kept. Verifier `ac_results` from an older handoff become findings and gaps. Stored workflow templates were moved to new revisions with `scripts/migrate_remove_acceptance_templates.py`.

## Comparing director intent to the result

Asset lint remains required, but it cannot establish perceptual approval. The art reviewer retains `comparison.json`, bound to the director PLAN's SHA256 and the reviewed implementation manifest, with expected/observed criteria, outcomes and retained evidence paths.

- The art reviewer never reviews an individual asset or task (see "Art review only at the end").
- Art tasks require rendered asset images (`rendered_asset`); final integration requires actual in-engine images (`rendered_in_engine`).
- Audio has no perceptual comparison. The audio lint gate measures files; nobody in the workflow listens to them.
- A director mismatch requires a blocking finding and `CHANGES_REQUIRED`, which routes repair to the asset producer. Conflicting or insufficient plans require human review, not a silent change to intended style or sound.

Evidence is operator/worker-retained reporting, not an independent authentication system. The controller validates identity, shape, retention and linkage, not the truth of a subjective observation.

## Approved references and authority

A human-approved visual direction is the highest authority in a project: human-approved decisions and references > GDD > style bible and architecture > implementation plan > implementation and tests. A lower layer may refine a higher one; it may never contradict, replace, defer or silently drop it. Grey-box means gameplay scope and production-asset fidelity may be simplified; everything that is implemented follows the approved composition, palette, HUD and defining visual characteristics.

A project declares its references in `docs/references.json` (or `art/references.json`). This file and the images are human-owned and are hashed when a run starts:

```json
{"schema": "factory-references/v1", "milestone": 1, "references": [
  {"id": "look", "path": "docs/look/look.png", "roles": ["visual_reference", "immutable"], "authority": "human_approved",
   "topics": ["composition", "palette", "hud", "subjects", "materials", "lighting"],
   "approved_negations": ["no cast shadows"],
   "requirements": [{"id": "V1", "text": "Hazard-stripe trim on the door", "keywords": ["hazard stripe"]},
                    {"id": "V2", "text": "Combo readout top right", "keywords": ["combo readout"], "introduced_at": 3}],
   "deferrals": [{"requirement": "V1", "until": "milestone 6", "reason": "...", "approved_by": "human"}]}]}
```

- **Roles** are a set: `visual_reference` (how it must look), `production_asset` (may ship), `immutable` (never edited), `example` (illustration only). One file can be an immutable visual reference that is not a production asset. Without a references file, an image the GDD names as the reference image (a `docs/...png` on a line mentioning "reference", "look" or "direction") is adopted as an authoritative visual reference.
- **Scoping is a human decision.** A requirement is demanded unless a human lists it under `deferrals`, or sets `introduced_at` to a milestone later than the file's human-set `milestone` (a feature that does not exist yet). Plans, the bible and milestone names never exclude anything: wording such as grey-box, placeholder, generic, flat squares or "until milestone N" next to a requirement id or keyword, in a task that carries a requirement, or declaring the whole style deferred, is an implicit deferral and is rejected.
- **Inspection with proof.** The architect, art director, plan reviewer and art reviewer must retain `reference-inspection.json` (sha256 of the exact image, the requirement ids, one concrete observation per topic) and the controller checks the worker's own session log: a successful `vision_analyze` call on each approved reference file must exist (the art reviewer must also have opened a rendered screenshot). A well-formed JSON file without those calls is sent back. The controller refuses to create these stages for a profile whose toolsets lack `vision` (the installer adds it). The scope stage never receives reference material.
- **Role-specific, image-grounded findings.** A successful vision call is necessary, not sufficient. Every observation carries a `region` (a normalised box on the image); observations must be distinct and span several cells of a 3x3 grid. Each role also writes `role_findings`, one per demanded requirement, with its own region: the art director says how the requirement is reproduced and whether by `generated`, `procedural` or `hybrid` production; the architect names the task that carries it; the plan reviewer rates it `faithful`, `weakened` or `missing` against the image (the last two need a blocking finding naming it); the art reviewer rates it `matches` or `differs` for a retained rendered screenshot (a `differs` needs a blocking finding and `CHANGES_REQUIRED`). Restating the requirement text, repeating a finding or reusing a region is refused. These checks raise the cost of generic filler and force a look across the whole image; they cannot prove the content is true, which is why the holistic judgement and the human gate remain.
- **Art plan gate.** With approved references the art plan needs a heading for how the direction is achieved, the production assets, generation versus procedural work, articulation and animation, environment/lighting/interface implementation, how rendered results are compared with the reference, and the requirements active per milestone, plus one representative mockup retained as `plan-mockup.png` (a real PNG of at least 640x360 that the director opened with `vision_analyze`). The mockup is subordinate to the reference. The human gate shows its path and the project waits for approval.
- **Traceability.** Every demanded requirement must appear in the director and architect PLAN.md and in a task's `visual` list in `project-plan.json`. A plan that does not is corrected off the replan budget.
- **Contradictions.** A deterministic scan rejects director and architect plans, task text and the style bible (`STYLE.md`, `style.json`) that forbid, defer, exclude or simplify an approved characteristic, or that use a factory mockup as the comparison target. An existing bible that does so must be amended by an artist task that carries the requirement, and is rescanned before final integration. The scan is a floor over wording, not a verdict. Findings in **operative rules** (style bible, `style.json`, task acceptance) are hard: they cannot be explained away, so the original grey-box rules can never be accepted while they stand. Findings in **plan prose** (director and architect `PLAN.md`) may be reworded or explained in a top-level `scan_explanations` list (a quote of at least 15 characters, the requirement id, an explanation of at least 40 characters). An explained candidate is not dismissed: it appears in the human approval record, and the plan reviewer must rule on each in `scan-adjudication.json` (`contradiction`, `benign` or `ambiguous`, quoting the text, with a rationale). A contradiction needs a blocking finding and returns the plan; an ambiguous one stops for a human, who accepts it with `SCAN-BENIGN <id>` in the resume note. Scan rejections have their own retry budget (3), separate from the 2 retries for malformed handoffs. The plan reviewer must still write a "Reference audit" and report contradictions as BLOCKER findings. `approved_negations` lists characteristics that are themselves negations ("no cast shadows") so they are not mistaken for prohibitions.
- **Verification.** The art reviewer's `comparison.json` cites each approved reference by sha256, carries one criterion per demanded requirement judged on real in-engine screenshots, and a `holistic` judgement of the whole against the whole (`accept` or `reject`, a written summary, a `matches|close|differs` rating per topic, and a `HOLISTIC` criterion with the same outcome). Every requirement passing does not make a rejected whole acceptable. The similarity gate is not used and no score or pixel threshold approves anything.
- **Mockups never override.** Factory-made mockups, bibles and tiles are derived evidence. They cannot be a comparison target, cannot appear as evidence for a criterion, and cannot become authoritative unless a human edits the references file.
- **Freezing.** A change to the references file or an image mid-run (including promoting a mockup or lowering an authority) stops the project for a human, who re-approves by resuming.

## Integration and retrospective

After the tasks pass, the developer assembles the project and a final verifier-first cycle checks the entire request and integrated visual and audio result. An eligible single light task includes that assembly. Only the final manifest and snapshot can be delivered.

Integration failures have an owner. A finding goes to the specialist that produces the file it names: an art file to the artist, an audio file to the sound-designer (when the project has them), anything else to the fixer. Reviewer findings and verifier `repair_domains` keep their normal routing. The developer only assembles; it never repairs. Integration does not reopen a completed task's cycle: repairs happen in the integration cycle, and a problem that needs new or different tasks goes back to the architect as a replan.

`factory-retro` runs after successful delivery checks. It writes retained `RETRO.md` with evidence, root causes, prioritized improvements, tradeoffs and validation steps. Its scratch workspace cannot change a project outcome or publish. A missing retro report cannot silently become success.

## A stopped task parks itself and its dependents, not the project

The controller works on one task at a time, picking the first unfinished task, in plan order, whose dependencies have all passed (a plan that lists a task before the task it needs
is still run in dependency order). When a task stops for a reason that concerns only that task (its stage is BLOCKED, a specification conflict, a tool defect, retries or repair budget
exhausted) and some other task can run now, the task is **parked** and the run goes on:

- The parked task keeps its whole work record (cycle, charges, extra repairs, findings, last stage) under `parked` in the project document; no budget is reset or spent, its cards stay
  blocked, no card is deleted, and it is never marked complete. A task that depends on it, directly or through other tasks, never gets a card.
- Only one task is ever worked at a time, so parking cannot create duplicate dispatches.
- When nothing runnable is left, the project stops with the exact blocking graph in `terminal.graph` (and in the reason): the parked tasks with phase and reason, every waiting task with
  what it needs and which parked task it traces back to, and how many tasks are complete. A dependency that can never be satisfied (missing or cyclic) is called out as such.
- A stop with no independent task to run keeps the old whole-project shape (the task's work stays in place and its own reason is the reason), with the waiting tasks listed.
- Stops that concern the whole project (references changed, an unavailable environment or visual capability, an infrastructure fault, the transition limit) still end the run, and so do
  failures in the final integration.

Resume is explicit. `resume_factory_workflow.py --task <id>` (decision `{"task": "<id>"}`) restores one parked task with its work record exactly as it was, and a resume from a
nothing-runnable stop restores the first parked task in plan order; the usual `--retry-stage`, `--reevaluate` and grants then apply to it, with the same limits as always. `--park` (decision
`{"park": true}`) parks the stopped task in progress of an older whole-project stop and continues with the independent tasks; it cannot be combined with a retry or a grant. A plain resume
of any other stop leaves parked tasks parked. A replan drops parked work (it belongs to the replaced generation), and the drop is recorded in the orchestration log.

## Art review only at the end

The art reviewer is **one final visual quality gate on the complete game**, not an intermediate approval stage. Permanent rules:

1. **No intermediate visual review.** `ProjectController._panel` never puts the art reviewer in a task's review panel, whatever the task changed or its risk; no asset or task is visually scored, approved or blocked, and a dependent task does not wait for one. Each task still passes its technical checks with the verifier and the code reviewers: valid files, opacity and coverage, integrity, build and tests. Artists build to the approved reference and its requirement ids, compare their own result with vision as they work, and continue.
2. **Everything is built first.** The final integration task starts only after every planned task has completed; it assembles the complete game (and builds `art/scene/scene-layout.json`, see the capture section). The architect owns completeness: every approved requirement must be owned by a task's `visual` list. A required element that no task owns, found missing by the final review, sends the project back to planning (a bounded replan, completed tasks frozen) so the legitimate planning workflow creates the task; when the replan limit is reached it stops for a human.
3. **One final full-scene review.** The final art reviewer captures the actual game with Unity, scores the whole rendered screenshot against the whole human-approved reference (minimum 80), and checks every approved requirement and the holistic judgement. A scene that still misses required elements is a preliminary composition and can never be accepted.
4. **Autonomous visual repair loop, inside the existing budget.** Below 80 (or incomplete) the reviewer ranks the differences, names the responsible assets or scene settings, and the matching workers repair (assets to the artist, scene settings to the developer); Unity captures again and the reviewer scores again. The scene ledger preserves the best verified result and rejects blind or repeated repairs. It ends at a score of 80 or more with every requirement passing, or at the existing repair budget, never extended.
5. **Unchanged.** Security checks, repair and replan budgets, approvals, guards and the 80 threshold.

## Full-scene similarity gate

A human-approved reference is one composed frame, so an isolated sprite can never be scored against it (a floor strip scored 0 for "having no characters", and the same file scored differently between rounds). With approved references, asset tasks are judged requirement by requirement with vision against the original reference, and the only similarity score is the full-scene score at final integration.

- **What is scored.** A real engine capture of the assembled scene (`scene-render.json`, `factory-scene-render/v1`: renderer, exact capture command, exit code 0, scene, screenshot sha256, size) against the original approved reference, compared at the reference's framing and resolution (`scripts/scene_score.py`, `factory_art/scene_score.py`). Pass is **80/100**; the threshold cannot be lowered. The model returns the score, a diagnosis, and ranked differences (aspect, description, impact 1-5, responsible asset or `scene settings`, an actionable repair).
- **Never fabricated.** A missing, undecodable, mis-framed (wrong aspect), byte-identical or near-identical copy of the reference, single-asset, hash-mismatched or unattributed screenshot, a failed capture, no credential, or an unusable model answer all give `status: blocked` with no score; the model is not even asked. The controller refuses a record that is not scored against a human-approved reference, whose screenshot is not the retained render, whose threshold is below 80, or whose score contradicts its status.
- **Below 80.** The reviewer reports one HIGH finding per ranked difference with the responsible asset, plus its own diagnosis and the assets that already match; the verdict is CHANGES_REQUIRED, and the controller requires the ranked differences and diagnosis. The repair card carries the score history (`scene_loop.brief`) and the artist records `metadata.scene_repair_plan`.
- **No blind loops** (`factory_dashboard/scene_loop.py`, state in `project['scene']`). A repair must carry a diagnosis of the previous failure, may change only assets the scorer blamed (anything else needs a stated reason), cannot repeat an earlier repair (same assets and instructions) without a new reason, must say it reconsidered when the score did not improve, and must restore the best verified result first after a regression. The best verified result (score, screenshot hash, asset hashes, snapshot) is always kept; a tie keeps the earlier one. A rejected plan fails the stage and costs no budget.
- **Budget.** The existing repair budget governs; it is never extended. When it is exhausted the project stops for a human with the score history, the best verified result and the remaining differences.
- **Still mandatory.** Per-requirement judgements, the holistic judgement, asset lint, opacity, integrity and every other gate.

### Unity scene assembly and capture (`factory_unity/`, `scripts/unity_scene_capture.py`, skill `unity-scene`)

The scene the gate scores is built and rendered by the game engine, not composed outside it.

- **Layout.** The integration task writes `art/scene/scene-layout.json` (`factory-scene-layout/v1`): one object per delivered asset (`Assets/` path, world position, `size_units` width, `sorting_order`, `covers` = the approved requirement ids it supplies) and a camera matching the reference's aspect and resolution. It knows nothing about any game.
- **Capture.** `unity_scene_capture.py` clones the project (sources and settings; the Library cache is cloned copy-on-write so the import is incremental) into scratch, installs the factory editor script (`factory_unity/editor/FactorySceneBuilder.cs`) in the clone only, and runs Unity in batch mode there. The project is never modified, and it works while a person has the project open in the Editor. The engine builds the scene from the layout, renders it with the project's own pipeline, and writes `engine-capture.json`.
- **Trusted record.** Python then checks every claim of the engine's account against the files before anything is written: engine version equals the project's, a real graphics device, the PNG's hash, the saved scene's hash, the layout that was built, the resolution, and each asset's hash against the project file. Only a verified capture becomes `scene-render.json` (the `factory-scene-render/v1` record plus the engine attestation, the layout hash and the completeness). The scorer and the controller both refuse a render with no matching engine attestation.
- **Completeness.** `completeness` compares the approved reference's required requirement ids (computed by the controller, never taken from the capture) with the layout's `covers`. A scene that still misses required elements, such as dummies, HUD, strobe or the seat sled, can be scored (reported as a preliminary composition test) but `final_acceptance` is false and the controller refuses to accept it, whatever it scores; it is recorded as a failed attempt whose top difference names the missing elements. Only a human deferral excludes a requirement.
- **Scoring backend.** `scene_score.py --backend auto` uses OpenRouter when a key is forwarded, else the machine's Codex login (`codex exec -i`), so no credential has to be handled. The model used is recorded in `scene-similarity.json`.
- **Workflow.** The final integration writer builds the layout and checks it; the integration reviewer re-captures independently, scores, and below 80 (or when incomplete) reports CHANGES_REQUIRED with the ranked differences. Assets named go to the artist, scene settings (placement, camera, sorting, lighting) to the developer, within the existing repair budget and the scene ledger's rules.
- **Engine script notes.** Sprites are unlit by default (`lighting: project` uses the project's 2D lights), and the first render pass only primes the renderers: in a freshly built URP 2D scene the first pass drew every sprite with the first sprite's texture, which hid every other sprite behind a nearly transparent one. A real-engine regression (`FACTORY_UNITY_REAL_TEST=1`) checks both sprite textures and the placement of a sprite with a custom pivot.

## Scope-aware start check for repairs

A repair task must be able to start when the files it is assigned to repair already differ from the baseline manifest (an earlier attempt changed them without a new manifest). `fw.py check PROJECT_DIR --expect BASELINE --owned P1,P2` accepts a difference only for the listed files; every other difference, a missing or excluded file, a baseline sha12 mismatch, or an owned list that is empty, a pattern, unsafe or not in the manifest still fails (exit 4, or 2/3 for unusable ownership). The check stays mandatory and the baseline is never rewritten. When the on-disk manifest was rebuilt since the baseline (a worker that finished BLOCKED had run `fw.py manifest`, which describes the changed files), `--baseline-tgz BASELINE_TGZ` compares the files against the baseline manifest stored in the card's baseline snapshot, verified against the expected sha12; files the rebuilt manifest added outside the owned files block, and the on-disk manifest is not touched. Cards also tell a repair that finishes BLOCKED before editing never to run `fw.py manifest` and to report the baseline as manifest_sha12. The controller derives `OWNED_PATHS` from the explicit file paths of the findings routed to that repair (a finding without a usable path owns nothing, and the card then has no `--owned`), puts the exact command on the card, and requires the worker to copy fw's `start_check` object (baseline, owned, differed, accepted, rejected) into its metadata. On acceptance the controller verifies it (accepted files must be owned and differed, the baseline must be the card's, nothing rejected, and the task must be a repair that was given OWNED_PATHS) and records it as `start_check_owned` in the orchestration log and the `project_start_check_owned` event; anything else blocks.

## Fit modes for art assets

`scripts/sprite_fit.py` has two coverage modes and verifies its own result. `--coverage opaque` is for full-bleed art (walls, floors, backdrops, bands, tiles, anything its criterion requires to cover an area): it keeps every pixel and covers the target exactly, with no background removal and no transparent padding when the aspect ratios differ (a plain fit pads, which once left a floor band opaque only in its middle). `--coverage cutout` (the default) is for isolated sprites: the flat background becomes transparent and the content is centred on a transparent canvas. `--coverage auto --hint "<asset name and criterion>"` chooses from the requirement. A fit that would erase an opaque image exits 3 with a JSON diagnosis naming the transformation, whether it is a `tool_mode` or a `generation` defect, and the supported fix, so a wrong mode is never reported as a failed generation. The artist skill and every artist card state the rule; a repair that ends `BLOCKED` with `metadata.tool_defect` is refunded from the product repair budget (at most twice per task) and recorded as `tool_defect_refund`.

## Hermes patches and updates

The Factory depends on local patches to the Hermes source (`runtime/hermes-patches`: version-controlled git patches, a manifest, and `hermes_patches.py status|apply|export`). A Hermes update resets the source tree and removes them, so the plugin checks for them when it loads (`hermes_compat.py`) and withholds its run-board support claim if they are missing. The `factory_patch_check.py` cron job records `state/factory/hermes-patches.json`, alerts once per change, pauses new intake while patches are missing, and reapplies clean patches by default (`--check-only` disables that) (never during an update, never over a conflict, never restarting the gateway). See `runtime/hermes-patches/README.md`.

## Manifest include list

`PROJECT_DIR/.factory/include.txt` may mark a line `!path` (must exist now) or `?path` (a planned output of a later task). A missing path that no earlier manifest delivered is deferred and reported as `deferred_missing`, so an early task is not blocked by a later task's output; a path an earlier manifest delivered that has vanished, a `!` path, and excluded or unsafe paths still fail. The final integration card tells the writer to build the manifest with `fw.py manifest PROJECT_DIR --final`, where every listed path must exist.

## Installation

Use the Hermes Python environment (Python 3.11+ with PyYAML):

```sh
python scripts/install_project_workflows.py --home /path/to/.hermes \
  --preview /tmp/project-workflows-preview.json
python scripts/install_project_workflows.py --home /path/to/.hermes \
  --apply-preview /tmp/project-workflows-preview.json \
  --backup-dir /path/to/new/private/project-workflows-backup
```

The preview contains hashes and affected paths, not credentials. Apply checks it is still current, backs up replaced files and the settings database privately, installs the runtime and profile-local policy bundles, adds the retro profile/skill/model setting, and creates new active template revisions. It preserves old template revisions and task snapshots. A partial filesystem install retains `prepared.json` and its backups; `applied.json` is written only after template activation succeeds.

Restart long-running gateway/dashboard consumers after installation so their imported policy code matches the installed source. Do not remove the v2 runtime while captured v2 projects exist. To return future submissions to v1, save new template revisions with `execution_version: 1`; do not restore an old database over current snapshots. Consistent board/settings backups are required for disaster recovery.

## Tool incidents versus blocked work

A refused command is an incident, not automatically a blocked task. Workers record each one in `tool_incidents` (`command`, `reason`, `required`, `resolved`, `alternative`, `affected_criteria`). The controller blocks only on an unresolved required tool, or an unresolved incident that names an affected criterion; resolved and optional incidents continue and stay in the retained evidence. Malformed incident evidence stops the project for human review instead of being ignored. Results without `tool_incidents` keep the legacy rule: any non-empty `blocked_tools` blocks. The logic is `factory_dashboard/tool_incidents.py`, used by the handoff validator, the gate and the project controller.

## Human decisions, constraints and recovery

- **Handoff-retry grant.** A stage that exhausted its handoff, scan or plan-correction retries stops for human review. `--decision-file` with `{"extra_handoff_retries": N}` (1 to 3, with a note, only when a budget is exhausted) gives those budgets N attempts back and resumes the same run: approvals, the approved plan and all other state are kept, and the grant is recorded in the orchestration log. It waives no gate. The retry message now states the exact summary header and artifact-path rules.
- **Waivers.** `resume_factory_workflow.py --decision-file` accepts `waivers` (one path or narrow glob, optionally one reviewer and claim terms, plus a reason; an `ac` field in an older decision file is ignored). The finding keeps its original text in the gate record and on the waiver's audit trail; global waivers are rejected.
- **Structured constraints.** Plans may list top-level `constraints` and per-task `preserve`; a decision may add more. Kinds: `immutable` (paths), `palette` (`colors`), `layout`, `architecture`, and `behavior` (`rules`), each with an optional `paths` scope. Every task card carries them with their ids.
- **Specification conflicts.** A finding that can only be fixed by breaking a constraint is a specification conflict, not a defect. Mechanically: a finding on an immutable path. Reviewers and fixers report `spec_conflicts` (`constraint`, `reason`, `finding`). When relevant constraints exist, a read-only conflict check by a code reviewer runs before any repair is dispatched. A conflict stops the project for a human and spends no repair budget.
- **`extra_repairs`** (0 to 2, in a decision) grants that many additional repair cycles to the task in progress only.
- **Handoff recovery.** A malformed worker handoff retries only that stage, at most twice, with the exact reason, the required identity and the valid part of the previous result; retries exhausted escalates to human review. A missing or foreign run is never retried.
- **Repair budgets.** A repair that answers a genuine defect (a failed criterion or check, any finding) is a product repair and consumes the captured repair budget. A repair that answers only a verification-harness failure (`unverified:harness`) is an orchestration recovery with its own budget of 2; it can never exhaust the product budget. Every repair is recorded on the task as a charge (`work.charges`, event `project_repair_charged`); handoff retries, plan-validation retries and human resumes are logged under `orchestration_log` and charge nothing. An exhausted budget always stops the task for a human. A decision may grant `extra_repairs` (0 to 2, current task only) and `model_overrides` (up to 4 profiles, each `{provider, model, effort}`), which later stages of that profile use for this project; the catalog validates the model when it is used, the snapshot stays immutable, and the choice is recorded as `human_model_override`. `on_exhaustion` is accepted for old decision files and has no other effect.
- **Plan validation versus architectural replans.** A plan that fails structural validation (missing fields, tasks without numbered criteria, bad IDs, owners or dependencies, a cycle) goes back to the architect with every error and the required schema, at most twice, and spends no replan. Still invalid after that, the project stops for a human. The remaining architectural replans (a style bible that contradicts an approved reference, and the review stage when it is enabled) are bounded by `MAX_REPLANS`; a decision may grant `extra_replans` (one per decision) whose grant, reason and consumption are kept under `replan_grants`. A stage that finishes `BLOCKED` stops for a human, whatever `plan_defect` says.
- **Plan correction (separate from architectural replans).** Plan review classifies each finding (`finding_classes`) as a localized `correction` (wording, metadata, consistency) or `architectural`; unclassified means architectural, and a decision can classify the current findings by id (`plan_correction: ["F1"]`). If every blocking finding is a correction, the architect corrects the approved plan in place (at most 2 attempts per plan generation, accounted under `plan_corrections` and `orchestration_log`, never against the replan budget). The correction is checked mechanically: it must validate structurally, change no task, owner, dependency, need, risk or acceptance criterion (only `preserve` and constraints may differ), and keep every hash-like integrity baseline of the approved plan text (current values are reported beside them, never in place of them). A focused review then checks only the listed findings and the requirements they touch. A correction that fails twice stops for a human. A correction that changes architecture or acceptance criteria is not accepted as a correction: it becomes an ordinary architectural replan (full plan review, normal replan budget, logged as `plan_correction_escalated`), and only an exhausted replan budget stops for a human (grant `extra_replans` and resume with `--reevaluate`).
- **`retry_stage`** (decision key, or `resume_factory_workflow.py --retry-stage`, with a note) re-runs only the stage the project stopped on, including a `human_review` stop. A new `evidence_retry` row supersedes the stopped one; the earlier row, its result, every accepted stage, the approvals and the replan counts are kept. It is bounded to 2 per stage and cycle (`stage_retries`), refused while that stage is still running, logged as `human_stage_retry`, and cannot be combined with `--reevaluate`. Use it when the cause was tooling that has since been corrected; `--reevaluate` would reuse the stage's old `plan_defect` and stop again.
- **`--reevaluate`** re-judges existing stage evidence under the current rules without re-running stages, and also resumes a `human_review` stop.
- **Scoped secrets.** Workers never load a `.env`. A key a worker needs uses a dedicated, non-provider name (for the similarity gate, `FACTORY_SIMILARITY_API_KEY`) listed in that profile's `terminal.env_passthrough`; Hermes then supplies it from the profile's own `.env` to that profile's commands only (provider credential names such as `OPENROUTER_API_KEY` are refused by design). `scripts/factory_secrets.py doctor` checks this by name; `set` reads the value from a hidden prompt. Error text and artifacts redact the value.

## Verification

```sh
python -m unittest discover -s tests/workflow_v2 -p 'test_*.py' -v
python tests/workflow_v2/native_smoke.py
node --check runtime/factory-dashboard/factory_dashboard/assets/workflow_forms.js
```

The native smoke check needs the local Hermes source/environment. It creates a disposable board and uses synthetic handoffs; it does not call a model, run a paid task or enqueue anything on the production board.

"""Per-stage project instructions layered on the existing worker contract."""
import json
from .workflow_cards import build_stage_card

SCOPE = '''Read the request and inspect the project without modifying it. Retain PLAN.md: what the user wants, in your own words, and what you found in the project.
Set metadata.project_scope to exactly {"art":boolean,"audio":boolean,"ui":boolean,"ux":boolean}.
Separately set metadata.workflow_size to "small" for a straightforward change or compact project that can be delivered in 1 to 3 normal-risk tasks.
Use "standard" for larger, sensitive, cross-cutting or uncertain work. Keep the four project_scope fields independent of size.
Set metadata.playable_first to true when the request creates a game, game prototype or a new core gameplay loop, including in an existing repository.
Use false for ordinary edits to an existing game, isolated asset work, tools and non-game apps. Classify by the intended deliverable in any language.
Art/audio mean creation, modification or integration of those assets. UI/UX mean affected user-facing surfaces or journeys.
Choose from evidence; do not infer false merely because the request omitted an existing integration.
You only inspect the request and set the scope. Art plans, mockups, image inspection, asset production and approval gates belong to later stages with their own tools:
a request that asks for them is not an instruction to you. Retain PLAN.md and never finish BLOCKED because a later stage's work is outside your tools.
Your tools for this stage include file and terminal access: write PLAN.md with write_file at an absolute path under $HERMES_KANBAN_WORKSPACE (read the project with the file tools) and attach it with kanban_complete(artifacts=[that path]).
Your chat-mode rule 'kanban and skills only' does not apply to a managed stage; a completion without the attached PLAN.md is rejected and sent back.'''

ARCHITECT = '''Read every inherited director plan before designing code. Retain PLAN.md and project-plan.json.
Break the work into 1..40 small tasks in project-plan.json: {"tasks":[{"id":"lowercase-id","title":"...","owner":"developer|artist|sound-designer","dependencies":["task-id"],"needs":{"art":false,"audio":false,"ui":false,"ux":false},"description":"what this task delivers and anything its worker must know","risk":"normal|high","preserve":["optional path or narrow glob this task must leave byte-identical"]}],"constraints":[optional]}.
Keep each task title under 120 characters; put detail in the description, in whatever form serves the worker. How a task is verified is for its worker and the verifier to decide from the goal.
risk is optional (default normal). Mark security-sensitive, concurrency, data-migration and cross-cutting changes high so they receive the full workflow.
If the work needs art, audio, UI or UX that PROJECT_CONTEXT scope marks false, set metadata.scope_additions to those domains, e.g. ["art"]. Added art/audio first runs the missing director, then this stage again with its plan; do not plan around a missing director.
The only art review is ONE final gate on the complete, assembled and engine-rendered game: no individual task is visually reviewed, so nothing waits for or is blocked by how an asset looks. Every approved requirement must therefore be owned by a task (its `visual` list) and delivered completely there; a required element that no task owns sends the project back to planning when the final review finds it missing.
For asset tasks state the world size and placement or scale reference where the plan or the approved reference gives them; an unspecified pixel size is an implementation decision for the artist, not a gap to fill and not a new mandatory field.
Before writing tasks, load the task-writing skill. Together the tasks must deliver everything the user asked for; nobody checks the plan before tasks start, so that is on you.
Asset tasks precede code tasks that integrate their output: declare those dependencies explicitly.
Plans must preserve the directors' asset paths, visual and audio intent, and code integration contracts.
The engine checks the final assembled product against the request. A single light change can also serve as final integration. No code or asset writes in this stage.'''

LIGHT_PLAN = '''Aim for 1 to 3 coherent tasks. Group setup, tests and usage notes with the working feature they support.
Keep one straightforward change in one developer task covering the full scope. Split by playable or usable outcomes.
If more tasks or high-risk work are needed, plan them honestly. The controller will use the full workflow.'''

PLAYABLE_PLAN = '''The first task must have id "first-playable", owner "developer", dependencies [] and needs.art and needs.audio both false.
It must launch on the intended platform. Include just enough setup, a real player control, visible state change, an objective or consequence and restart or repeat play.
Include a repeatable smoke test. Use the approved direction for what is visible. Keep new asset production, additional content, component polish and documentation for later.
Every other task, including every asset producer, must depend on first-playable directly or transitively. Maintain this loop through integration.'''

PLAYABLE_WRITER = '''Deliver a runnable gameplay loop on the target platform. A player must be able to act, see the game respond,
reach a meaningful outcome and restart or repeat. Include a short, repeatable smoke test and launch instructions in the manifest.
Exercise the real controls and runtime. A build, menu or isolated logic test leaves the loop unverified.
Have the smoke test exit nonzero on failure and print a final single line of JSON with observed strings for input, before, after, outcome and restart.'''

PLAYABLE_VERIFY = '''Before PASS independently exercise the gameplay loop in the snapshot. Use the terminal to run
`fw.py playable ABSOLUTE_SRC_DIR -- COMMAND [ARGS]`, where ABSOLUTE_SRC_DIR is the src_dir from fw.py snapshot in $HERMES_KANBAN_WORKSPACE.
The helper runs COMMAND there. Inspect the test and adapt it in scratch if necessary. Launch the real target, send actual player input, assert a visible state
change, reach an outcome and restart or repeat. Fail the test on broken behavior. A screenshot or a successful build alone is insufficient.
End stdout with one JSON line of nonempty observed strings, e.g. {"input":"ArrowRight","before":"cell 0","after":"cell 1","outcome":"exit reached","restart":"back at cell 0"}.
Attach the helper's playable.json along with report.md and the usual snapshot. Run this again after repairs and at integration.
If gameplay is broken, return FAIL with an actionable finding. If a required runtime is unavailable, report the environment gap.'''

REPLAN = '''This is a revision of the earlier plan; PROJECT_CONTEXT.replan gives the reason, the failing task and its findings.
Load the task-writing skill first. Correct the plan defect: fix a wrong or unclear task, split oversized tasks, add missing tasks or dependencies.
Tasks in PROJECT_CONTEXT.completed_tasks already passed and cannot change: keep each of them in project-plan.json as your earlier plan defined it.
The Factory keeps its own recorded version of a passed task, including any amendment it made. Put new work in a new task.
Do not lower what a task must deliver merely so failing work passes; do not change director intent.
A revision inherits nothing from the earlier round's files: write PLAN.md, project-plan.json and reference-inspection.json again in full, including the top-level "role_findings" of reference-inspection.json (one "carry" entry per approved requirement), and set metadata.cycle to the cycle in your card header.'''

APPROVED_REFERENCES = '''Approved references. PROJECT_CONTEXT.approved_references lists human-approved visual references (path, sha256, roles, requirement ids V*, any
human-approved deferrals). Authority order, highest first: human-approved decisions and references > GDD > style bible and architecture > implementation
plan > implementation and tests. A lower layer may refine a higher one; it may never contradict, replace or silently drop it. A style bible rule, plan
step or task that forbids, defers or excludes something an approved reference shows is a defect in that lower layer, never a reason to
build less. Roles: visual_reference = how the game must look (authoritative); production_asset = may be shipped; immutable = never edited; example =
illustrative only. One file can be an immutable visual reference and still not a production asset: "do not ship it" never means "do not follow it".
Milestone semantics: grey-box means gameplay scope and asset fidelity may be simplified; everything that is implemented now follows the approved reference's
composition, palette, HUD and defining visual characteristics, and "grey-box", "placeholder", "generic" or a milestone name next to a requirement is an implicit
deferral that is rejected. Only a human decision recorded in approved_references postpones a requirement: a listed deferral (approved_by human) or an
introduced_at milestone later than the human-set milestone (a feature that does not exist yet). Nobody else may. A factory-made mockup, bible, tile or
screenshot is derived evidence: it is never the comparison target, never replaces the original reference, and only a human editing the references file can change that.
The approved image is the primary visual authority. The written requirements describe important characteristics; they are not an exhaustive replacement for the image,
and the absence of a characteristic from them is never permission to disregard it. Passing every requirement is necessary but not sufficient: the result must keep the
reference's overall composition, proportions, art direction, visual density, atmosphere and identity. Never substitute grey-box, placeholder artwork or simplified geometry
for the approved direction.'''

ROLE_FINDINGS = dict(
    achieve='''Role findings (art director): for each approved requirement id add {"kind":"achieve","requirement_id":"V1","finding":"what the image shows for it and exactly how the game will reproduce it","subject":"generated"|"procedural"|"hybrid","region":[x,y,w,h]} (generated = image-generation assets, procedural = built in code or the engine).''',
    carry='''Role findings (architect): for each approved requirement id add {"kind":"carry","requirement_id":"V1","finding":"what the image shows for it and why this task delivers it","subject":"<id of a task in project-plan.json whose \"visual\" list contains it>","region":[x,y,w,h]}.''',
    plan_check='''Role findings (plan reviewer): for each approved requirement id add {"kind":"plan_check","requirement_id":"V1","verdict":"faithful"|"weakened"|"missing","finding":"what the image shows and how the plan's tasks and bible reproduce, weaken or omit it","region":[x,y,w,h]}. A weakened or missing requirement also needs a BLOCKER or HIGH finding that names its id.''',
    render_check='''Role findings (art reviewer): for each approved requirement id add {"kind":"render_check","requirement_id":"V1","verdict":"matches"|"differs","subject":"<name of a retained rendered screenshot>","finding":"what the reference shows there and what the screenshot shows","region":[x,y,w,h]}. A differs verdict needs a BLOCKER or HIGH finding naming the id and the verdict CHANGES_REQUIRED.''')

ART_PLAN = '''Art plan content (the human approves this before anything is built). PLAN.md needs a markdown heading for each of: how the approved visual direction will be achieved; the
production assets that must be created; which assets need image generation versus procedural implementation; how characters or subjects are articulated and animated
(say so if there are none); how environment composition, lighting and the interface are implemented; how the final rendered result will be compared with the approved
reference (real in-engine renders, requirement by requirement plus a holistic judgement, no score or threshold); and which requirements are active at each milestone
(use the introduced_at and milestone values in approved_references; do not invent scoping). Also produce ONE representative mockup of the intended result: generate it
in your scratch workspace with the image-generation tool as plan-mockup.png (at least 640x360), open it with vision_analyze next to the approved reference, say in PLAN.md
under a "Representative mockup" heading what it shows and where it differs from the reference, and retain it as a completion artifact. The mockup is subordinate to the approved
reference: it is a proposal for the human to judge, never a comparison target.'''

ART_MOCKUP = '''Representative mockup (required on every run, approved references or not). The human approves your plan by looking at it, so produce ONE
representative mockup of the intended result: generate it in your scratch workspace with the image-generation tool as plan-mockup.png (a PNG of at least 640x360 that shows
the real game screen as you plan it), open it with vision_analyze to check it, describe it in PLAN.md under a "Representative mockup" heading, and retain it as a completion
artifact next to PLAN.md. A plan without it is sent back. The mockup is a proposal for the human to judge. Once the human approves your plan, and only when the project has
no approved reference images, the final review scores the finished game's screen against this mockup, so draw the real screen the game will show (its framing, layout, HUD,
palette and proportions), never an idealised poster.'''

INSPECTION = '''Mandatory reference inspection: before you plan, decide or judge anything visual, open every approved reference image yourself with
vision_analyze (a path or a hash is not an inspection). Retain reference-inspection.json: {"schema":"factory-reference-inspection/v1","references":[{"id":"<ref id>",
"path":"<path>","sha256":"<the sha256 in approved_references>","tool":"vision_analyze","requirement_ids":["V1",...every id of that reference],
"observations":[{"topic":"<each of the reference's inspect_topics>","observation":"what the image actually shows, at least one concrete sentence per topic","region":[x,y,w,h]}]}],
"role_findings":[...]} (role_findings is a TOP-LEVEL key of the JSON object, a sibling of "references", not inside it; a file without it is rejected) where region is the part of the image the observation is about, as fractions 0..1; observations must point at different parts (at least three cells of a
3x3 grid) and no two share a region. Your role also writes role_findings (below), one per approved requirement, each with its own region.
Attach it as a completion artifact. The controller verifies your session log: a successful vision_analyze call on each exact reference file must exist, so a
correctly formatted JSON file without the tool calls is rejected. If you cannot open images, finish BLOCKED with blocked_reason naming the missing vision capability; never guess.'''

VISUAL_TRACE = '''Visual traceability: every approved requirement (V ids in approved_references, minus human-approved deferrals) must appear in PLAN.md, in the style
bible rules it affects, and in the "visual" list of the task in project-plan.json that delivers it.
If the existing style bible (art/style/STYLE.md) forbids, defers or excludes anything an approved reference shows, plan an artist task that amends it:
list the contradicted ids in its "visual", and name the bible path in its title or description. Never carry a contradicting rule forward.'''

REFERENCE_AUDIT = '''Reference audit (mandatory): compare each derived rule and task with the approved references and the GDD. Every rule, step or
task that forbids, defers, excludes or weakens something an approved reference shows is a BLOCKER finding "contradicts <V id>: <rule>" with
finding class architectural. Write the audit as a "Reference audit" section of PLAN-REVIEW.md listing each requirement id and where the plan carries it.
The controller also runs a deterministic contradiction scan over operative rules (style bible, style.json, task titles and descriptions): a rule it flags cannot be approved.
Scan adjudication: PROJECT_CONTEXT.explained_scan_candidates lists lines of plan prose the scan flagged and the author explained (id, text, explanation). Rule on every one in a retained
scan-adjudication.json: {"schema":"factory-scan-adjudication/v1","adjudications":[{"id":"<id>","verdict":"contradiction"|"benign"|"ambiguous","quote":"<15+ characters of the flagged text>",
"rationale":"<40+ characters, judged against the approved image and the surrounding text>"}]}. A contradiction also needs a BLOCKER/HIGH finding naming the id; ambiguous goes to the human.'''

INTEGRATION_QA = '''This run has a QA tester. Make the game testable before you finish: add the com.unity.pipeline package (`unity pipeline install
--project-path <unity project>`) and the Factory QA hook package com.factory.qahook (copy the folder ~/.hermes/factory-skills/worker/unity-qa/qahook to <unity project>/Packages/com.factory.qahook if the project lacks it).
Every gameplay object that holds player-visible state implements Factory.QA.IQAStateProvider and registers with QARegistry; player input goes
through one method that also implements Factory.QA.IQAActionSink, and that sink supports the cheats pause, resume and tick n=N (advance N logic steps).
Use QARegistry.Rng for gameplay randomness. A game that only starts on the first input must not advance or fail before it.
'''

QA_TESTER = '''You are the QA tester: play the integrated Unity game and try to prove it does not work. Follow the unity-qa skill; drive Unity only through the
`unity` CLI (never MCP, never by editing scene, prefab or asset files), and pass --project-path PROJECT_DIR on every call.
Run, in order: preconditions, the deterministic tier (PlayMode tests for the behaviour the request and the tasks describe), the live smoke tier
(the game advances, does not progress or fail before the first input, no exceptions), then exploration with the game paused and stepped one tick at a time.
Always restore the Editor in a finally (playmode stop, set_auto_tick --enabled false, set_run_in_background --enabled false).
Report each defect as a finding against the source file responsible, e.g. F1|HIGH|Assets/Scripts/Player.cs|snake dies before the first input (seed 42, steps: ...),
with the seed and input log needed to reproduce it. Retain qa/report.json and the screenshots as artifacts.
A game without the QA hook (no `qa` command group) is a finding against the integration (BLOCKER, path Packages/manifest.json), not a pass.
An Editor that will not start, a signed-out Unity account or an unreachable Pipeline server is a tool gap: report it in tool_incidents, never as a pass.
'''

APPROVED_COMPARISON = '''Approved-reference comparison. Judge the real rendered result against the ORIGINAL approved reference images (never against a factory mockup),
requirement by requirement. No per-asset similarity score exists here: an isolated sprite is never scored against the reference scene. In comparison.json add "references":[{"id":"<ref id>","sha256":"<sha256>"}]
for every approved reference, and one criterion per approved requirement whose "rule" starts with its V id (for example "V2: ..."), with expected = what the
reference shows and observed = what the retained screenshot shows. Retained screenshots must be real in-engine renders for final integration. Also judge the WHOLE:
open the reference and the screenshots side by side with vision_analyze and add "holistic":{"verdict":"accept"|"reject","summary":"at least 120 characters on how the
whole screenshot compares with the whole reference: would the human who approved it recognise this as the same game?","dimensions":{<each of the reference's inspect_topics>:
"matches"|"close"|"differs"},"screenshots":[retained screenshot names]} and exactly one criterion whose rule starts "HOLISTIC" with the same outcome as the verdict.
Every requirement passing does not make the result acceptable: reject when the overall result does not read as the approved look. Never cite a factory mockup.'''

PLAN_REVIEW = '''Review the architect's PLAN.md and project-plan.json against the request, scope and inherited director plans. Read-only.
Check: the tasks together deliver everything the request needs; tasks are small, clear, correctly owned and ordered; dependencies are complete;
director asset paths and intent are preserved; scope booleans are right.
Retain PLAN-REVIEW.md. Report defects in metadata.findings as "F<n>|SEVERITY|task-id|problem and required change".
BLOCKER/HIGH return the plan to the architect; use MEDIUM/LOW/NIT for suggestions.
Classify every finding in metadata.finding_classes {"F1":"correction"|"architectural"}: correction = a localized wording, metadata or consistency defect
that can be fixed without changing any task, owner, dependency or need; architectural = anything else. When unsure, say architectural.
Finish DONE; this stage creates no plan of its own.'''

PLAN_CORRECTION = '''Targeted plan correction (not a replan). The findings below are localized wording, metadata or consistency defects of the approved plan.
Correct only what they name, in PLAN.md and in project-plan.json constraints; keep every valid part. You must NOT change any task, id, title, owner, dependency,
need or risk, add or remove tasks, or weaken anything. Integrity baselines (hashes, sizes) already in the plan stay exactly as they are,
labelled as the baseline; report corrected or current values separately, measured from disk read-only, never in place of the baseline. Re-attach PLAN.md and
project-plan.json (tasks unchanged) and finish DONE.'''

PLAN_CORRECTION_REVIEW = '''Focused plan-correction review (read-only). Check ONLY (1) that each listed finding is resolved by the corrected PLAN.md and project-plan.json, and
(2) the parts directly affected by the correction (the tasks and sections the findings name). Do not reopen unrelated parts of the plan and do
not raise new wording nits. Retain PLAN-REVIEW.md. Report in metadata.findings, as "F<n>|SEVERITY|where|problem", only a listed finding that is still unresolved
or a defect the correction itself introduced. Set metadata.plan_defect if the correction changed the architecture. Finish DONE.'''

SUPERSEDED = '''Earlier attempts of this stage ({ids}) are superseded. Their verdicts and MANIFEST values do not describe the current state, and the "Recent work" list in your context may still show them as DONE. Only the BASELINE and MANIFEST fields in this card's header apply: BASELINE none means there is no baseline to check, so never run fw.py check --expect with a manifest taken from an earlier attempt or from a "Recent work" entry. Work from the files as they are now.'''

WRITER_GATES = '''failed_checks and checks_failed are only for a check that ran against what this task delivers and failed. A command that cannot run on the frozen copy because it lacks what the command needs is not applicable: do not run it, or if you did,
record it in residual_risk and never in failed_checks. That covers gates that need the whole checkout (Unity compile, EditMode and PlayMode tests, "Not a Unity project"), dependency audits with no package.json or lockfile (npm audit
exiting ENOLOCK), and any tool or editor that is not installed or not part of the manifest. These are writer or publisher gates: confirm the writer's own recorded result in checks_run where one exists. Run a gate on the frozen copy only when that copy
is a complete project (its include list carries the files the gate needs). A real failure on delivered files is still a failed check.'''

CONTINUES = '''This card continues from the files the superseded attempt left on disk. Its MANIFEST and BASELINE are the manifest that attempt reported, so the start check passes only if nothing else changed. Keep what is correct and fix forward; undo only what contradicts this card.'''

STYLE_CHANGED = '''The completed task {id} amended the style bible under art/style/, so the style_sha256 recorded in PLAN.md predates it and must not be used as --expect-style-hash.
If your stage runs the art lint gate, take the expected hash when your stage starts: run art_lint.py PROJECT_DIR --style-hash before you write anything, use that value for --expect-style-hash, and record it in metadata.style_sha256.
A verifier or reviewer on the frozen copy uses the style_sha256 the writer recorded. The gate still fails if art/style changes during the stage.'''

INSPECT_PATHS = '''Open exactly these absolute paths with vision_analyze: {paths}. They are the originals in PROJECT_DIR (reading them there is allowed; zoom crops of an original are fine).
Do not open a copy of an approved image: a copy in a frozen snapshot (src-<sha12>/...), your scratch workspace or an evidence folder is deleted before the stage is checked, so the call cannot be verified and the inspection is rejected, even when the copy is byte-identical.'''

REVIEW_SCOPE = '''Scope of this review: only the requirement ids in this task's visual list ({ids}). Write {kind} findings and one comparison.json criterion per requirement, and declare required tool incidents, only for those ids (the HOLISTIC criterion and holistic judgement stay). The other approved requirements belong to other tasks
and to the final integration, which reviews all of them with in-engine Game-view screenshots; an in-engine render of them is not required of this stage, so it is not a tool incident. Still inspect the whole reference image.'''

OWNED_CHECK = '''Start-of-stage check for this repair: OWNED_PATHS {owned}. The authoritative baseline manifest for this check is {expect}; it overrides the BASELINE in this card's header if they differ (a superseded attempt may have changed the header). Run `fw.py check PROJECT_DIR --expect {expect} --owned "{owned}"{tgz}` (still mandatory; --owned is exactly this list, never more).{rebuilt} A file you are assigned to repair may differ from the
baseline manifest because an earlier attempt already changed it; that is accepted and recorded. Any other difference, a missing file, or a baseline sha12 mismatch still fails: finish BLOCKED with the output. Copy the `start_check` object from fw's output into your metadata.start_check unchanged.
OWNED_PATHS governs only this start check, never what you may edit: change every file the findings need, also files not listed here.
If you finish BLOCKED before you edited anything, never run `fw.py manifest` (it would overwrite the baseline manifest on disk); report the BASELINE value as manifest_sha12.'''

ART_FIT = '''Fit mode (required for every asset you fit): choose it from what the asset is for. Full-bleed art (a wall, floor, backdrop, band, tile, or anything that must cover an area) is fitted with
`sprite_fit.py ... --coverage opaque`: every pixel is kept and the target is covered exactly (no background removal, no padding). An isolated sprite (character, prop, door, platform, glyph, effect) keeps the default
`--coverage cutout`. If unsure use `--coverage auto --hint "<asset name and what it is for>"`. After the fit read its JSON (`opaque` must be 1.0 for an opaque asset, and the size the class size) and look at the result with vision_analyze.
A fit that erased or padded a required property is a TOOL-MODE error, never a failed generation: use the supported option the tool names (it exits 3 with the fix) and do not finish BLOCKED for it. For a cutout also read FIT's `edge_contact` (all false) and `fragment_count` (0): clear stray groups with --drop-fragments-below <px> and keep --margin so the sprite is never cropped at an edge; the verifier fails a cropped edge or a stray fragment.
Before you say a tool cannot do something run it with
--help and try its supported options. Only if a tool still destroys a required property after its supported options, finish BLOCKED with metadata.tool_defect set to one sentence naming the tool, the exact command and flags tried and the property measured.'''

PLAN_BLOCKED = '''If the task itself is wrong or contradicts the request or an approved constraint, say so: finish VERDICT=BLOCKED with blocked_reason naming the
contradiction and what would resolve it, and metadata.plan_defect with one sentence on the plan defect. Do not quietly deliver less than the request needs.
An ambiguity you can resolve sensibly from the request, the plans and the project is yours to resolve: decide, record the decision in your report, and finish the work.'''

PLAN_FINDING = '''If the task itself is wrong rather than the implementation, say so in a finding that names the task and set metadata.plan_defect. Repairs are bounded; when the limit is
reached the project stops for a human, who decides.'''

PREPARE_OUTPUT = 'Create PLAN.md with your plan and a Manifest include list. Attach PLAN.md; do not modify PROJECT_DIR.'
PREPARE_CONTRACT = ' Include .factory/PLAN.md and .factory/include.txt in the manifest contract; PLAN.md is the retained attachment and .factory/PLAN.md is its implementation destination.'

DIRECTOR = '''Read the request and inherited scope. Retain PLAN.md with your direction, target asset paths,
style bible references, integration constraints, and how the final result will be compared.
Art: include visual references and specify intended in-engine appearance. Every asset class needs at least one reference image in the style bible: review scores each render against it and blocks below 80% similarity. Audio: specify audible intent and listening examples.
Read any existing bible without changing its approved rules. If the required bible is absent, propose a style-bible creation task
before asset production, with class limits and references; do not require a separate preexisting project.
Do not approve the assets or implement them in this planning stage.
A human must approve the art director's plan before architecture starts. If PROJECT_CONTEXT.human_feedback is present,
a human rejected the previous plan: revise it to address that feedback.'''

TOOL_INCIDENTS = '''Tool incidents: when the safety guard refuses a command or a tool is missing, first use an approved alternative that gives the same
evidence (file tools, a script file, a narrower command). Record every refusal, resolved or not, in metadata tool_incidents:
[{command, reason (safety_guard|missing|timeout|other), required (true if the stage cannot establish its result without it), resolved (true only if the
alternative produced the evidence), alternative (what worked, else ""), affects (optional: what it kept you from checking)}]. Only an unresolved required tool
is blocked work: also list it in blocked_tools (a verifier also sets environment_blocked). A resolved or optional incident never is.'''

SPEC_CONSTRAINTS = '''Approved constraints: PROJECT_CONTEXT.constraints lists the requirements the plan and the human fixed, each with an id and a kind
(immutable paths, palette, layout, architecture, behavior). Respect all of them. Before you implement a repair, check that it
does not violate any constraint. If satisfying a finding would, do not implement it: finish VERDICT=BLOCKED with blocked_reason naming the
constraint and metadata spec_conflicts [{"constraint":"c_xxxxxxxx","reason":"...","finding":"profile:F1"}]. If a finding you raise can only be
fixed by violating a constraint, still report it, and add the same spec_conflicts entry so a human decides instead of the repair budget being spent.'''

CONFLICT_CHECK = '''Specification conflict check (read-only; no code, no project changes). The findings below block this task. For each finding decide whether
every way of fixing it would violate one of the listed approved constraints. Report only genuine contradictions: a finding that can be fixed
within the constraints is NOT a conflict. Retain a short report.md. Complete with verdict NO_BLOCKING_FINDINGS and no findings. Put each genuine
contradiction in metadata spec_conflicts [{"constraint":"<id from the list>","reason":"why the fix must violate it","finding":"<finding text start>"}],
or an empty list. Use only constraint ids from the list.'''

COMPARISON = '''Compare the actual result against the inherited director plan, in addition to lint and normal review.
For art tasks retain rendered asset images; for final integration retain actual in-engine screenshots.
If perception is unavailable, record it as an unresolved required tool incident (blocked_tools) in the retained report; do not approve.
Retain comparison.json with exactly: schema="factory-comparison/v1", plan_sha256=<director PLAN hash>,
manifest_sha12=<reviewed manifest>, mode="rendered_asset" (art task) or "rendered_in_engine" (final art),
source="tool"|"human", outcome="pass"|"fail", criteria=[{rule,expected,observed,outcome:"pass"|"fail"}],
evidence=[absolute retained image paths]. Include the comparison file and all cited evidence as completion artifacts.
For a mismatch report actionable findings naming the asset file and CHANGES_REQUIRED so the engine invokes the artist.
An unclear or contradictory director plan requires human review; never silently redefine intent.'''

SCENE_GATE = '''Full-scene similarity gate (mandatory, blocking, pass is 80/100). Score the COMPLETE assembled scene against the COMPLETE approved reference, never an isolated sprite.
1. First `fw.py check PROJECT_DIR --expect <this review's manifest>`, then capture the scene yourself (never trust the writer's capture): `python3 $HOME/.hermes/factory-skills/worker/unity-scene/scripts/unity_scene_capture.py --project PROJECT_DIR
   --layout art/scene/scene-layout.json --out <your workspace>/scene --required {required}`. It builds a real scene from the layout in an isolated clone, renders it with the game engine at the layout's resolution (which must match the reference's framing),
   and writes scene.png and scene-render.json with the engine's own attestation and the scene's completeness. The screenshot must be a real engine render: never an image you generated or painted, never the reference, never a single asset.
   If the layout is missing or the capture exits 3, no scene exists: finish CHANGES_REQUIRED with a HIGH finding on the integration (`no scene layout` or the capture's stage and message) and never score anything else. A scene that still misses required reference elements
   (completeness.missing) is a preliminary composition: it is scored, but it cannot be accepted, so report CHANGES_REQUIRED naming the missing elements.
2. Run `SCENE_SCORE --reference <the ORIGINAL approved reference image> --screenshot <png> --render-record scene-render.json --out scene-similarity.json --assets <the scene's asset files, comma separated>` and retain
   scene-similarity.json, scene-render.json, the screenshot and scene-compared.png. (SCENE_SCORE is scene_score.py of the art-review skill; its section 2b has the details.) Never estimate or invent the score. Exit 3 (blocked: no engine render, bad framing, no credential) is an unresolved tool incident (blocked_tools), not a pass.
3. Below 80: verdict CHANGES_REQUIRED with a HIGH finding per ranked difference from scene-similarity.json, formatted `[scene] <impact>/5 <aspect>: <description> | responsible: <asset or scene settings> | repair: <instruction>`, path = the responsible asset file. Add your own diagnosis of why the whole
   scene falls short (colour, lighting, texture, proportion, missing details, composition) and say which assets already match and must be preserved. Repair the cause, never the score.
Per-requirement visual judgements and every other check still apply. {brief}'''

INTEGRATION_SCENE = '''Scene assembly (final integration with an approved reference): the project is judged on a real engine render of the WHOLE scene against the approved reference. Write art/scene/scene-layout.json (factory-scene-layout/v1, see the
unity-scene skill at $HOME/.hermes/factory-skills/worker/unity-scene/SKILL.md): one object per delivered asset with its Assets/ path, world position from the plan, size_units width, sorting_order and covers = the approved requirement ids it supplies; the camera
matches the reference's framing (same aspect and resolution, orthographic size from the plan's scale). Put art/scene/ on .factory/include.txt. Check your own work: `python3 $HOME/.hermes/factory-skills/worker/unity-scene/scripts/unity_scene_capture.py --project PROJECT_DIR
--layout art/scene/scene-layout.json --out <your workspace>/scene --required {required}` and look at scene.png with vision_analyze next to the reference. The reviewer captures the scene again independently. Every required requirement must be covered by an object that
really delivers it: a missing element is reported as missing and the scene cannot be accepted, whatever it scores. Never claim coverage for an asset that does not exist.'''

WEB_VIEWPORTS = '''Screenshots of this web game at a given size: `python3 $HOME/.hermes/factory-skills/worker/web-scene/scripts/web_scene_capture.py --project <the snapshot src_dir>
--page index.html --width W --height H --out <a folder in your workspace>` lays the page out at exactly W x H (add --steps with a JSON list of the capture spec's key presses
and waits to reach the state you check). A headless Chrome window is never narrower than 500px: below that, --window-size screenshots a crop of a 500px-wide page, so what
sits at its right edge looks clipped when it is not. Judge a viewport narrower than 500px only from an exact-size capture like this one.'''

WEB_INTEGRATION_SCENE = '''Visual check (final integration of a web game): this game has no approved reference images, so the mockup of the art plan the human approved is its visual source of truth:
{mockup} ({width}x{height}). The final review captures the game in a real browser and scores the whole screen against that mockup (pass is 80/100). Make that possible:
1. Give the game a fixed capture state with the mockup's composition, drawn by the game's own code and assets: a URL query (for example index.html?scene=approved) that only sets the
   game state (the pieces and where they are, the HUD values the mockup shows) and holds it as a moment of play. It never draws, loads or embeds the mockup image or any copy of it,
   and it never changes how the page looks: no CSS or code keyed on the query hides, moves, resizes or restyles anything, so every look the mockup needs belongs in normal play.
   The capture also opens the page without the query (normal play) and lists every way the capture looks different in scene-render.json presentation.differences; a capture
   that looks unlike normal play never passes, whatever it scores.
2. Write art/scene/web-capture.json: {{"schema":"factory-web-capture/v1","page":"index.html?scene=approved","width":{width},"height":{height},"wait_ms":1000,"steps":[],"normal_steps":[]}}
   (steps are optional key presses such as {{"key":"Space"}} and waits such as {{"wait_ms":300}}; normal_steps are the key presses that bring normal play to the status the capture
   holds, for example past a start screen: [{{"key":"ArrowRight"}},{{"wait_ms":200}}]). Put art/scene/ on .factory/include.txt.
3. Check your own work: `python3 $HOME/.hermes/factory-skills/worker/web-scene/scripts/web_scene_capture.py --project PROJECT_DIR --reference {mockup} --out PROJECT_DIR/.factory/tmp/scene`,
   fix every entry of presentation.differences, then open scene.png with vision_analyze next to the mockup and fix what differs in how the game draws itself (colours, proportions,
   layout, HUD) in normal play, never by copying the mockup.'''

WEB_SCENE_GATE = '''Full-scene similarity gate (mandatory, blocking, pass is 80/100). This web game has no approved reference images, so the mockup of the art plan the human approved
is its visual source of truth: {mockup}. Score the WHOLE game screen against the WHOLE mockup, never one asset.
1. Capture the game yourself in your snapshot copy (never trust the writer's capture): `python3 $HOME/.hermes/factory-skills/worker/web-scene/scripts/web_scene_capture.py --project <src_dir>
   --reference {mockup} --out "$HERMES_KANBAN_WORKSPACE/scene"`. It serves the copy on 127.0.0.1, renders it in headless Chrome with the capture spec art/scene/web-capture.json at the
   mockup's size, and writes scene.png and scene-render.json with the browser's own attestation. If the game needs a build step, build it in the copy first. If the capture exits 3, no
   scene exists: finish CHANGES_REQUIRED with a HIGH finding on art/scene/web-capture.json (the capture's stage and message; stage integrity is a BLOCKER on the copied file) and score nothing. Every entry in scene-render.json
   engine.page_errors is a finding for the developer. Read the capture page's code: a page that draws, loads or embeds the mockup image (or a copy of it) is a BLOCKER finding.
   scene-render.json presentation compares the capture with normal play (normal-play.png is what players see): when presentation.differences is not empty, the capture looks
   unlike the game, so report one HIGH [scene] finding naming them (path = the file with the capture-only rule, responsible: the capture state, repair: set only game state) and
   finish CHANGES_REQUIRED whatever the score.
2. Run `python3 $HOME/.hermes/factory-skills/worker/art-review/scripts/scene_score.py --reference {mockup} --screenshot "$HERMES_KANBAN_WORKSPACE/scene/scene.png"
   --render-record "$HERMES_KANBAN_WORKSPACE/scene/scene-render.json" --out scene-similarity.json --assets <every file that draws the screen: image files and the source files that render the board, pieces and HUD, comma separated>` and retain
   scene-similarity.json, scene-render.json, the screenshot and scene-compared.png. Never estimate or invent the score. Exit 3 (blocked: no browser render, bad framing, no credential)
   is an unresolved tool incident (blocked_tools), not a pass.
3. comparison.json uses mode "rendered_in_engine" (the browser is this game's engine) with the screenshot as evidence. Add the score as a criterion: rule "SCENE: the whole screen
   scores at least 80 against the approved mockup", expected ">= 80", observed the score, outcome pass or fail. Below 80: verdict CHANGES_REQUIRED with a HIGH finding per ranked
   difference from scene-similarity.json, formatted `[scene] <impact>/5 <aspect>: <description> | responsible: <file> | repair: <instruction>`, path = the file that produces it (an
   asset, or the source file that draws it). Add your own diagnosis of why the whole screen falls short and say what already matches and must be preserved. Repair the cause, never
   the score. A difference that comes only from the capture state (piece positions or counts, HUD numbers) is fixed in the capture state, not in normal play. A difference in how
   the page looks (sizes, hidden or extra text, layout, colours) is fixed in normal play: never advise hiding, resizing or restyling anything only in the capture. {brief}'''

NO_VISUAL_JUDGEMENT = '''Do not judge how an art asset looks: its style, texture, palette, composition, level of detail or likeness to a reference. That is judged once, by the final art review of the complete game, and your opinion of it is never a finding at any severity. Review only technical correctness:
code, data, file validity, import settings, security and what the task requires functionally (for an asset: that it exists, loads, has the required size, coverage and opacity). A technical defect in an asset file (corrupt, wrong size, wrong import) is still a finding.'''

ART_SIZING = '''Sizing: a missing pixel size is never a reason to block. Use a size the task or plan states as written (an explicit size beats any estimate). When none is given: (1) open the approved reference and find the asset's region; (2) take its aspect ratio from that region; (3) take the intended world size from the plan's coordinate mapping, world sizes and scale references (the figure scale, stated unit sizes, centre fractions); (4) run `python3 $HOME/.hermes/factory-skills/worker/art-production/scripts/asset_size.py --aspect <w/h> --world <WxH units>` (it keeps the aspect, scales by the world size, stays inside the class range, 32 to 2048 px per side, and caps the long side at 1024 unless a higher resolution is explicitly required); (5) use its width and height for the fit; (6) record in your report the pixel size, the world size, where each came from and the reasoning. Only a genuinely missing critical requirement that cannot reasonably be derived, or constraints that contradict each other (the tool exits 3 and says so), is a reason to block.'''

BLOCKED_NEEDS_EVIDENCE = '''BLOCKED is a last resort, after a real attempt. A refused `python3 -c` or heredoc is not a missing tool: write and change files with the write_file and patch tools. These are never blockers, because you do them yourself: a missing .factory/include.txt entry (add the path), a plan that is not staged in .factory
(copy it from the absolute paths on your card), an unspecified pixel size (derive it), a path or filename named in the task (create it). If you still cannot finish, say what stopped you in metadata.blocked_reason, and set metadata.plan_defect when the task itself is wrong; a human decides from there.'''

VERIFIER_NO_STYLE_JUDGEMENT = '''Verify what a task says about how an art asset looks (a palette, a rim light, a texture, a style rule, a likeness to the reference) only through objective, measurable properties: file validity, dimensions, opacity and coverage, cropping at the canvas edge, stray or
detached fragments, import settings, art lint. Do not fail work because the style or look seems off or because a stylistic effect is not demonstrated by pixel statistics: how the art looks is judged once, by the final art review of the complete game. When the objective parts pass, pass them
and say which stylistic parts are left to the final review. A cropped sprite, stray fragments, a wrong size or lost transparency are technical defects and still fail.
Engine import settings (sprite pivot, pixels per unit, filter mode, the .meta files Unity writes when it imports an asset) are applied by the scene assembly at final integration, not by an asset task: a missing .meta or an import setting that no asset-task file can carry is never a harness gap or a finding for the asset task; note it as left to final integration.'''

SOURCE_IS_YOURS = '''Source already in the checkout is yours to repair. If a compile or test gate fails because of code that was there when you started (a half-finished edit from an earlier attempt, minified or
single-line files, a renamed method whose callers were not updated), reading the failure, repairing that code and re-running the gate IS the task: it is never a blocker, and "the source is hard to read" is not a
reason to stop (reformat it, or rewrite the affected part). A running Unity Editor is NOT needed for C# work: edit the source as text and verify with `sh $HOME/.hermes/scripts/unity_gate.sh . EditMode .`, which compiles and
tests in batch mode. The "not authorable blind" rules in other Unity skills concern live-Editor operations (audio mixers, render-pipeline migration), not editing C# files.'''

ART_SHEETS = '''A set of many items (a glyph alphabet, tiles, icons, frames) is made from sheets, never one image per item: generate one sheet with IMAGE (an evenly spaced COLUMNSxROWS grid on a flat plain background, one item per cell in a stated order), then
slice it with `python3 $HOME/.hermes/factory-skills/worker/art-production/scripts/sprite_sheet.py <sheet.png> <out_dir> --grid CxR --names "<one name per cell>" --size WxH --prefix <prefix> --metadata <file>.json`. It cuts out and fits every cell, names the files and writes the set's metadata; read its needs_attention list. The
standard route CAN produce a large set: not having a one-image-per-item route is never a blocker.'''

ART_NO_INTERMEDIATE_REVIEW = '''No one reviews or scores an individual asset visually, and nothing here is blocked because an asset looks different from the reference. Build every asset to match the approved reference and its requirement ids
(open the reference with vision_analyze and compare your own result as you work), then continue. The only visual gate is one final review of the complete, assembled and engine-rendered game against the whole reference. Technical checks still apply: valid files,
opacity and coverage, integrity, build and tests.'''

RETRO = '''Analyze the retained project/task history: verification failures, review findings, repair cycles, missing tools,
stage outcomes and final integration. Retain RETRO.md with evidence references, root causes, and prioritized Factory improvements.
Separate project defects from reusable improvements to Factory prompts, tooling, checks and workflow policy.
For every proposal give the observed problem, evidence, proposed change, expected benefit and how to validate it.
Also retain improvements.json, the same Factory proposals as data for the Factory's improvement backlog (project defects stay out of it):
{"schema":"factory-improvements/v1","items":[{"title":"<short, stable name of the problem>","area":"prompts|tooling|checks|workflow|models|environment|dashboard",
"priority":"high|medium|low","observed":"what went wrong in this run","evidence":["task or run ids, retained paths"],"proposal":"the change","validation":"how to show it worked"}]};
title the problem, not this run, in a few generic words, so the same problem in another run gets the same title.
Work read-only in scratch. Do not change Factory settings, prompts, profiles, code, or templates; do not publish.
This is retrospective reporting, not PLAN preparation: retain RETRO.md, not a replacement project plan.
Finish DONE, or BLOCKED with the exact missing capability.'''

VERIFY = '''Verify the delivered work against the exact cumulative manifest: does it do what the TASK and the user's request need, and does nothing it touched break?
Choose the methods that fit this work (tests, builds, running it, rendering it, reading the output, lint gates) and run the release audit. Report what you checked and how in metadata.verification
(free form) and in your retained report. Verdict PASS when the work does what it should; FAIL otherwise, with one finding per problem ("F<n>|SEVERITY|file|what is wrong and how you saw it").
Record repair_domains (code/art/audio) for failed asset or integration checks. When the project lacks a test or probe hook a developer could add, list it in metadata.harness_gaps
(advice: with a PASS verdict it blocks nothing; when the missing hook means you cannot tell whether the work does what it should, the verdict is FAIL and a finding says what could not be checked);
when something essential cannot be checked because a tool or environment is missing, set metadata.environment_blocked true and name it in environment_gaps {"what": "missing tool"}. A missing tool is never a pass.
Never use inline interpreter flags such as python -c or node -e (the safety guard blocks them): read files with the file tools or run a script file.'''

RESOLVE = '''You are the Factory's recovery engineer. A production stage stopped and the deterministic recovery playbook could not fix it. Find the root cause and choose
ONE recovery decision; the controller checks it and applies it. You decide; you never edit PROJECT_DIR yourself (read it freely with the file and terminal tools).
PROJECT_CONTEXT.recovery holds the stop (reason and category), the task and its latest blocking findings, the stopped stage's own report, what the Factory already
tried, the evidence files (absolute paths: read them) and the approved plans. Read the evidence before deciding: the stop text is a symptom, not the diagnosis.
Retain two files in $HERMES_KANBAN_WORKSPACE and attach both with kanban_complete(artifacts=[...]): RESOLUTION.md (root cause, evidence, decision, why it is safe)
and resolution.json:
{"schema":"factory-resolution/v1","diagnosis":"the root cause in plain words (40+ characters)","decision":"<one of the decisions below>","task":"<the task id from
PROJECT_CONTEXT.recovery.task, or null>","escalate":0,"note_to_worker":"what the next attempt must do differently (20+ characters; it is shown on that card)", ...}
Decisions:
- retry: the stopped stage runs again with note_to_worker; set "escalate" 1 or 2 for a stronger model. For a worker that can succeed with clearer direction.
- amend_task: also give "amend":{"description":"the whole corrected task description","preserve":[optional]}. For a task that is wrong, contradictory or
  impossible as written (for example a file that must contain a hash of itself). The id, owner, dependencies and visual requirements stay; completed tasks never
  change. The stopped stage runs again with the amended task. "amend" may also be added to retry or extra_repairs.
- dismiss_findings: "dismiss":[{"finding":"<the start of the blocking finding, e.g. verifier:F2>","path":"<the file it cites>","claim":["1-5 words from the finding"],
  "reason":"why it is wrong (20+ characters)","evidence":[{"kind":"file|test|log|inspection","ref":"<path or command>","summary":"what it shows (10+ characters)"}]}].
  Only for findings the evidence shows are false or contradict the approved plan. The gate then re-judges the existing evidence. Security-reviewer and art-reviewer
  findings are never dismissed this way. A failed check is never dismissed: fix it or amend the task.
- extra_repairs: "repairs":1|2 (with "escalate" for a stronger repair model). For real findings the repairs were converging on.
- replan: "reason":"what the plan gets wrong (40+ characters)". The architect revises the plan; completed tasks stay. For missing, mis-split or mis-ordered tasks.
- factory_defect: "defect":{"where":"the Factory file, tool or card text at fault","what":"what in the Factory is wrong (40+ characters)","fix":"the change that
  would fix it"}. When the Factory's own code, tools or instructions make every decision above fail (for example a check that no correct output can pass). The
  run waits for a fixed Factory and runs the stopped stage again by itself after the next deploy. Never for a problem in the game's own work.
- escalate_to_human: "human":{"question":"the one decision the owner must make","context":"what happened, in plain words","options":[{"label":"...","consequence":"..."}],
  "recommendation":"which option and why"}. Only for the product's creative direction, its scope or budget, or when no decision above can work and the Factory is not at fault.
Never lower what a task must deliver, never mark work complete, never invent evidence, never weaken a check so that it passes. The approved art direction and the
plan's intent are fixed. Finish VERDICT=DONE with both files attached (VERDICT=BLOCKED only if you cannot read the evidence at all).'''

INTEGRATION_GOAL = ('Assemble every task\'s output into the complete product and make it work as a whole: it does what the user\'s request asks, the directors\' '
                    'plans are delivered, and nothing a task built is lost or broken by another. Fix integration problems you find.')


def project_card(definition, stage, cycle, context, inputs, project, task=None):
    card = build_stage_card(definition, stage.key, cycle, context, inputs, stage_spec=stage)
    details = dict(scope=project.get('scope'), director_and_architecture_plans=project.get('plans', []),
                   task=task,
                   completed_tasks=project.get('completed', []), terminal=project.get('terminal'))
    if project.get('workflow'):
        details['workflow'] = project['workflow']
        if task and (project.get('work', {}).get('single_delivery') or task['id'] == 'integration'):
            details['request'] = context.get('request', '')
    if project.get('references') and stage.key != 'project-scope':
        details['approved_references'] = project['references']
    if stage.key == 'project-plan-review' and project.get('explained_candidates'):
        resolved = set(project.get('scan_resolved', []))
        open_candidates = [c for group in project['explained_candidates'].values() for c in group if c['id'] not in resolved]
        if open_candidates:
            details['explained_scan_candidates'] = open_candidates
    if project.get('replan'):
        details['replan'] = project['replan']
    if project.get('approvals'):
        details['human_approvals'] = project['approvals']
    if stage.profile in project.get('director_feedback', {}):
        details['human_feedback'] = project['director_feedback'][stage.profile]
    if project.get('recovery_note'):
        details['human_recovery_note'] = project['recovery_note']
    if project.get('supervisor_note') and not stage.key.startswith('project-resolve'):
        # The Factory's own recovery decision for this attempt (diagnosis and what to do differently); a human note above it still wins.
        details['factory_recovery_note'] = project['supervisor_note']
    if stage.key.startswith('project-resolve') and project.get('resolving'):
        details['recovery'] = project['resolving'].get('dossier')
    guidance = (project.get('task_guidance') or {}).get(task['id']) if task else None
    if guidance:
        # The AI diagnosis of this task's earlier stop and what to do differently: it holds until the task passes.
        details['factory_guidance'] = guidance['note']
        if guidance.get('report'):
            details['factory_guidance_report'] = guidance['report']
    if task:
        from .project_decisions import constraints_of
        shown = constraints_of(project, task['id'])
        if shown:
            details['constraints'] = [{k: c[k] for k in ('id', 'kind', 'reason', 'preserve', 'paths', 'colors', 'rules') if c.get(k)} for c in shown]
    if project.get('handoff_rejections', {}).get(stage.key):
        details['previous_handoff_rejected'] = project['handoff_rejections'][stage.key]
    if project.get('waivers'):
        # Reviewers keep reporting the true result; the gate applies the human's scoped waiver and keeps the original finding.
        details['human_waivers'] = [{k: w[k] for k in ('id', 'path', 'source', 'claim', 'reason') if w.get(k)} for w in project['waivers']]
    if task:
        from .finding_rulings import card_view
        rulings = card_view(project, task['id'])
        if rulings:
            # The gate enforces these itself; reviewers are shown them so they report new evidence instead of repeating a decided claim.
            details['human_rulings'] = rulings
            details['human_rulings_rule'] = ('A finding on these files that makes the same claim was already decided by a human, '
                                             'with the evidence shown. Do not re-raise it unless you cite evidence the ruling did not consider; '
                                             'report genuinely different defects as usual. A reopened ruling no longer applies because its files changed.')
    if project.get('constraints'):
        details['human_constraints'] = [{k: c[k] for k in ('preserve', 'reason')} for c in project['constraints']]
    text = '\nPROJECT_WORKFLOW_VERSION 2\nPROJECT_CONTEXT ' + json.dumps(details, sort_keys=True)
    if task:
        text += '\nThis cycle is about the TASK. Inherit the directors\' plans and architecture; do not substitute current defaults.'
        if task.get('amended'):
            text += ('\nThis TASK was amended by the Factory after it proved wrong as planned (PROJECT_CONTEXT.factory_guidance or factory_recovery_note says why): '
                     'where an approved plan file says otherwise about this task, the TASK description here wins.')
        if guidance:
            text += ('\nPROJECT_CONTEXT.factory_guidance is the Factory\'s diagnosis of an earlier stop of this task and what the next attempt must do differently'
                     + (' (the full report is PROJECT_CONTEXT.factory_guidance_report; read it)' if guidance.get('report') else '') + '. '
                     'Follow it where it applies to your stage; the TASK and the gates still decide what passes. Findings in DECISIONS that predate the diagnosis may rest on '
                     'a premise it corrected (for example a tool defect that has since been fixed): still deliver what they ask for, in the way the diagnosis and the TASK describe.')
        text += '\nPreserve outputs of completed tasks. Keep the cumulative manifest so the final integration snapshot includes the whole project.'
        card['title'] = task['title'] + ' · ' + card['title']
    if stage.key == 'project-plan-review':
        card['body'] = card['body'].replace(PREPARE_OUTPUT, 'Create PLAN-REVIEW.md; do not modify PROJECT_DIR.')
    if stage.profile == 'factory-retro':
        card['body'] = card['body'].replace(PREPARE_OUTPUT, 'Create RETRO.md; do not modify PROJECT_DIR.')
        text += '\nPROJECT_HISTORY ' + json.dumps(project.get('history', []), sort_keys=True)
    if stage.key.startswith('project-resolve'):
        # The resolver gets the relevant history in PROJECT_CONTEXT.recovery.evidence, not the whole project history.
        resolution_output = 'Create RESOLUTION.md and resolution.json in $HERMES_KANBAN_WORKSPACE and attach both; do not modify PROJECT_DIR.'
        card['body'] = card['body'].replace(PREPARE_OUTPUT + PREPARE_CONTRACT, resolution_output).replace(PREPARE_OUTPUT, resolution_output)
        card['title'] = 'Recovery decision · ' + card['title']
    card['body'] += text
    if stage.profile == 'factory-retro':
        card['skills'].append('factory-retro')
    if stage.profile in ('artist', 'sound-designer'):
        card['skills'].append('art-production' if stage.profile == 'artist' else 'audio-production')
    if stage.profile == 'art-reviewer':
        card['skills'].append('art-review')
    if stage.profile == 'qa-tester':
        card['skills'].append('unity-qa')
    return card

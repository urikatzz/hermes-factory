---
name: task-writing
description: How the architect (and directors) write the task graph in project-plan.json and PLAN.md so each task is small, owned, ordered and clear. Load it before writing or revising a plan. The engine no longer rejects plans for style, so these rules are on you.
---

# Writing good tasks

The engine validates the task graph, including asset dependencies and the playable milestone when required. Write each task so someone can build it from your text and the inherited plans.

## Planning for the selected workflow
- Read `PROJECT_CONTEXT.workflow`. When `light_candidate` is true, aim for one to three normal-risk tasks. Group a feature with the setup, tests and notes it needs. Keep a straightforward change in one developer task covering the full scope. Use more tasks or mark high risk whenever needed and the controller will select full review.
- When `playable_first` is true, list a developer task with id `first-playable` first. Give it no dependencies and set its art and audio needs to false. Specify the actual player action, state change, consequence, restart or repeat behavior, and a reproducible smoke test in the target runtime. Keep the approved visual direction for everything visible.
- Every later task must depend directly or transitively on `first-playable`, including artist and sound-designer work. Keep the loop playable while adding content. A replan keeps this milestone and all work that already passed.

## One task = one outcome
- Give each task one owner (developer, artist or sound-designer) and one observable result. The input, response, outcome and restart of a playable loop form one result.
- Aim for work a single agent finishes in one cycle. Up to 40 tasks is fine; one 3-hour task is not.
- Titles are short (under 120 characters) and say the outcome, not the activity: "Player jumps 3 tiles with variable height", not "Work on movement".

## Describe the outcome, not a checklist
- The optional "description" says what the task delivers and anything its worker must know (files, values, screens, the director plan section to follow). Write it for the worker; there is no required structure and no numbering.
- How the work is checked is for the worker and the verifier to choose from the outcome. Say what "working" looks like when it is not obvious, not which tests to write.
- Do not depend on a tool you have not confirmed exists. Do not loosen what a task must deliver just so work passes, and do not change director intent.

## Coverage
- Together the tasks deliver everything the request asks for. No reviewer checks the plan before tasks start, so this is on you. The final integration task assembles the whole product and checks it against the request; it is not the place for work no task planned.

## Asset sizes and placement
- State an asset's world size and its placement or scale reference when the plan or the approved reference gives them (for example "drawn for 1.7 x 1.7 world units", "centre about 0.30, 0.49 of the frame", "figure 4.08 units"). That lets the artist derive a sensible size.
- Do not demand exact pixel dimensions unless the reference or a downstream requirement really needs them. An unspecified pixel size is an implementation decision for the artist, inside the asset class's range, not a gap for you to fill with an invented number and not a new mandatory field.

## Dependencies and ownership
- Schedule asset production before any code that integrates its output. A playable milestone precedes both.
- Declare only real dependencies. Needless chains stop tasks running in parallel.
- Set needs.art/audio/ui/ux only for domains the task really touches and the captured scope allows.
- Mark risk high only for security-sensitive, concurrency, data-migration or cross-cutting work.

## Manifest include list
- In PLAN.md's include list, mark each path a later task will create with `?` (for example `?Assets/Art/Room01/`) and any path that must already exist with `!`. Unmarked paths that do not exist yet are deferred until they are delivered; the final integration requires every listed path to exist.

## Approved references
- Every approved requirement id (V1, V2, ...) appears in the "visual" list of the task that delivers it. Never write a task that defers or weakens something an approved reference shows.

## Before you finish
1. Each task: one owner, one outcome, clear enough for a stranger to build.
2. Together the tasks deliver the whole request.
3. Dependencies match what each task reads or builds on.
4. On a revision, tasks listed in PROJECT_CONTEXT.completed_tasks are unchanged, and every file is rewritten in full.

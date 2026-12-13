# Factory stability and playable games implementation plan

**Goal** — Restore intake on the installed Hermes, reduce duplicated work on small jobs and get a verifiable gameplay loop before content production.

**Architecture** — Keep the existing v2 controller and stage identities. Capture the routing decision in the project document. Reuse the existing planning, verification, repair and final review machinery. Work on a disposable Hermes checkout before installing the verified changes.

**Tech stack** — Python 3.11, SQLite, Git patches, Hermes Kanban, unittest.

**Constraints** — Preserve existing runs, local Hermes files, approval gates, reviewer independence and captured model routing. No live ticket submissions, provider calls, commits or pushes.

### 1. Restore compatibility

- [x] Reproduce the broken patch against the installed revision and add tests in `tests/hermes_patches` for retained helper files, conflicts and rollback.
- [x] Update `runtime/hermes-patches` for scheduling in its new module. Preserve identical helpers left by updates and verify actual board behavior in `tests/workflow_v2/multi_board_scenarios.py`.
- [x] Exercise patch deployment and the existing guard with the installed revision on a disposable home. Verify model selection and the clean reapply path.

### 2. Reduce work for small requests

- [x] Add controller tests for automatic, light and full selection, repair behavior, escalation and restart. Compare actual stage counts.
- [x] Route ticket preferences through `runtime/factory-scripts` and the v2 scope and planning stages. Keep the final reviewer panel and the per-task verifier. Avoid a second assembly cycle for an eligible single change.
- [x] Record the decision and reason for operators, including the fallback for risky work.

### 3. Require a playable game early

- [x] Add negative tests for a misplaced or missing loop, missing evidence, an unchanged game and stale evidence. Cover the happy path, repair, replan and existing projects.
- [x] Extend `project_policy.py`, `project_controller.py`, cards and worker guidance so new games begin with a runnable developer task. Every later task must depend on that milestone.
- [x] Check retained gameplay evidence from the independent verifier against the implementation manifest and require a fresh check at delivery.

### 4. Verify and activate

- [x] Run the workflow and patch suites against a disposable Hermes checkout and test the browser interaction path. Compare other failures to the known baseline.
- [x] Document controls and evidence in `docs/project-workflows.md`. Review the deploy preview, back up changes, install, reload when idle and verify the patch guard, board support and intake without starting a live job.

### Release checks

- [x] Display captured workflows with retired reviewer names on the timeline. Preserve strict validation when choosing or executing a workflow.
- [x] Test a real Unity 6000.4.11f1 capture with a custom sprite pivot and verify that deployment backs up the editor helper.
- [x] Exercise both gameplay gates on a disposable Hermes run board. A browser drove the controls on two different snapshots with simulated worker handoffs. Both playthroughs reached the objective and restarted, and the controller recorded separate receipts.
- [x] Verify the installed gateway, dashboard and guard. Check all five task types in preview on a copy of the settings database. Open the live form, change both controls and close it without submitting.

### Results on 2026-12-13

Hermes `2e0157dd9307` passed preflight, all three patch checks and the worker model probe. The running gateway registered the required board hooks, the dashboard enabled submissions and intake passed a dry run. Both the deployed copies and backups were checked.

The comparison against Factory `35eb8dc` covered 1,035 tests on the working branch and 999 at baseline. All 608 workflow tests and 20 Hermes patch tests passed. Both checkouts had the same [six known failures](../../known-test-failures.md). The opt-in Unity capture was skipped in the comparison and passed in a separate 26-test run with the real editor.

On disposable boards, a single small change delivered in seven stages with one code and security panel. The full workflow took eleven stages for the same scope. A two-task browser game delivered in eleven stages, with gameplay verified at the first task and again after the content changed.

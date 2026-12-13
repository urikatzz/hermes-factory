# Hermes compatibility

The Factory depends on local Hermes hooks. Upstream updates can replace the tracked files while leaving the Factory's three helper modules behind. This kit targets Hermes `2e0157dd930767521e3f9ed1a7f61a7b59a0576d`. The authoritative file hashes and revision are in `manifest.json`. Exporting a new patch set replaces the old compatibility claim.

| Patch | What it does |
| --- | --- |
| `0001-factory-kanban-core` | Registers the mutation, creation and worker-model hooks. Protects managed cards through dispatch, graph operations, scheduling, timer wake-up, swarm and transfer. |
| `0002-kanban-dashboard-plugin` | Adds the awaiting-approval column, run-board support and the animated factory floor with its break room. |
| `0003-owner-applies-worker-model` | Applies the model, provider and reasoning effort captured for the attempt. Preserves defaults when no selection was made and refuses malformed selections. |

## Before updating Hermes

Use a local Git revision that is already available in the Hermes checkout. Replace `HEAD` below with the proposed revision. The test uses a disposable local clone, applies and compiles the patches, verifies their state and exercises the actual owner policy on a throwaway board. It makes no provider requests. It leaves the installed checkout and working files alone.

```sh
python3 runtime/hermes-patches/hermes_patches.py preflight HEAD
```

Exit 0 means patch and worker-model checks passed. Exit 2 reports a conflict, unknown local revision or failed check. A passing preflight does not run the full Factory suite. For an update, also run the workflow tests including the real multi-board scheduling scenario before declaring the revision supported.

## Restoring an installation

```sh
python3 runtime/hermes-patches/hermes_patches.py status
python3 runtime/hermes-patches/hermes_patches.py apply --dry-run
python3 runtime/hermes-patches/hermes_patches.py apply
python3 runtime/restart_gateway.py --dry-run
python3 runtime/restart_gateway.py
python3 ~/.hermes/scripts/factory_patch_check.py --check-only
```

The default source is `~/.hermes/hermes-agent`. Set `HERMES_SOURCE` or use `--source DIR` before the subcommand to choose another checkout. Status returns 0 when all patches are applied, 1 when missing patches apply cleanly, and 2 for conflicts.

Apply checks the entire set before writing. It backs files up in `~/.hermes/backups`, retains identical helper modules in place, refuses edited helpers and symlinks, and reverses the new changes if compilation or verification fails. It leaves unrelated upstream changes alone. Restart the gateway and any running Kanban dashboard after restoring patches so they load the code from disk. Run the guard again to refresh intake.

For a conflict, keep the working installation intact. Resolve changes in a disposable checkout of the target revision. Reapply the whole set there, test it, then run `python3 runtime/hermes-patches/hermes_patches.py export --tree /path/to/disposable/checkout` from the Factory repository. Inspect every exported path and rerun preflight. The core patch now includes `hermes_cli/kanban_db_schedule.py`. Older revisions without it require their matching patch set.

## Deployment and automatic checks

The floor module, stylesheet and three WebP files live under `runtime/kanban-plugin/`. Keep the static files there
in sync with `plugins/kanban/dashboard/dist/` in the disposable checkout before exporting. Export includes Git
binary patches so a clean install also restores the artwork. Run `node --test tests/kanban/factory-floor.test.mjs`
to check the worker transitions. The Python patch tests also check that both install paths ship the same files.

`runtime/deploy_factory.py` updates an installed `~/.hermes/hermes-patches` kit with a rollback manifest. Applying the patches to Hermes itself is a separate operation. For a first installation copy this directory to `~/.hermes/hermes-patches` or configure `HERMES_PATCHES_DIR` for the guard.

The existing `factory_patch_check.py` job records `state/factory/hermes-patches.json`. Intake waits while an update holds the index lock or the Git revision, patch manifest or patched files differ from the last successful check. This also catches an upstream reset at the same revision. Missing or conflicting patches and confirmed owner-policy failures pause new work until a successful recheck. Failed behavior checks are retried. The job caches successful probes by checkout, revision, file hashes, patch manifest and probe version. Use `probe_owner_model.py --json` to inspect the three owner-policy cases.

Automatic repair waits two minutes for a missing patch set to settle, checks that no update is running and refuses conflicts. It never restarts the gateway. The plugin announces board support only after the required hooks are installed. Use `--check-only` for a guard run that records the result without repairing, or `--dry-run` to leave the guard state unchanged.

"""Restart-safe two-level Factory execution over the existing guarded board API."""
from dataclasses import asdict, replace
import copy
import glob
import tarfile
import hashlib
import json
import os
from pathlib import Path
import re
import time

from .model_policy import ConfigurationError
from .project_cards import LIGHT_PLAN, PLAYABLE_PLAN, PLAYABLE_VERIFY, PLAYABLE_WRITER
from .project_flow import capture_workflow, is_delivery, needs_play_test, select_workflow
from .project_evidence import playable_evidence, ran_play_test
from .project_cards import (QA_TESTER, INTEGRATION_QA, ART_PLAN, ART_MOCKUP, ROLE_FINDINGS, APPROVED_COMPARISON, APPROVED_REFERENCES, INSPECTION, REFERENCE_AUDIT, VISUAL_TRACE, ARCHITECT, COMPARISON, CONFLICT_CHECK, DIRECTOR, PLAN_CORRECTION, PLAN_CORRECTION_REVIEW, ART_FIT, ART_NO_INTERMEDIATE_REVIEW, ART_SHEETS, ART_SIZING, SOURCE_IS_YOURS, BLOCKED_NEEDS_EVIDENCE, INTEGRATION_SCENE, WEB_INTEGRATION_SCENE, WEB_SCENE_GATE, WEB_VIEWPORTS, VERIFIER_NO_STYLE_JUDGEMENT, NO_VISUAL_JUDGEMENT, OWNED_CHECK, SCENE_GATE, CONTINUES, INSPECT_PATHS, PLAN_BLOCKED, PLAN_FINDING, STYLE_CHANGED, SUPERSEDED, WRITER_GATES,
                            PLAN_REVIEW, REPLAN, RESOLVE, RETRO, SCOPE, SPEC_CONSTRAINTS, TOOL_INCIDENTS, VERIFY, INTEGRATION_GOAL, project_card)
from .project_decisions import (MAX_STAGE_RETRIES, constraint_view, constraints_of, normalize_decisions, preserved_conflict, record_applied, relevant_constraints,
                                validate_plan_constraints, validate_spec_conflicts)
from . import finding_rulings
from . import improvements
from . import model_ladder
from . import project_supervisor as supervisor
from . import scene_loop
from .project_evidence import dedupe_artifacts, plan_evidence, retained_json, validate_comparison, validate_scene_similarity, staged_difference
from . import project_references as refs
from .project_migration import migrate_project
from .project_policy import (CODE_REVIEWER, unity_project, web_project, MAX_ORCHESTRATION_RECOVERIES, MAX_PLAN_CORRECTIONS, MAX_REPLANS, blocking_findings, declared_domains, budget_used, finding_id,
                             missing_baseline_tokens, plan_architecture_diff, repair_origin, planning_profiles, route_findings, rereview_profiles,
                             review_profiles, scope_additions, describe_task, task_text, validate_plan, validate_scope)
from .findings import file_of, is_blocking, path_field

REPAIR_LIMIT = 'Captured repair limit reached'
MAX_HANDOFF_RETRIES = 2
# Scan candidates in plan prose have their own budget: a keyword match is not a worker slip and must not exhaust the retries meant for malformed handoffs.
MAX_SCAN_RETRIES = 3
# A repair that ends BLOCKED with a declared tool defect is not a product repair: its charge is refunded, a few times, so one tooling fault cannot spend the budget.
MAX_TOOL_DEFECT_REFUNDS = 2
# A plan that fails structural validation (missing fields, no numbered criteria, bad graph) is corrected by the architect with the exact
# errors; this never spends an architectural replan. Past the bound a human decides.
MAX_PLAN_VALIDATION_RETRIES = 2
# The independent plan-review stage is off: a structurally valid plan goes straight to task execution, and the deterministic
# approved-reference scan at plan capture still applies. Set True to restore the reviewer stage (and, with it, plan correction).
PLAN_REVIEW_ENABLED = False
PLAN_SCHEMA = ('project-plan.json: {"tasks":[{"id":"lowercase-id","title":"...","owner":"developer|artist|sound-designer","dependencies":["task-id"],'
               '"needs":{"art":false,"audio":false,"ui":false,"ux":false},"description":"optional: what the task delivers, in your own words","risk":"normal|high",'
               '"preserve":["optional path"],"visual":["optional approved visual requirement ids V1.."]}],"constraints":[optional structured constraints]}; '
               'completed tasks stay unchanged. A task id is lowercase letters, digits and hyphens only, starting with a letter, '
               'at most 24 characters (no underscores, no "t_" prefix). Every demanded approved visual requirement must be listed in the "visual" list of at least one task.')
# Worker-side formatting slips are retried; a missing or foreign run is about who completed the stage, never the worker's formatting.
NOT_RETRYABLE = ('Missing or stale completed worker run', 'Worker ownership evidence is missing')
from .tool_incidents import tool_blockers
from .workflow_gate import evaluate_cycle
from .workflow_guards import controller_scope
from .workflow_handoffs import VERDICTS
from .workflow_types import StageSpec



def baseline_snapshot(manifest, hint):
    """The snapshot archive whose name carries the baseline manifest's sha12 (`src-<sha12>.tgz`), found beside the card's snapshot in the board's attachments, or ''.
    The card's own BASELINE_TGZ is the last passing verifier snapshot, which is not necessarily the snapshot of the baseline manifest."""
    sha = str(manifest or '')[:12]
    if not re.fullmatch(r'[0-9a-f]{12}', sha) or not hint or hint == 'none' or not os.path.isabs(hint):
        return ''
    name = 'src-' + sha + '.tgz'
    candidates = [hint] if os.path.basename(hint) == name else []
    candidates += sorted(glob.glob(os.path.join(os.path.dirname(os.path.dirname(hint)), '*', name)), key=os.path.getmtime, reverse=True)
    for path in dict.fromkeys(candidates):
        if os.path.isfile(path) and snapshot_manifest_sha12(path) == sha:   # the name is not trusted: the archive must really hold this baseline manifest
            return path
    return ''


def snapshot_manifest_sha12(path):
    try:
        with tarfile.open(path, 'r:gz') as tar:
            member = tar.getmember('.factory/SHA256SUMS')
            if not member.isfile() or member.size > 4 * 1024 * 1024:
                return ''
            return hashlib.sha256(tar.extractfile(member).read()).hexdigest()[:12]
    except (tarfile.TarError, KeyError, OSError):
        return ''


OWNED_FILE = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_./ +@=,-]*\.[A-Za-z0-9]{1,8}')
# Paths fw.py can never own (its excluded(): tooling, build output, secrets). A file an earlier attempt changed is added to a retry's
# OWNED_PATHS only when fw.py would accept it, or its start check would be refused outright. tests/workflow_v2 checks this agrees with fw.py.
NEVER_OWNED_DIRS = {'node_modules', 'dist', 'n8n', '__pycache__', 'venv', 'coverage', 'screenshots'}
NEVER_OWNED_NAMES = ('*.pem', '*.key', '*.p12', '*.pfx', '*.ppk', '*.keystore', '*.jks', '*.kdbx', 'id_rsa*', 'id_dsa*', 'id_ecdsa*', 'id_ed25519*',
                     'id_xmss*', 'credentials', 'credentials.json', 'auth.json', '*service-account*.json', 'serviceaccount*.json', '*.env', '*.tgz',
                     '*.tar.gz', '*.tar', '*.zip', '*.log', '*.sqlite', '*.sqlite3', '*.db')


def ownable(path):
    """A path an earlier attempt reported changing that a repair's `fw.py check --owned` accepts: an explicit relative file path, no pattern,
    no hidden or excluded component (.factory, .git, .env*, node_modules ...) and no secret-like or archive name."""
    import fnmatch
    path = str(path or '').strip()
    parts = [p.lower() for p in path.split('/')]
    return bool(OWNED_FILE.fullmatch(path) and not path.startswith('/') and '..' not in parts and not any(c in path for c in '*?[]\\,')
                and not any(p.startswith('.') or p in NEVER_OWNED_DIRS for p in parts)
                and not any(fnmatch.fnmatchcase(parts[-1], pattern) for pattern in NEVER_OWNED_NAMES))


FILE_START = re.compile(r'\s*[A-Za-z0-9_][A-Za-z0-9_./+@=-]*\.[A-Za-z0-9]{1,8}(:|\s*$)')


def owned_paths(findings):
    """The files a repair task is assigned to repair: the explicit file paths of each finding routed to it (`<id>|SEV|path|text`). The path field may carry a region after the
    file (`dummy.png:x0-391`) and several files separated by `;` (later ones may omit the directory of the first). A token that is not an explicit file path (a pattern, an
    absolute or `..` path, prose such as "all seven dummy sprites") contributes nothing, so ownership that is missing or ambiguous leaves no owned files."""
    chosen = []
    for finding in findings or []:
        field = path_field(str(finding)).strip()
        directory = ''
        tokens = []
        for part in field.split(';'):
            # A comma separates files too ("game.js:1,input.js:1,render.js:1", snake gate-integration 2026-12-08, where only game.js was owned and the
            # fixer stopped); inside a region it separates ranges ("x227-360,y477-521"). A piece that starts with a file name is a new file.
            group = []
            for piece in part.split(','):
                if group and not FILE_START.match(piece):
                    group[-1] += ',' + piece
                else:
                    group.append(piece)
            tokens += group
        for token in tokens:
            path = re.sub(r':[xyXY]?[0-9][^/]*$', '', token.strip())
            if path and '/' not in path and directory:
                path = directory + '/' + path
            if (path and OWNED_FILE.fullmatch(path) and ',' not in path and not path.startswith('/') and '..' not in path.split('/') and not any(c in path for c in '*?[]\\')):
                directory = path.rsplit('/', 1)[0] if '/' in path else directory
                if path not in chosen:
                    chosen.append(path)
    return chosen


def reconcile_start_check(check, owned):
    """fw's start_check as the worker reported it, with the fields a worker left out or renamed derived from the rest of fw's own output.
    Workers have copied the plain `fw.py check` fields (sha12, differed) instead of the start_check object, so a clean check was refused for a
    missing key. Only values fw itself prints are used, and only when they cannot widen what is accepted: the baseline comes from sha12 only when
    the on-disk manifest was not rebuilt since the baseline, and accepted_owned is the owned part of differed. Returns (check, reconciled names)."""
    check, done = dict(check), []
    if 'baseline_sha12' not in check and isinstance(check.get('sha12'), str) and not check.get('manifest_rebuilt_since_baseline'):
        check['baseline_sha12'] = check['sha12'][:12]; done.append('baseline_sha12')
    if 'accepted_owned' not in check and isinstance(check.get('differed'), list):
        check['accepted_owned'] = sorted(d for d in check['differed'] if d in set(owned or ())); done.append('accepted_owned')
    if 'rejected_outside_scope' not in check and isinstance(check.get('mismatched'), list):
        check['rejected_outside_scope'] = list(check['mismatched']); done.append('rejected_outside_scope')
    return check, done


class ProjectBlocked(ConfigurationError):
    """Recoverable missing environment; requires an explicit human recovery note."""


class ProjectController:
    def __init__(self, controller):
        self._controller = controller
        self._board = controller._board
        self._state = controller._state

    def reconcile(self, conn, root, definition):
        conn.execute('CREATE TABLE IF NOT EXISTS factory_project_execution(root_id TEXT PRIMARY KEY,document TEXT NOT NULL)')
        row = conn.execute('SELECT document FROM factory_project_execution WHERE root_id=?', (root['root_id'],)).fetchone()
        project = migrate_project(json.loads(row[0])) if row else dict(mode='scope', plans=[], tasks=[], completed=[], history=[], active_keys=[])
        task = self._board.get_task(conn, root['root_id'])
        if not task or task.status == 'archived':
            return self._controller._stop(conn, root, 'blocked', 'Project root is unavailable or archived')
        context = self._controller._context(task)
        if not context['project_dir']:
            return self._controller._stop(conn, root, 'blocked', 'Project requires an absolute directory')
        # Back at work: a stop that still stands writes its reason again before this pass ends (_terminal), so an old stop's text never outlives it.
        conn.execute("UPDATE factory_workflow_roots SET phase='project',reason='' WHERE root_id=?", (root['root_id'],))
        root['phase'] = 'project'
        for _round in range(100):
            try:
                # Advance completed nodes within this transaction; never launch providers here.
                for _ in range(100):
                    if not self._advance(conn, root, definition, context, project):
                        break
                else:
                    raise ConfigurationError('Project transition limit exceeded')
                break
            except (ConfigurationError, OSError, ValueError) as exc:
                self._terminal(conn, root, project, 'blocked' if isinstance(exc, ProjectBlocked) else 'human_review', str(exc))
                if project.get('mode') != 'retro':
                    continue   # a task-scoped stop parked that task: schedule the tasks that do not depend on it
                if self._retro(conn, root, definition, context, project):
                    continue   # the supervisor recovered the stop: the project is back at work
                break
        self._save(conn, root, project)
        self._state.mark_reconciled(conn, root['root_id'])
        if project.get('awaiting') and not project.get('terminal'):
            # A pause for a human decision, not a failure: no retro, nothing retired.
            return self._controller._stop(conn, root, 'blocked', 'Awaiting human approval of the art-director plan: ' + project['awaiting']['path'] + (' (mockup: ' + project['awaiting']['mockup'] + ')' if project['awaiting'].get('mockup') else '')
                                          + (' (' + str(len(project['awaiting'].get('explained') or [])) + ' flagged line(s) the director explained are listed in the awaiting record for you to judge)' if project['awaiting'].get('explained') else '') + '. Approve with the note "' + self._approval_phrase(root['root_id'], project) + '" or reject with "REJECT: <feedback>"; no other note approves.')
        return self._state.read_root(conn, root['root_id'])

    def _save(self, conn, root, project):
        conn.execute('INSERT INTO factory_project_execution VALUES(?,?) ON CONFLICT(root_id) DO UPDATE SET document=excluded.document',
                     (root['root_id'], json.dumps(project, sort_keys=True, allow_nan=False)))

    def _node(self, conn, root, definition, context, project, key, kind, profile, instructions, inputs, *, task=None, cycle=0):
        from .workflow_templates import GAME_ART, GAME_AUDIO, current_text
        original = instructions
        for owner, notes in [('artist', GAME_ART), ('sound-designer', GAME_AUDIO)]:
            if profile == owner:
                instructions += '\n' + notes['repair' if kind == 'repair' else 'implement']
        if kind == 'verify' and task:
            for domain, notes in [('art', GAME_ART), ('audio', GAME_AUDIO)]:
                if task['needs'][domain]:
                    instructions += '\n' + notes['verify']
        for spec in (definition.prepare, definition.implement, definition.verify, definition.repair):
            if spec.profile == profile and spec.kind == kind:
                extra = current_text(spec.instructions)
                if profile in ('art-director', 'audio-director'):
                    # Replace the legacy asset-only preflight, preserving captured custom guidance.
                    extra = extra.replace(GAME_ART['prepare'], '').replace(GAME_AUDIO['prepare'], '')
                instructions += '\n' + extra
        approved = refs.authoritative(project.get('reference_records', [])) if key != 'project-scope' else []
        if approved:
            instructions += '\n' + APPROVED_REFERENCES
            if refs.must_inspect(profile, key):
                instructions += '\n' + INSPECTION + '\n' + ROLE_FINDINGS[refs.role_kind(profile, key)]
                if context.get('project_dir'):
                    instructions += '\n' + INSPECT_PATHS.format(paths='; '.join(str(Path(context['project_dir']) / r['path']) for r in approved))
            if profile == 'art-director':
                instructions += '\n' + ART_PLAN
            if profile in ('architect', 'art-director'):
                instructions += '\n' + VISUAL_TRACE
            if key == refs.PLAN_REVIEW_KEY:
                instructions += '\n' + REFERENCE_AUDIT
        elif profile == 'art-director' and kind == 'prepare':
            instructions += '\n' + ART_MOCKUP  # with approved references, ART_PLAN already asks for the mockup
        rows = self._controller._rows(conn, root, key, cycle)
        token = f'{key}:{cycle}'
        if not key.startswith(('project-retro', 'project-resolve')):
            project['last_node'] = token  # the work stage being processed when a stop happens (the retro runs after it); a stage retry re-runs exactly this one
        if token not in project['active_keys']:
            project['active_keys'].append(token)
        retry_requested = token in project.get('retry_keys', [])
        if not rows or retry_requested:
            if approved and refs.must_inspect(profile, key):
                # A stage that must look at the reference cannot be created for a profile that cannot open images.
                problem = refs.vision_problem(profile, self._hermes_home())
                if problem:
                    raise ProjectBlocked('Visual capability missing: ' + problem)
            retry = rows[0]['evidence_retry'] + 1 if rows else 0
            if rows:
                instructions += '\n' + SUPERSEDED.format(ids=', '.join(r['task_id'] for r in reversed(rows)))
                prior = self._controller._result(conn, rows[0]) if kind in ('implement', 'repair') else None
                left = prior.metadata.get('manifest_sha12') if prior is not None and prior.valid else None
                moved = bool((project.get('work') or {}).get('tree_moved'))   # a restored task whose tree changed while it was parked: the attempt's manifest is stale
                if left and left != context.get('manifest') and getattr(self, '_owned_baseline', None) != key and not moved:
                    # A writer that failed or blocked may have edited files and rebuilt the manifest. Its successor starts from that state,
                    # not from the last verified one, or its own start check would reject the tree the predecessor left.
                    context = {**context, 'manifest': left, 'baseline': left}
                    instructions += '\n' + CONTINUES
            stage = StageSpec(key, kind, profile, instructions)
            if project.get('work'):
                project['work'].pop('tree_moved', None)   # the restored card is built from the tree as it is now; a later retry continues from its own attempt again
            self._save(conn, root, project)
            card = project_card(definition, stage, cycle, context, list(dict.fromkeys(inputs)), project, task)
            if retry:
                card['idempotency_key'] += '-r' + str(retry+1)
            with controller_scope(conn, root['root_id'], stage, cycle, retry):
                tid = self._board.create_task(conn, **card)
            self._controller._require_registered(conn, tid, key)
            if retry_requested:
                project['retry_keys'].remove(token)
            self._state.event(conn, root['root_id'], 'stage_created', dict(task_id=tid, key=key, profile=profile, cycle=cycle, execution_version=2))
            return None
        row = rows[0]
        result = self._controller._result(conn, row)
        if result is None:
            task_row = self._board.get_task(conn, row['task_id'])
            if task_row and task_row.status == 'blocked':
                dead = supervisor.dead_worker(conn, row['task_id'])
                if dead:
                    # The dispatcher gave up on the worker process (crash, timeout, provider limit or refusal): the work was not judged,
                    # so this is not the worker's decision and spends no handoff retry. The supervisor (or the rate-limit job) recovers it.
                    project.setdefault('orchestration_log', []).append(dict(kind='worker_infrastructure_failure', key=key, cause=dead['kind'],
                                                                           detail=dead['detail'][:300], at=int(time.time())))
                    raise ProjectBlocked('Worker infrastructure failure (' + dead['kind'] + ') on ' + key + ': ' + dead['detail'])
            if task_row and task_row.status == 'blocked' and kind in ('implement', 'repair'):
                # A writer that gave up through kanban_block (no handoff, so no evidence) is sent back like an unsupported BLOCKED handoff: bounded, no repair budget.
                tries = project.setdefault('handoff_retries', {}).get(token, 0)
                if tries < MAX_HANDOFF_RETRIES:
                    reason = ('Unsupported block: you stopped with kanban_block (' + str(getattr(task_row, 'result', '') or '')[:300] + '). BLOCKED is a last resort after a real attempt, and a writer reports it as a handoff '
                              'with metadata.blocked_reason (and metadata.plan_defect if the task itself is wrong). If the next step is yours to take (regenerate the images, add the include entry, derive the size, '
                              'use the fit tool\'s own options), take it and finish the work.')
                    project['handoff_retries'][token] = tries + 1
                    project.setdefault('orchestration_log', []).append(dict(kind='handoff_retry', key=key, attempt=tries + 1, reason=reason[:600], at=int(time.time())))
                    project.setdefault('handoff_rejections', {})[key] = self._rejection(conn, row, None, kind, key, cycle, root, tries + 1, reason, MAX_HANDOFF_RETRIES)
                    project.setdefault('retry_keys', []).append(token)
                    self._state.event(conn, root['root_id'], 'handoff_rejected', dict(key=key, task_id=row['task_id'], reason=reason[:600], attempt=tries + 1))
                    return self._node(conn, root, definition, context, project, key, kind, profile, original, [*inputs, row['task_id']], task=task, cycle=cycle)
            if not task_row or task_row.status in ('blocked', 'triage', 'archived'):
                raise ProjectBlocked('Project stage requires intervention: ' + key)
            return None
        if result.valid and isinstance(result.metadata.get('artifacts'), list):
            result.metadata['artifacts'] = dedupe_artifacts(result.metadata['artifacts'])
        reason = None if not result.valid else (self._unsupported_block(conn, kind, profile, result) or self._inspection_problem(conn, project, profile, key, result, context))
        if result.valid and not reason and kind == 'verify' and task and needs_play_test(project, task):
            reason = self._playable_problem(project, row, result)
        if not result.valid or reason:
            reason = reason or result.reason
            scan = 'Scan candidates' in reason
            budget_key, limit = (token + ':scan', MAX_SCAN_RETRIES) if scan else (token, MAX_HANDOFF_RETRIES)
            tries = project.setdefault('handoff_retries', {}).get(budget_key, 0)
            if reason in NOT_RETRYABLE or tries >= limit:
                raise ConfigurationError(reason + ': ' + key)
            self._refuse_repeat(project, key, token, reason, lambda: project['handoff_retries'].__setitem__(budget_key, limit))
            # A malformed handoff is a worker slip, not a failed milestone: retry only this stage, telling the worker exactly what to fix.
            project['handoff_retries'][budget_key] = tries + 1
            project.setdefault('orchestration_log', []).append(dict(kind='handoff_retry', key=key, attempt=tries + 1, reason=reason, at=int(time.time())))
            project.setdefault('handoff_rejections', {})[key] = dict(self._rejection(conn, row, result, kind, key, cycle, root, tries + 1, reason, limit), token=token)
            project.setdefault('retry_keys', []).append(token)
            self._state.event(conn, root['root_id'], 'handoff_rejected', dict(key=key, task_id=row['task_id'], reason=reason, attempt=tries + 1))
            return self._node(conn, root, definition, context, project, key, kind, profile, original, [*inputs, row['task_id']], task=task, cycle=cycle)
        if result.metadata['verdict'] == 'BLOCKED':
            # A BLOCKED stage stops the project for a human. A declared plan_defect is informational only: nothing routes on it.
            blocked = dict(key=key, profile=profile, task_id=row['task_id'], run_id=result.run_id, cycle=cycle,
                           verdict='BLOCKED', artifacts=result.metadata.get('artifacts', []), reason=result.metadata.get('blocked_reason', key))
            if not any(h.get('task_id') == row['task_id'] and h.get('run_id') == result.run_id for h in project['history']):
                project['history'].append(blocked)
                self._state.event(conn, root['root_id'], 'project_stage_blocked', blocked)
                self._refund_tool_defect(conn, root, project, kind, key, row, result)
            conflicts = result.metadata.get('spec_conflicts')
            if conflicts and task and isinstance(conflicts, list):
                binding = {c['id'] for c in constraints_of(project, task['id'])}
                named = sorted({str(c.get('constraint')) for c in conflicts if isinstance(c, dict)})
                if named and not binding & set(named):
                    # Every named constraint binds another task (an older card listed them all): the writer's reason stands as a plain block.
                    project.setdefault('orchestration_log', []).append(dict(kind='spec_conflict_not_binding', task=task['id'], constraints=named, by=profile, at=int(time.time())))
                    conflicts = None
            if conflicts:
                raise ProjectBlocked('Specification conflict reported by ' + profile + ': ' + result.metadata.get('blocked_reason', key)
                                     + ' [' + ', '.join(c['constraint'] for c in result.metadata['spec_conflicts']) + ']. A human must decide.')
            defect = result.metadata.get('tool_defect')
            if isinstance(defect, str) and defect.strip():
                raise ProjectBlocked('Tool defect reported by ' + profile + ': ' + defect.strip() + '. This is a tooling or workflow defect, not a failed repair: it is not held against the product repair budget. '
                                     'Fix the tool or its instruction, then resume. (' + result.metadata.get('blocked_reason', key) + ')')
            defect = result.metadata.get('plan_defect')
            raise ProjectBlocked('Stage blocked: ' + result.metadata.get('blocked_reason', key)
                                 + (' Plan defect: ' + defect.strip() + ' Choose a replan or a plan correction under Handle it.' if isinstance(defect, str) and defect.strip() else ''))
        self._controller._accept(conn, row, result)
        project['active_keys'].remove(token)
        history = dict(key=key, profile=profile, task_id=row['task_id'], run_id=result.run_id, cycle=cycle,
                       verdict=result.metadata['verdict'], manifest=result.metadata.get('manifest_sha12'),
                       findings=result.metadata.get('findings', []), failed_checks=result.metadata.get('failed_checks', []),
                       artifacts=result.metadata.get('artifacts', []))
        if not any(h.get('task_id') == row['task_id'] and h.get('run_id') == result.run_id for h in project['history']):
            project['history'].append(history)
            self._state.event(conn, root['root_id'], 'project_stage_accepted', history)
        return row, result

    @staticmethod
    def _refuse_repeat(project, key, token, reason, exhaust):
        """A worker that was told exactly what was wrong and comes back with the same problem will not fix it by being told again: the
        instruction, the validator or the tooling is the likelier cause. Stop with that diagnosis instead of re-running the same stage with
        the same context. The stage's budget counts as spent (``exhaust``), so the human recovery paths are those of an exhausted budget:
        fix the cause and re-evaluate the kept output, retry the stage, or grant extra_handoff_retries."""
        previous = (project.get('handoff_rejections') or {}).get(key)
        if previous and previous.get('token') == token and previous.get('reason') == reason:
            exhaust()
            project.setdefault('orchestration_log', []).append(dict(kind='repeated_rejection', key=key, reason=reason[:600], at=int(time.time())))
            raise ConfigurationError('Repeated rejection, not retried: ' + key + ' was sent back with "' + reason[:300] + '" and returned the same problem. '
                                     'Re-running it unchanged would repeat the result, so the cause is most likely in the stage instructions, the handoff check or a tool, '
                                     'not in the worker. Fix that cause, then resume (the stage output is re-checked; no completed work is redone): ' + key)

    @staticmethod
    def _approval_phrase(root_id, project):
        """The exact words that approve the awaiting plan: bound to this root, the plan's hash and the approved-references digest."""
        awaiting = project['awaiting']
        return f"APPROVE {root_id} {awaiting['sha256'][:12]} {(awaiting.get('references_digest') or project.get('references_digest') or 'none')[:12]}"

    def _reference_plan_errors(self, project, context, document, tasks):
        """Reference-related plan problems (contradicting task text, traceability, an unamended bible), tolerant of a plan that also fails the schema check."""
        if tasks is None:
            raw = document.get('tasks') if isinstance(document, dict) else None
            tasks = [describe_task(dict(t, id=str(t.get('id')), title=str(t.get('title', '')), visual=t.get('visual') if isinstance(t.get('visual'), list) else []))
                     for t in (raw if isinstance(raw, list) else []) if isinstance(t, dict)]
        errors = []
        records = project['reference_records']
        texts = {'task ' + t['id']: task_text(t) for t in tasks}
        carried = {'task ' + t['id']: [i for i in t.get('visual', []) if isinstance(i, str)] for t in tasks}
        clash = refs.find_contradictions(records, texts, carried)
        if clash:
            errors.append('Task text contradicts, defers or replaces approved reference requirements: ' + self._describe(clash))
        errors += refs.traceability_errors(records, tasks, self._bible_contradictions(project, context))
        return errors

    @staticmethod
    def _open_candidates(project):
        """Explained scan candidates (director and architect prose) nobody has resolved yet."""
        resolved = set(project.get('scan_resolved', []))
        return [c for group in project.get('explained_candidates', {}).values() for c in group if c['id'] not in resolved]

    @staticmethod
    def _hermes_home():
        return refs.hermes_root(os.environ, Path.home() / '.hermes')

    @staticmethod
    def _describe(findings):
        return '; '.join(f"{c['requirement']} [{c['kind']}: '{c['keyword']}'] {c['document']}:{c['line']}: {c['text']}" for c in findings[:5])

    def _unsupported_block(self, conn, kind, profile, result):
        """A writer that finishes BLOCKED must say why. Any stated cause (blocked_reason, plan_defect, spec_conflicts, tool_defect) is accepted as written
        and goes to the human; blocked_evidence is optional supporting detail and is never matched against the session log. Only a BLOCKED with no
        account at all is sent back (bounded handoff retry, no repair budget)."""
        meta = result.metadata
        if kind not in ('implement', 'repair') or meta.get('verdict') != 'BLOCKED':
            return None
        if meta.get('spec_conflicts') or any(isinstance(meta.get(k), str) and meta[k].strip() for k in ('blocked_reason', 'plan_defect', 'tool_defect', 'blocked_summary')):
            return None
        return ('BLOCKED without a reason. BLOCKED is a last resort after a real attempt: if the next step is yours (add an include entry, derive a size, copy a plan), '
                'take it and finish; otherwise say what stopped you in metadata.blocked_reason (and metadata.plan_defect if the task itself is wrong).')

    def _playable_problem(self, project, row, result):
        metadata = result.metadata
        if metadata['verdict'] != 'PASS' or metadata.get('environment_blocked') or tool_blockers(metadata):
            return None  # Ordinary failures and environment stops go to the existing gate.
        try:
            proof = playable_evidence(metadata['artifacts'], row['task_id'], result.run_id, project['work']['manifest'])
        except ConfigurationError as exc:
            return 'Gameplay verification rejected. ' + str(exc) + '. Run fw.py playable and retain its playable.json.'
        try:
            events = refs.tool_events('verifier', metadata.get('worker_session_id'), self._hermes_home())
        except ConfigurationError as exc:
            raise ProjectBlocked('Cannot check the gameplay verifier session. ' + str(exc)) from exc
        if not ran_play_test(events, proof['receipt']):
            return 'The verifier session has no successful terminal run of fw.py playable matching playable.json. Rerun it on this snapshot.'
        project['work']['playable'] = proof
        return None

    def _inspection_problem(self, conn, project, profile, key, result, context):
        """A stage that decides or judges visuals must prove it opened each approved reference image. None when satisfied or not required.

        Proof is the worker's own session log: a successful vision_analyze call on the exact reference file. A well-formed JSON file alone is not evidence."""
        records = project.get('reference_records', [])
        if (not refs.authoritative(records) and profile == 'art-director' and key == 'project-art-director' and result.metadata.get('verdict') != 'BLOCKED'
                and not refs.plan_mockup(result.metadata.get('artifacts') or [])):
            # Every art plan reaches the human with a picture, not only plans for runs with approved references.
            return ('Art plan rejected: no representative mockup. Generate plan-mockup.png (a PNG of at least 640x360, 20 KB or more) with the image-generation tool, '
                    'describe it in PLAN.md under a "Representative mockup" heading, and retain it as a completion artifact next to PLAN.md.')
        records = project.get('reference_records', [])
        if not refs.authoritative(records) or not refs.must_inspect(profile, key) or result.metadata.get('verdict') == 'BLOCKED':
            return None
        try:
            try:
                inspection = refs.validate_inspection(retained_json(result.metadata['artifacts'], 'reference-inspection.json'), records)
            except ConfigurationError as exc:
                return 'Reference inspection rejected: ' + str(exc)
            try:
                run = self._board.get_run(conn, result.run_id)
                session = (getattr(run, 'metadata', None) or {}).get('worker_session_id')
            except Exception:
                session = None
            root = Path(context['project_dir'])
            wanted = {r['id']: root / r['path'] for r in refs.authoritative(records)}
            mockup = refs.plan_mockup(result.metadata['artifacts']) if profile == 'art-director' else None
            if mockup:
                wanted['plan-mockup'] = mockup
            try:
                absent = refs.vision_proof(profile, session, self._hermes_home(), wanted, scratch_ok={'plan-mockup'})
            except ConfigurationError as exc:
                # The log or the worker session is missing or unreadable: that is the factory's problem, not a worker slip. Stop for recovery; no worker retry is spent.
                raise ProjectBlocked('Image inspection cannot be verified for ' + profile + ' (' + str(exc) + '). This is an infrastructure fault, not a worker defect; recover and resume.') from exc
            if absent:
                return ('Reference inspection rejected: the worker session shows no successful vision_analyze call on ' + ', '.join(
                    f"{i} ({wanted[i]})" for i in absent) + '. Open each approved image with vision_analyze before describing it.')
            if profile == 'art-reviewer':
                shots = {Path(a).name: a for a in result.metadata['artifacts'] if Path(a).suffix.lower() in refs.IMAGE_SUFFIXES}
                if shots:
                    unopened = refs.vision_proof(profile, session, self._hermes_home(), shots, scratch_ok=set(shots))
                    seen = refs.viewed_images(profile, session, self._hermes_home())
                    unopened = [name for name in unopened if not refs.viewed_via_lint_views(name, seen)]  # the lint's own renders of an asset count as viewing it
                if shots and len(unopened) == len(shots):
                    return 'Reference inspection rejected: the worker session shows the reviewer never opened any of the rendered screenshots with vision_analyze.'
            kind = refs.role_kind(profile, key)
            images = [Path(a) for a in result.metadata['artifacts'] if Path(a).suffix.lower() in refs.IMAGE_SUFFIXES]
            tasks = []
            if kind == 'carry':
                tasks = [t for t in retained_json(result.metadata['artifacts'], 'project-plan.json').get('tasks', []) if isinstance(t, dict) and isinstance(t.get('id'), str)]
            elif kind == 'plan_check':
                tasks = project.get('tasks', [])
            current = self._current(project) if project.get('work') or project.get('mode') == 'integration' else None
            owned = None   # the only art review is the final one: it answers for every approved requirement
            try:
                refs.validate_role_findings(inspection, records, kind, tasks, [p.name for p in images], result.metadata.get('findings', []), result.metadata.get('verdict'), only=owned)
            except ConfigurationError as exc:
                return 'Reference inspection rejected: ' + str(exc)
            if key == refs.PLAN_REVIEW_KEY:
                candidates = self._open_candidates(project)
                if candidates:
                    ruled = refs.validate_adjudication(retained_json(result.metadata['artifacts'], 'scan-adjudication.json'), candidates)
                    for entry in ruled:
                        if entry['verdict'] == 'contradiction' and not any(entry['id'] in f and is_blocking(f) for f in result.metadata.get('findings', [])):
                            raise ConfigurationError('A contradiction ruling on ' + entry['id'] + ' needs a BLOCKER/HIGH finding naming that id')
            if profile == 'art-director':
                if not mockup:
                    raise ConfigurationError('The art plan has no representative mockup: retain plan-mockup.png (a PNG of at least 640x360) next to PLAN.md; it stays subordinate to the approved reference')
                plan_text = next((Path(a).read_text(errors='replace') for a in result.metadata['artifacts'] if Path(a).name == 'PLAN.md' or re.fullmatch(r'PLAN_[0-9]+\.md', Path(a).name)), '')
                refs.validate_art_plan(plan_text)
            if profile in ('art-director', 'architect'):
                plan = next((Path(a) for a in result.metadata['artifacts'] if Path(a).name == 'PLAN.md' or re.fullmatch(r'PLAN_[0-9]+\.md', Path(a).name)), None)
                text = plan.read_text(errors='replace') if plan and plan.is_file() else ''
                missing = [r['id'] for r in refs.required_requirements(records) if not re.search(r'\b' + re.escape(r['id']) + r'\b', text)]
                if missing:
                    raise ConfigurationError('PLAN.md does not carry approved visual requirement(s): ' + ', '.join(missing))
                clash = refs.find_contradictions(records, {profile + ' PLAN.md': text})
                unresolved, explained = refs.split_explained(clash, inspection.get('scan_explanations'))
                project.setdefault('explained_candidates', {})[profile] = explained
                if unresolved:
                    raise ConfigurationError('Scan candidates in PLAN.md: ' + self._describe(unresolved) + '. Reword each, or explain it in a top-level "scan_explanations" list of '
                                             '{"quote":"<15+ characters of the flagged text>","requirement_id":"V..","explanation":"<why it is not a contradiction, 40+ characters>"}. '
                                             'An explained candidate is shown to the human and ruled on by the plan reviewer; it is not dismissed.')
        except ProjectBlocked:
            raise
        except ConfigurationError as exc:
            return 'Approved-reference check rejected: ' + str(exc)
        return None

    def _refresh_references(self, project, context):
        """Load the approved references; they are frozen for the run: a changed image or references file needs a human."""
        loaded = refs.load_references(context['project_dir'])
        if loaded['problems']:
            raise ProjectBlocked('; '.join(loaded['problems']) + '. A human must re-approve the reference.')
        prior = project.get('references_digest')
        if prior and loaded['digest'] != prior:
            raise ProjectBlocked('Approved references changed during the run. A human must re-approve them (resume with a note) before work continues.')
        project['reference_records'] = loaded['references']
        project['references'] = refs.view(loaded['references'])
        project['references_digest'] = loaded['digest']
        project['references_source'] = loaded['source']
        return loaded['references']

    @staticmethod
    def _bible_contradictions(project, context):
        """The existing style bible against the approved references."""
        documents = {}
        for name in ('art/style/STYLE.md', 'art/style/style.json'):
            path = Path(context['project_dir']) / name
            if path.is_file():
                documents[name] = path.read_text(errors='replace')
        return refs.find_contradictions(project.get('reference_records', []), documents)

    def _rejection(self, conn, row, result, kind, key, cycle, root, attempt, reason=None, limit=MAX_HANDOFF_RETRIES):
        """What a retried worker is told: the exact reason, the required identity/schema, and the valid part of what it sent."""
        kept = {}
        try:
            run = self._board.get_run(conn, row.get('active_run_id'))
            sent = getattr(run, 'metadata', None) or {}
            kept = {k: v for k, v in sent.items() if k not in ('artifacts', 'worker_session_id')} if isinstance(sent, dict) else {}
            if len(json.dumps(kept, default=str)) > 4000:
                kept = {k: v for k, v in kept.items() if k in ('contract', 'workflow_contract', 'root', 'stage_key', 'cycle', 'stage', 'verdict', 'manifest_sha12')}
        except Exception:
            kept = {}
        required = dict(contract='factory-worker/v2', workflow_contract='factory-workflow/v1', root=root['root_id'], stage_key=key,
                        cycle=cycle + 1, verdict='one of ' + ' | '.join(VERDICTS[kind]))
        # The identity comes from required_identity only: a wrong value in the "valid" part would be resent as it was.
        kept = {k: v for k, v in kept.items() if k not in ('contract', 'workflow_contract', 'root', 'stage_key', 'cycle')}
        return dict(attempt=attempt, max_attempts=limit, rejected_task=row['task_id'], reason=reason or result.reason, required_identity=required,
                    instruction='Resubmit the handoff with the missing or wrong fields corrected. Keep what was valid; redo work only if the reason requires it. '
                                'Prior attachments are readable from the rejected task: read them there, write your files again under $HERMES_KANBAN_WORKSPACE in THIS run and list those new absolute paths in '
                                'kanban_complete(artifacts=[...]); never list paths from the rejected task or from any cache or scratch folder.',
                    previous_valid_metadata=kept)

    @staticmethod
    def _inputs(project):
        return [p['task_id'] for p in project['plans']]

    @staticmethod
    def _current(project):
        if project['mode'] == 'integration':
            return project['integration']
        done = {t['id'] for t in project['completed']}
        if project.get('work'):
            # The task in progress, wherever it sits in the plan (a stop elsewhere may have parked an earlier task). A record from before parking existed has no active_task.
            wanted = project.get('active_task')
            return next((t for t in project['tasks'] if t['id'] == wanted), None) if wanted else next((t for t in project['tasks'] if t['id'] not in done), None)
        parked = set(project.get('parked') or {})
        return next((t for t in project['tasks'] if t['id'] not in done and t['id'] not in parked and set(t['dependencies']) <= done), None)

    @staticmethod
    def _incomplete(project):
        done = {t['id'] for t in project['completed']}
        return [t for t in project['tasks'] if t['id'] not in done]

    @staticmethod
    def _prefix(project, task):
        # A replanned task may reuse an ID; '.' cannot occur in task IDs, so generations never share stage keys.
        gen = project.get('gen', 0)
        return 'task-' + task['id'] + (f'.g{gen}' if gen else '')

    @staticmethod
    def _panel(task, work, qa=False):
        """Reviewers for this cycle. Final integration always gets the complete panel on the delivered manifest.
        `qa`: the run opted in (QA_TESTER: yes) and the project is a Unity game, so the QA tester plays the integrated game."""
        integration = is_delivery(task, work)
        if not integration and work.get('review_at_integration'):
            return []
        profiles = review_profiles(task['needs'])
        if integration and qa:
            profiles.append('qa-tester')
        if not integration:
            # The art reviewer is ONE final visual gate on the complete, assembled and engine-rendered game. No individual task is visually reviewed or blocked on how an asset
            # looks: its technical checks (files, opacity, integrity, build, tests) stay with the verifier.
            profiles = [p for p in profiles if p != 'art-reviewer']
        scoped = None if integration else work.get('panel')
        return [p for p in profiles if p in scoped] if scoped else profiles

    @staticmethod
    def _defect(results):
        return next((r.metadata['plan_defect'].strip() for r in results
                     if isinstance(r.metadata.get('plan_defect'), str) and r.metadata['plan_defect'].strip()), None)

    @staticmethod
    def _plan_classes(project, result, blocking):
        """Each blocking plan-review finding is a localized correction or an architectural defect. A human decision classifies the current
        findings by id; otherwise the reviewer's own classification counts; anything unclassified is architectural."""
        reported = result.metadata.get('finding_classes') or {}
        override = project.get('plan_class_overrides') or {}
        human = set(override.get('ids', [])) if override.get('gen') == project.get('gen', 0) else set()
        return {finding_id(f): 'correction' if finding_id(f) in human else reported.get(finding_id(f), 'architectural') for f in blocking}

    def _plan_correction(self, conn, root, definition, context, project):
        """Bounded, targeted correction of the approved plan: it may change wording, metadata and constraints only. The correction is checked
        mechanically (structure, task architecture, original baselines) and then reviewed only for the findings and the requirements they touch."""
        correction, gen = project['correction'], project['correction']['gen']
        attempt, reviewer = correction['attempt'], CODE_REVIEWER
        key = f'project-plan-correction-g{gen}'
        listing = '\nFINDINGS TO CORRECT ' + json.dumps(correction['findings'], sort_keys=True)
        if correction.get('optional'):
            listing += '\nNON-BLOCKING SUGGESTIONS (address where cheap) ' + json.dumps(correction['optional'], sort_keys=True)
        inputs = [*self._inputs(project), correction['review_task']]
        node = self._node(conn, root, definition, context, project, key, 'prepare', 'architect', PLAN_CORRECTION + listing, inputs, cycle=attempt)
        if not node:
            return False
        row, result = node
        try:
            document = retained_json(result.metadata['artifacts'], 'project-plan.json')
            tasks = validate_plan(document, project['scope'], playable_first=project.get('workflow', {}).get('playable_first', False))
            constraints = validate_plan_constraints(document.get('constraints'))
        except ConfigurationError as exc:
            return self._correction_failed(conn, root, project, correction, key, 'Corrected plan failed structural validation: ' + str(exc))
        if plan_architecture_diff(project['tasks'], tasks):
            changed = plan_architecture_diff(project['tasks'], tasks)
            reason = 'Plan correction changed the architecture (' + ', '.join(changed) + ')'
            # A correction that outgrew its remit becomes a full architectural replan (full plan review, normal replan budget); only an exhausted budget stops for a human.
            if self._replan(conn, root, project, None, reason, correction['findings'], [correction['review_task'], row['task_id']]):
                project.pop('correction', None)
                project.setdefault('orchestration_log', []).append(dict(kind='plan_correction_escalated', generation=gen, reason=reason[:300], at=int(time.time())))
                return True
            raise ConfigurationError(reason + ': that needs an architectural replan, and the replan budget is exhausted; grant extra_replans and resume')
        evidence = plan_evidence('architect', row['task_id'], result.metadata)
        previous = next(p for p in project['plans'] if p['profile'] == 'architect')
        try:
            lost = missing_baseline_tokens(Path(previous['path']).read_text(), Path(evidence['path']).read_text())
        except OSError as exc:
            raise ConfigurationError('Cannot compare the corrected plan text with the approved plan: ' + str(exc))
        if lost:
            return self._correction_failed(conn, root, project, correction, key, 'Corrected plan dropped original integrity baselines (keep them, labelled as baseline): ' + ', '.join(lost[:8]))
        review = self._node(conn, root, definition, context, project, f'project-plan-correction-review-g{gen}', 'prepare', reviewer,
                            PLAN_CORRECTION_REVIEW + listing, [*inputs, row['task_id']], cycle=attempt)
        if not review:
            return False
        review_row, verdict = review
        if not any(Path(p).name.startswith('PLAN-REVIEW') and Path(p).suffix == '.md' for p in verdict.metadata['artifacts']):
            raise ConfigurationError('Focused plan review did not retain PLAN-REVIEW.md')
        defect = self._defect([verdict])
        if defect:
            raise ConfigurationError('Plan correction review found an architectural change: ' + defect)
        remaining = [reviewer + ':' + f for f in blocking_findings(verdict.metadata.get('findings', []), verdict.metadata.get('verdict'))]
        if remaining:
            return self._correction_failed(conn, root, project, correction, key, 'The focused review found unresolved findings', remaining)
        project['plans'] = [p for p in project['plans'] if p['profile'] != 'architect'] + [evidence]
        project.update(plan_constraints=constraints, mode='tasks')
        project.pop('correction', None)
        project.pop('replan', None)
        project['plan_corrections'][str(gen)] = attempt + 1
        project.setdefault('orchestration_log', []).append(dict(kind='plan_correction_accepted', generation=gen, attempts=attempt + 1, at=int(time.time())))
        self._state.event(conn, root['root_id'], 'project_plan_corrected', dict(generation=gen, attempts=attempt + 1, task_id=row['task_id'], review_task=review_row['task_id']))
        return True

    def _correction_failed(self, conn, root, project, correction, key, reason, findings=None):
        used = correction['attempt'] + 1
        project['plan_corrections'][str(correction['gen'])] = used
        project.setdefault('orchestration_log', []).append(dict(kind='plan_correction_failed', generation=correction['gen'], attempt=used, reason=reason[:400], at=int(time.time())))
        self._state.event(conn, root['root_id'], 'project_plan_correction_failed', dict(generation=correction['gen'], attempt=used, reason=reason[:1000]))
        if used >= MAX_PLAN_CORRECTIONS:
            raise ConfigurationError(f'Plan correction budget exhausted after {used} attempts: {reason}')
        correction.update(attempt=used, findings=findings or correction['findings'])
        project.setdefault('handoff_rejections', {})[key] = dict(attempt=used, max_attempts=MAX_PLAN_CORRECTIONS, reason=reason,
            instruction='Fix only what remains; the same limits apply: no task, owner or dependency change, and original baselines stay.')
        return True

    def _replan(self, conn, root, project, task, reason, findings, inputs):
        """Return the project to the architect. Bounded; completed tasks stay frozen."""
        grants = project.get('replan_grants', {})
        if project.get('replans', 0) >= MAX_REPLANS + grants.get('granted', 0):
            return False
        if project.get('replans', 0) >= MAX_REPLANS:
            # This replan runs on a human grant: record the consumption.
            grants['consumed'] = grants.get('consumed', 0) + 1
            grants.setdefault('log', []).append(dict(kind='consumed', replan=project.get('replans', 0) + 1, reason=reason[:300], at=int(time.time())))
            self._state.event(conn, root['root_id'], 'project_replan_grant_consumed', dict(consumed=grants['consumed'], granted=grants['granted']))
        project.update(replans=project.get('replans', 0) + 1, gen=project.get('gen', 0) + 1, mode='planning',
                       replan=dict(reason=reason, task=task['id'] if task else None, findings=list(findings)[:15],
                                   inputs=list(dict.fromkeys(inputs))))
        project.pop('work', None)
        project.pop('active_task', None)
        project.pop('task_guidance', None)   # guidance was about the tasks of the plan being replaced
        if project.get('parked'):
            # Parked work belongs to the generation being replaced (its stage keys carry it); the replanned tasks start fresh, and the drop is recorded.
            project.setdefault('orchestration_log', []).append(dict(kind='parked_dropped_by_replan', tasks=sorted(project['parked']), at=int(time.time())))
            project.pop('parked')
        project.pop('integration', None)
        self._state.event(conn, root['root_id'], 'project_replan', project['replan'])
        project['history'].append(dict(replan=project['replans'], **project['replan']))
        return True

    def _advance(self, conn, root, definition, context, project):
        mode = project['mode']
        if mode not in ('retro', 'finished'):
            self._refresh_references(project, context)
        if mode == 'retro':
            return self._retro(conn, root, definition, context, project)
        if mode == 'finished':
            return False
        if mode == 'resolving':
            return self._resolve(conn, root, definition, context, project)
        if mode == 'scope':
            node = self._node(conn, root, definition, context, project, 'project-scope', 'prepare', 'factory-orchestrator', SCOPE, [])
            if not node:
                return False
            row, result = node
            scope = validate_scope(result.metadata.get('project_scope'))
            for task_type, domain in [('art', 'art'), ('audio', 'audio')]:
                if definition.task_type == task_type and not scope[domain]:
                    raise ConfigurationError('Scope contradicts the submitted asset task type')
            project.update(scope=scope, scope_task=row['task_id'], planners=planning_profiles(scope), mode='planning')
            project['workflow'] = capture_workflow(context, result.metadata, definition.task_type)
            project['plans'].append(plan_evidence('factory-orchestrator', row['task_id'], result.metadata))
            return True
        if mode == 'planning':
            captured = {p['profile'] for p in project['plans']}
            missing = [p for p in project['planners'] if p != 'architect' and p not in captured]
            if missing:
                # Directors only read the request and scope and write nothing shared, so they plan concurrently.
                inputs, progressed = self._inputs(project), False
                for profile in missing:
                    node = self._node(conn, root, definition, context, project, 'project-' + profile, 'prepare', profile, DIRECTOR, inputs,
                                      cycle=project.get('director_gen', {}).get(profile, 0))
                    if node:
                        project['plans'].append(plan_evidence(profile, node[0]['task_id'], node[1].metadata))
                        progressed = True
                return progressed
            art = next((p for p in project['plans'] if p['profile'] == 'art-director'), None)
            if art and project.get('approvals', {}).get('art-director', {}).get('sha256') != art['sha256']:
                # Visual direction is a human call: nothing is architected on an art plan nobody approved.
                if project.get('awaiting', {}).get('sha256') != art['sha256']:
                    project['awaiting'] = dict(profile='art-director', sha256=art['sha256'], path=art['path'], task_id=art['task_id'], references_digest=project.get('references_digest', ''), explained=[dict(id=c['id'], requirement=c['requirement'], text=c['text'], explanation=c['explanation']) for c in project.get('explained_candidates', {}).get('art-director', [])],
                                           **({'mockup': art['mockup']} if art.get('mockup') else {}))
                    self._state.event(conn, root['root_id'], 'project_awaiting_human', project['awaiting'])
                return False
            gen, replan = project.get('gen', 0), project.get('replan')
            light_plan = project.get('workflow', {}).get('light_candidate') and not replan
            playable_first = project.get('workflow', {}).get('playable_first', False)
            node = self._node(conn, root, definition, context, project, 'project-architect', 'prepare', 'architect',
                              ARCHITECT + ('\n' + LIGHT_PLAN if light_plan else '') + ('\n' + PLAYABLE_PLAN if playable_first else '')
                              + ('\n' + REPLAN if replan else ''),
                              [*self._inputs(project), *(replan or {}).get('inputs', [])], cycle=gen)
            if not node:
                return False
            row, result = node
            added = scope_additions(result.metadata.get('scope_additions'), project['scope'])
            if added:
                # The orchestrator's choice is not final: the architect may widen it once, never narrow it.
                if project.get('scope_amended'):
                    raise ConfigurationError('Project scope can be amended only once')
                project['scope'] = {**project['scope'], **dict.fromkeys(added, True)}
                project.update(scope_amended=added, planners=planning_profiles(project['scope']))
                self._state.event(conn, root['root_id'], 'project_scope_amended', dict(added=added, scope=project['scope'], task_id=row['task_id']))
                if {'art', 'audio'} & set(added):
                    project['gen'] = gen + 1
                    return True
            evidence = plan_evidence('architect', row['task_id'], result.metadata)
            try:
                plan_document = retained_json(result.metadata['artifacts'], 'project-plan.json')
                errors, tasks, plan_constraints, kept_stale = [], None, None, []
                try:
                    tasks = validate_plan(plan_document, project['scope'], playable_first=playable_first)
                    plan_constraints = validate_plan_constraints(plan_document.get('constraints'))
                except ConfigurationError as exc:
                    errors.append(str(exc))
                if tasks is not None:
                    tasks, passed_errors, kept_stale = self._keep_passed_tasks(project, tasks)
                    errors += passed_errors
                if refs.authoritative(project.get('reference_records', [])):
                    # All structural problems are reported together, even when the schema check failed: one error per retry would exhaust the budget.
                    errors += self._reference_plan_errors(project, context, plan_document, tasks)
                if errors:
                    raise ConfigurationError('; '.join(errors))
            except ConfigurationError as exc:
                # Structural failure, not an architectural one: the architect corrects it with the exact errors, off the replan budget.
                tries = project.setdefault('plan_validation_retries', {}).get(str(gen), 0)
                if tries >= MAX_PLAN_VALIDATION_RETRIES:
                    raise ConfigurationError(f'Plan still failed validation after {tries} corrections: {exc}')
                self._refuse_repeat(project, 'project-architect', f'project-architect:{gen}', 'Plan failed structural validation: ' + str(exc),
                                    lambda: project['plan_validation_retries'].__setitem__(str(gen), MAX_PLAN_VALIDATION_RETRIES))
                project['plan_validation_retries'][str(gen)] = tries + 1
                project.setdefault('handoff_rejections', {})['project-architect'] = dict(
                    attempt=tries + 1, max_attempts=MAX_PLAN_VALIDATION_RETRIES, rejected_task=row['task_id'], token=f'project-architect:{gen}',
                    reason='Plan failed structural validation: ' + str(exc), required_schema=PLAN_SCHEMA,
                    instruction='Correct only what the validation errors name, keep every valid part of the plan, and resubmit project-plan.json. '
                                'Your previous attachments are readable from the rejected task.')
                project.setdefault('retry_keys', []).append(f'project-architect:{gen}')
                project.setdefault('orchestration_log', []).append(dict(kind='plan_validation_retry', generation=gen, attempt=tries + 1, reason=str(exc)[:400], at=int(time.time())))
                self._state.event(conn, root['root_id'], 'plan_validation_rejected', dict(generation=gen, attempt=tries + 1, reason=str(exc)[:1000]))
                return True
            if kept_stale:
                project.setdefault('orchestration_log', []).append(dict(kind='passed_task_kept', tasks=kept_stale, generation=gen, at=int(time.time())))
            project['plans'] = [p for p in project['plans'] if p['profile'] != 'architect'] + [evidence]
            project.update(tasks=tasks, plan_constraints=plan_constraints, mode='plan_review' if PLAN_REVIEW_ENABLED else 'tasks')
            select_workflow(project, tasks, context)
            if project.get('workflow'):
                self._state.event(conn, root['root_id'], 'project_workflow_selected', project['workflow'])
            self._state.event(conn, root['root_id'], 'project_plan_captured', dict(tasks=tasks, plans=project['plans'], generation=gen))
            if not PLAN_REVIEW_ENABLED:
                project.pop('replan', None)
                self._state.event(conn, root['root_id'], 'project_plan_approved', dict(task_id=row['task_id'], reviewer=None, generation=gen, review='disabled'))
            return True
        if mode == 'plan_review' and not PLAN_REVIEW_ENABLED:
            # A project stopped in the old review stage: approve its captured plan without a reviewer.
            project.pop('replan', None)
            project['mode'] = 'tasks'
            self._state.event(conn, root['root_id'], 'project_plan_approved', dict(task_id=None, reviewer=None, generation=project.get('gen', 0), review='disabled'))
            return True
        if mode == 'plan_review':
            # The plan is the most expensive thing to get wrong, so it is reviewed before any task is written.
            gen = project.get('gen', 0)
            reviewer = CODE_REVIEWER
            node = self._node(conn, root, definition, context, project, 'project-plan-review', 'prepare', reviewer, PLAN_REVIEW,
                              self._inputs(project), cycle=gen)
            if not node:
                return False
            row, result = node
            if not any(Path(p).name.startswith('PLAN-REVIEW') and Path(p).suffix == '.md' for p in result.metadata['artifacts']):
                raise ConfigurationError('Plan review did not retain PLAN-REVIEW.md')
            candidates = self._open_candidates(project)
            if candidates:
                ambiguous = [e for e in refs.validate_adjudication(retained_json(result.metadata['artifacts'], 'scan-adjudication.json'), candidates) if e['verdict'] == 'ambiguous']
                if ambiguous:
                    raise ProjectBlocked('Plan prose the reviewer could not rule on needs a human: ' + '; '.join(f"{e['id']} ({e['rationale'][:120]})" for e in ambiguous)
                                         + '. Resume with "SCAN-BENIGN <id>" for each you accept; anything else asks the reviewer again.')
            blocking = [reviewer + ':' + f for f in blocking_findings(result.metadata.get('findings', []), result.metadata.get('verdict'))]
            if blocking:
                classes = self._plan_classes(project, result, blocking)
                if all(kind == 'correction' for kind in classes.values()):
                    # Localized wording, metadata or consistency defects: corrected in place, off the architectural replan budget.
                    used = project.setdefault('plan_corrections', {}).get(str(gen), 0)
                    if used >= MAX_PLAN_CORRECTIONS:
                        raise ConfigurationError(f'Plan correction budget exhausted ({used} attempts): {len(blocking)} finding(s) remain')
                    optional = [reviewer + ':' + f for f in result.metadata.get('findings', []) if reviewer + ':' + f not in blocking]
                    project['correction'] = dict(gen=gen, attempt=used, findings=blocking, optional=optional, review_task=row['task_id'])
                    project['mode'] = 'plan_correction'
                    self._state.event(conn, root['root_id'], 'project_plan_correction_started', dict(generation=gen, findings=blocking, classes=classes))
                    return True
                if not self._replan(conn, root, project, None, 'Plan review findings', blocking, [row['task_id']]):
                    raise ConfigurationError('Plan review findings remain after the replan limit')
                return True
            project.pop('replan', None)
            project['mode'] = 'tasks'
            self._state.event(conn, root['root_id'], 'project_plan_approved', dict(task_id=row['task_id'], reviewer=reviewer, generation=gen))
            return True
        if mode == 'plan_correction':
            return self._plan_correction(conn, root, definition, context, project)
        if mode == 'tasks':
            task = self._current(project)
            if task is None and self._incomplete(project):
                # Nothing can run: every remaining task is parked or waits on one. Report the exact graph; nothing is skipped or marked complete.
                graph = self._stall_graph(project)
                self._terminal(conn, root, project, 'human_review' if any(p['phase'] == 'human_review' for p in graph['parked']) else 'blocked', self._stall_report(graph), graph=graph)
                return True
            if task is None and refs.authoritative(project.get('reference_records', [])):
                left = self._bible_contradictions(project, context)
                if left:
                    findings = [f"F{i}|BLOCKER|-|{c['document']}|contradicts {c['requirement']}: {c['text']}" for i, c in enumerate(left[:10], 1)]
                    if not self._replan(conn, root, project, None, 'The style bible still contradicts an approved reference', findings, []):
                        raise ConfigurationError('Style bible still contradicts approved reference ' + left[0]['requirement'] + ' after the replan limit')
                    return True
            if task is None:
                # A read-only verification is insufficient: the developer assembles the final project first.
                project['integration'] = dict(id='integration', title='Final project integration', owner='developer',
                    dependencies=[t['id'] for t in project['tasks']], description=INTEGRATION_GOAL, needs=project['scope'])
                project['mode'] = 'integration'
                return True
        else:
            task = project['integration']
        if 'work' not in project:
            if not set(task['dependencies']) <= {t['id'] for t in project['completed']}:
                raise ConfigurationError('Task dependencies have not passed their complete Factory cycles')
            project['work'] = dict(step='writing', cycle=0, blocking=[], writer_inputs=[*self._inputs(project),
                *[t['evidence_task'] for t in project['completed'] if t['id'] in task['dependencies']]], repairs=[])
            workflow = project.get('workflow', {})
            if workflow.get('mode') == 'light' and task['id'] != 'integration':
                if workflow['single_delivery']:
                    project['work']['single_delivery'] = True
                else:
                    project['work']['review_at_integration'] = True
            project['active_task'] = task['id']
        return self._work(conn, root, definition, context, project, task)

    def _work(self, conn, root, definition, context, project, task):
        work = project['work']
        if work.get('tree_moved') and work['step'] in ('verifying', 'reviewing') and work.get('writer_key'):
            self._rewrite_on_moved_tree(conn, root, project, task, work)
        if task['id'] == 'integration':
            # Opt-in (QA_TESTER: yes) and a Unity project: the integration installs the QA hook and the QA tester joins the final panel.
            project['qa_tester'] = bool(project.get('qa_tester') or (context.get('qa_tester') and unity_project(context.get('project_dir'))))
        cycle = work['cycle']
        # Each repair agent receives only the findings routed to it, never the other agents' findings.
        mine = work.get('repair_findings', {}).get(work['repairs'][0]) if work['step'] == 'repairing' and work['repairs'] else None
        blocking = mine or work['blocking']
        context = {**context, 'scope': [f.split('|', 1)[0] for f in blocking] or [task['id']], 'blocking': blocking,
                   'baseline': work.get('manifest', 'none'), 'baseline_tgz': work.get('snapshot') or 'none',
                   'manifest': work.get('manifest', 'none')}
        prefix = self._prefix(project, task)
        if work['step'] in ('writing', 'repairing'):
            repair = work['step'] == 'repairing'
            profile = work['repairs'][0] if repair else task['owner']
            key = prefix + ('-repair-' + profile if repair else '-implement')
            instructions = ('Repair only the supplied findings, and any gate your repair breaks: that breakage is part of this repair. '   # snake integration artist, 2026-12-08: BLOCKED on a layout case its own CSS broke
                            'Preserve director intent and completed task outputs. '
                            'Do not change the approved plan to make a mismatch pass. ' if repair else '')
            instructions += 'Read every inherited plan and the TASK. Decide how to deliver it and how to show it works. Use the relevant production skill for assets. '
            instructions += 'Integrate required art and audio outputs; run applicable checks and rebuild the cumulative project manifest.'
            instructions += (' This is the final integration: build the manifest with `fw.py manifest PROJECT_DIR --final`, so every path on the include list must exist.'
                             if is_delivery(task, work) else
                             ' Build the manifest with `fw.py manifest PROJECT_DIR`: an include path that a later task will create (and no earlier manifest delivered) is deferred, not an error; '
                             'a path an earlier manifest delivered must still exist.')
            if work.get('single_delivery'):
                instructions += '\n' + INTEGRATION_GOAL + ' Deliver the whole request in this task. There is no later assembly step.'
            if needs_play_test(project, task) and profile in ('developer', 'fixer'):
                instructions += '\n' + PLAYABLE_WRITER
            instructions += ('\nIf a test, build or gate fails, including tests you just wrote, diagnose it and fix the test or the code, '
                             'then re-run, repeating until every gate you can run passes. A failure you can fix is never a reason for '
                             'VERDICT=BLOCKED; use BLOCKED only for a missing tool or capability you cannot provide. '
                             'The approved plan paths named in your card are your plan: read them there, and if you need the plan under '
                             'PROJECT_DIR/.factory copy it yourself. A plan attachment that looks missing is never a reason for BLOCKED.')
            plan_files = [p['path'] for p in project.get('plans', []) if p.get('path')]
            if plan_files:
                # Workers have mistyped the board folder (run-t_... with a hyphen) and then blocked on a file that was there.
                instructions += '\nApproved plan files, read exactly these absolute paths (copy them, never retype them): ' + '; '.join(plan_files)
            instructions += '\n' + SPEC_CONSTRAINTS + '\n' + PLAN_BLOCKED + '\n' + BLOCKED_NEEDS_EVIDENCE + self._style_note(conn, project)
            if profile in ('developer', 'fixer'):
                instructions += '\n' + SOURCE_IS_YOURS
            if profile == 'artist':
                instructions += '\n' + ART_FIT + '\n' + ART_SIZING + '\n' + ART_SHEETS + '\n' + ART_NO_INTERMEDIATE_REVIEW
            if task['id'] == 'integration' and project.get('qa_tester'):
                instructions += '\n' + INTEGRATION_QA
            if task['id'] == 'integration' and refs.authoritative(project.get('reference_records', [])):
                instructions += '\n' + INTEGRATION_SCENE.format(required=','.join(r['id'] for r in refs.required_requirements(project['reference_records'])))
            elif task['id'] == 'integration' and task['needs'].get('art'):
                mockup = self._web_mockup(project, context)
                if mockup:
                    instructions += '\n' + WEB_INTEGRATION_SCENE.format(mockup=mockup['path'], width=mockup['width'], height=mockup['height'])
            # A scene repair answers the scene score with a plan; a repair of other findings (snake, 2026-12-08: a verifier finding on a touch
            # button) has no scene to diagnose, and asking it for a plan only got the card rejected twice.
            scene_repair = bool(repair and project.get('scene') and any('[scene]' in str(f) for f in blocking))
            if scene_repair:
                instructions += '\n' + scene_loop.brief(project['scene']) + (
                    '\nRecord your plan in metadata.scene_repair_plan {"assets":[files you change],"instructions":"what you change","diagnosis_of_previous":"why the previous attempt scored below 80",'
                    '"new_reason":"only if you repeat an earlier repair or change an asset the scorer did not blame","reconsidered":true when the last score did not improve,"restore_best":true when you restored the best result first}.')
            owned = owned_paths(blocking) if repair and re.fullmatch(r'[0-9a-f]{12}', str(work.get('manifest') or '')[:12]) else []   # no authoritative baseline: no owned check
            assigned = owned
            if owned:
                owned = list(dict.fromkeys([*owned, *self._earlier_attempt_files(conn, root, key, cycle)]))   # a new card comes after every attempt so far
                expect = str(work.get('manifest') or '')[:12]
                tgz = baseline_snapshot(expect, context.get('baseline_tgz'))
                self._owned_baseline = key if tgz else None   # a verified baseline snapshot backs this card: its header keeps the controller's baseline
                instructions += '\n' + OWNED_CHECK.format(owned=','.join(owned), expect=expect, tgz=' --baseline-tgz "' + tgz + '"' if tgz else '',
                                                           rebuilt=(' --baseline-tgz compares the files to the baseline manifest stored in that snapshot (verified against BASELINE), because a '
                                                                    'worker may have rebuilt the manifest on disk since; the on-disk manifest is not changed by the check.' if tgz else ''))
            node = self._node(conn, root, definition, context, project, key, 'repair' if repair else 'implement', profile,
                              instructions, work['writer_inputs'], task=task, cycle=cycle)
            self._owned_baseline = None
            if not node:
                return False
            row, result = node
            # The audited attempt's own changes are not its starting point: it owns what the findings name and what the attempts before it changed.
            audited = list(dict.fromkeys([*assigned, *self._earlier_attempt_files(conn, root, key, cycle, exclude=row['task_id'])])) if assigned else []
            self._audit_start_check(conn, root, project, work, row, result, audited, repair)
            self._check_scene_repair(project, result, scene_repair, owned_paths(blocking))
            work.update(writer_key=key, writer_task=row['task_id'], manifest=result.metadata['manifest_sha12'])
            work.pop('playable', None)
            if repair:
                work['repairs'].pop(0)
                work['writer_inputs'].append(row['task_id'])
                if work['repairs']:
                    return True
            work['step'] = 'verifying'
            return True
        writer_row = self._controller._rows(conn, root, work['writer_key'], cycle)[0]
        writer = self._controller._result(conn, writer_row)
        if writer is None or not writer.valid or writer.metadata['manifest_sha12'] != work['manifest']:
            raise ConfigurationError('Captured writer evidence is no longer valid')
        inputs = list(dict.fromkeys([*self._inputs(project), *work['writer_inputs'], work['writer_task']]))
        # Verification is a prerequisite, not a parallel member of the review panel.
        node = self._node(conn, root, definition, context, project, prefix + '-verify', 'verify', 'verifier',
                          VERIFY + '\n' + VERIFIER_NO_STYLE_JUDGEMENT + '\n' + WRITER_GATES + '\n' + TOOL_INCIDENTS + '\n' + SPEC_CONSTRAINTS + '\n' + PLAN_FINDING + self._style_note(conn, project)
                          + self._web_viewports(context) + ('\n' + PLAYABLE_VERIFY if needs_play_test(project, task) else ''),
                          inputs, task=task, cycle=cycle)
        if not node:
            return False
        verifier_row, verifier = node
        blockers = tool_blockers(verifier.metadata)
        if verifier.metadata.get('environment_blocked') or blockers:
            gaps = verifier.metadata.get('environment_gaps') or {}
            raise ProjectBlocked('Verification requires unavailable environment or tools' + (': ' + '; '.join([*blockers, *(f'{k} ({v})' for k, v in gaps.items())]) if blockers or gaps else ''))
        preliminary = self._evaluate(writer, [verifier], work, definition, context, project)
        if preliminary.decision == 'repair' and not self._spec_check(conn, root, definition, context, project, task, work, cycle, prefix,
                                                                      [verifier], preliminary, [*inputs, verifier_row['task_id']]):
            return False
        if preliminary.decision != 'pass':
            return self._decision(conn, root, project, task, writer, [verifier], preliminary, [verifier_row], definition, reviewed=False)
        if verifier.metadata['verdict'] != 'PASS':
            raise ConfigurationError('Review requires an explicit successful verifier')
        work.update(step='reviewing', snapshot=verifier.metadata.get('snapshot'))
        changed = writer.metadata.get('changed_files')
        work['style_only'] = bool(changed) and isinstance(changed, list) and all(isinstance(p, str) and p.startswith('art/style/') for p in changed)
        work['style_changed'] = isinstance(changed, list) and any(isinstance(p, str) and p.startswith('art/style/') for p in changed)
        profiles = self._panel(task, work, project.get('qa_tester', False))
        readers, rows, waiting = [verifier], [verifier_row], False
        for profile in profiles:
            instructions = 'Review your discipline: judge whether the delivered work does what the TASK and the user\'s request need, against the inherited plans; report actionable findings.\n' + (NO_VISUAL_JUDGEMENT + '\n' if profile != 'art-reviewer' else '') + TOOL_INCIDENTS + '\n' + SPEC_CONSTRAINTS + '\n' + PLAN_FINDING
            human_approved = bool(refs.authoritative(project.get('reference_records', [])))
            # A web game with no approved reference image is scored against the mockup the human approved with the art plan.
            mockup = self._web_mockup(project, context) if profile == 'art-reviewer' and task['id'] == 'integration' and not human_approved else None
            scene_gate = profile == 'art-reviewer' and task['id'] == 'integration' and (human_approved or mockup is not None)
            if profile == 'art-reviewer':
                instructions += '\n' + COMPARISON + ('\n' + APPROVED_COMPARISON if human_approved else '')
                if mockup:
                    instructions += '\n' + WEB_SCENE_GATE.format(mockup=mockup['path'], brief=scene_loop.brief(project.get('scene')))
                elif scene_gate:
                    instructions += '\n' + SCENE_GATE.format(brief=scene_loop.brief(project.get('scene')), required=','.join(r['id'] for r in refs.required_requirements(project['reference_records'])))
            if profile == 'qa-tester':
                instructions += '\n' + QA_TESTER
            instructions += self._web_viewports(context)
            selected = next((r.instructions for r in definition.reviewers if r.profile == profile), '')
            instructions += '\n' + selected
            node = self._node(conn, root, definition, context, project, prefix + '-' + profile, 'review', profile, instructions,
                              [*inputs, verifier_row['task_id']], task=task, cycle=cycle)
            if node is None:
                waiting = True
                continue
            row, result = node
            review_blockers = tool_blockers(result.metadata)
            if review_blockers:
                raise ProjectBlocked('Review requires unavailable tools: ' + profile + ': ' + '; '.join(review_blockers))
            # Below 80% the reviewer stops at the score, so there is no detailed comparison to validate.
            # With a human-approved reference no score substitutes for the requirement-by-requirement judgement against the original image.
            if profile == 'art-reviewer':
                record = validate_comparison(profile, result, project['plans'], task['id'] == 'integration', human_approved)
                if human_approved:
                    refs.validate_reference_comparison(record, project['reference_records'])      # the final review answers for every approved requirement
            if scene_gate:
                required = [] if mockup else [r['id'] for r in refs.required_requirements(project['reference_records'])]
                scene_record, render_record, incomplete = validate_scene_similarity(result, [mockup] if mockup else project['reference_records'], required)
                self._record_scene(project, row, result, scene_record, work, context.get('project_dir', ''), incomplete, code=mockup is not None)
                owned = {v for t in project.get('tasks', []) for v in t.get('visual', [])}
                unowned = [m for m in incomplete if m not in owned]
                if unowned:
                    # A required element that no task owns cannot be repaired by repairing: it needs a task, so it goes back to planning (bounded; completed tasks stay frozen).
                    findings = [f'F{i}|BLOCKER|-|art/scene/scene-layout.json|required reference element {m} is not owned by any task; plan the task that delivers it' for i, m in enumerate(unowned, 1)]
                    if not self._replan(conn, root, project, None, 'Required reference elements have no task: ' + ', '.join(unowned), findings, []):
                        raise ConfigurationError('Required reference elements have no task (' + ', '.join(unowned) + ') and the replan limit is reached: a human decides')
                    return True
            readers.append(result)
            rows.append(row)
        if waiting:
            return False
        decision = self._evaluate(writer, readers, work, definition, context, project)
        if decision.decision == 'repair' and not self._spec_check(conn, root, definition, context, project, task, work, cycle, prefix,
                                                                   readers, decision, [*inputs, verifier_row['task_id']]):
            return False
        return self._decision(conn, root, project, task, writer, readers, decision, rows, definition, reviewed=True)

    def _evaluate(self, writer, readers, work, definition, context, project):
        """The gate decision with the product repair budget only: orchestration recoveries never count against it."""
        product_used, _ = budget_used(work)
        limit = definition.max_repairs + work.get('extra_repairs', 0)
        task_id = self._current(project)['id']
        if context.get('project_dir'):
            # A ruling binds the exact files it judged: any change reopens it before this gate, so the finding blocks again.
            project.setdefault('pending_ruling_events', []).extend(finding_rulings.refresh(project, context['project_dir']))
        args = dict(context={**context, 'unity_ci': False, 'waivers': project.get('waivers', []), 'visual_final_only': True,
                             'task_id': task_id, 'rulings': project.get('rulings', [])})
        decision = evaluate_cycle(writer, readers, work.get('last_gate'), limit, product_used, **args)
        if decision.decision == 'human_review' and decision.reason == REPAIR_LIMIT and repair_origin(decision.blocking) == 'orchestration':
            decision = evaluate_cycle(writer, readers, work.get('last_gate'), 10 ** 6, 0, **args)  # not a product defect: the product budget does not apply
        return decision

    def _spec_check(self, conn, root, definition, context, project, task, work, cycle, prefix, readers, decision, inputs):
        """Before a repair is authorized: a finding that can only be fixed by breaking an approved requirement is a specification
        conflict for a human, never an implementation defect that spends repair budget. Returns False while the assessment is pending."""
        constraints = constraints_of(project, task['id'])   # another task's preserve list never binds this task
        if not constraints:
            return True
        known = {c['id']: c for c in constraints}
        everywhere = {c['id'] for c in constraints_of(project)}

        def conflict(reported, who):
            names = '; '.join(f"{c['constraint']} ({known[c['constraint']]['kind']}: {known[c['constraint']]['reason']}): {c['reason']}" for c in reported)
            record = dict(task=task['id'], cycle=cycle, by=who, conflicts=reported, blocking=list(decision.blocking))
            project['history'].append(dict(key=prefix + '-spec-conflict', verdict='SPEC_CONFLICT', **record))
            self._state.event(conn, root['root_id'], 'project_spec_conflict', record)
            raise ProjectBlocked('Specification conflict (' + who + '): ' + names + '. A human must decide: waive the finding, amend the requirement or change the plan.')

        for finding in decision.blocking:
            frozen = preserved_conflict(finding, constraints)
            if frozen:
                conflict([dict(constraint=frozen['id'], reason='the finding targets a path the plan fixed as unchanged: ' + finding, finding=finding)], 'controller')
        for reader in readers:
            reported = validate_spec_conflicts(reader.metadata)
            unknown = [c['constraint'] for c in reported if c['constraint'] not in everywhere]
            if unknown:
                raise ConfigurationError('Reported conflict names an unknown constraint: ' + ', '.join(unknown))
            foreign = [c for c in reported if c['constraint'] not in known]
            if foreign:
                # A conflict with another task's preserve list is no conflict for this task (cards built before preserve was task-scoped listed them all).
                project.setdefault('orchestration_log', []).append(dict(kind='spec_conflict_not_binding', task=task['id'], constraints=sorted({c['constraint'] for c in foreign}),
                                                                       by=reader.metadata.get('source_profile', 'reviewer'), at=int(time.time())))
                reported = [c for c in reported if c['constraint'] in known]
            if reported:
                conflict(reported, reader.metadata.get('source_profile', 'reviewer'))
        relevant = {f: relevant_constraints(f, constraints) for f in decision.blocking}
        if not any(relevant.values()):
            return True
        assessor = CODE_REVIEWER
        shown = {c['id']: c for found in relevant.values() for c in found}
        text = (CONFLICT_CHECK + '\nFINDINGS ' + json.dumps(list(decision.blocking), sort_keys=True)
                + '\nCONSTRAINTS ' + json.dumps([{k: v for k, v in c.items() if k in ('id', 'kind', 'reason', 'preserve', 'paths', 'colors', 'rules') and v}
                                                  for c in shown.values()], sort_keys=True))
        node = self._node(conn, root, definition, context, project, prefix + '-conflict-check', 'review', assessor, text, inputs, task=task, cycle=cycle)
        if node is None:
            return False
        _, result = node
        reported = validate_spec_conflicts(result.metadata)
        unknown = [c['constraint'] for c in reported if c['constraint'] not in shown]
        if unknown:
            raise ConfigurationError('Conflict assessment names a constraint outside the question: ' + ', '.join(unknown))
        if reported:
            conflict(reported, 'conflict-check:' + assessor)
        return True

    def _decision(self, conn, root, project, task, writer, readers, decision, rows, definition, reviewed):
        work = project['work']
        record = dict(task=task['id'], cycle=work['cycle'], **asdict(decision))
        self._state.event(conn, root['root_id'], 'project_gate', record)
        project['history'].append(record)
        for audit in record_applied(project, decision.waived, task['id'], work['cycle']):
            self._state.event(conn, root['root_id'], 'project_waiver_applied', audit)
        for reopened in project.pop('pending_ruling_events', []):
            self._state.event(conn, root['root_id'], 'project_ruling_reopened', reopened)
        for audit in finding_rulings.record_applied(project, decision.waived, task['id'], work['cycle']):
            self._state.event(conn, root['root_id'], 'project_ruling_applied', audit)
        if decision.decision == 'pass':
            verifier = next(r for r in readers if r.kind == 'verify')
            project['completed'].append(dict(id=task['id'], evidence_task=next(r['task_id'] for r in rows if r['kind'] == 'verify'),
                                             writer_task=work['writer_task'], manifest=work['manifest'], style_changed=bool(work.get('style_changed')), at=int(time.time())))
            if needs_play_test(project, task):
                project['completed'][-1]['playable'] = work['playable']
                self._state.event(conn, root['root_id'], 'project_playable_verified', project['completed'][-1])
            if is_delivery(task, work):
                project['delivery'] = dict(outcome='LOCAL_DELIVERED', manifest_sha12=work['manifest'],
                    verification=dict(verdict=verifier.metadata['verdict'], release_audit=verifier.metadata.get('release_audit'), findings=verifier.metadata.get('findings', []),
                                      **({'checks': verifier.metadata['verification']} if verifier.metadata.get('verification') else {})),
                    snapshot=verifier.metadata.get('snapshot'),
                    snapshot_attached=verifier.metadata['snapshot_attached'], publish_commands=verifier.metadata['publish_commands'],
                    tasks=project['completed'], execution_version=2)
                if project.get('workflow'):
                    project['delivery']['workflow'] = project['workflow']
                if work.get('playable'):
                    project['delivery']['verification']['playable'] = work['playable']
                self._terminal(conn, root, project, 'delivered', 'All tasks and final integration passed')
            else:
                del project['work']
                project.pop('active_task', None)
            self._drop_escalations(project, task['id'])
            return True
        if decision.decision == 'human_review' and decision.reason == REPAIR_LIMIT:
            # The repair limit stops the task for a human; it never goes back to the architect. A human reads the findings and resumes with
            # extra_repairs, optionally with model_overrides (a stronger model for a profile), or changes the plan and starts a new task.
            reason = self._repair_limit_reason(task, work, decision)
            if project.get('scene'):
                reason = scene_loop.exhaustion_report(project['scene']) + ' ' + reason   # the remaining differences go to the human; the budget is never extended
            self._terminal(conn, root, project, 'human_review', reason)
            return True
        if decision.decision == 'repair':
            # Only readers that reported a failure ask for repair domains; a passing verifier's leftover domain must not summon an agent.
            declared = [d for reader in readers if reader.metadata.get('verdict') not in ('PASS', 'NO_BLOCKING_FINDINGS')
                        for d in declared_domains(reader.metadata.get('repair_domains'))]
            domains = [d for d in declared if d in ('code', 'art', 'audio')]
            if len(domains) < len(declared):
                # A domain no repair agent has is ignored, in the log: every finding still goes to who can act on it. Stopping the run here
                # blamed the last stage (snake integration, 2026-12-08: a code reviewer wrote "harness", and the art review ran again for it).
                project.setdefault('orchestration_log', []).append(dict(kind='repair_domains_ignored', task=task['id'], cycle=work['cycle'],
                                                                       domains=sorted({d for d in declared if d not in domains}), at=int(time.time())))
            integration = is_delivery(task, work)
            # A finding about an asset file goes to the agent that produces that kind of asset, when the project has one.
            producers = {t['owner'] for t in project['tasks']} & {'artist', 'sound-designer'}
            # A repair that would change a path the approved plan or the human froze is a decision, not a task to dispatch.
            frozen = constraints_of(project, task['id'])
            for finding in decision.blocking:
                constraint = preserved_conflict(finding, frozen)
                if constraint:
                    raise ProjectBlocked('Repair conflicts with an approved constraint (' + constraint['reason'] + '): ' + finding
                                         + '. A human must waive this finding for that path or amend the plan.')
            routes = route_findings(decision.blocking, task['owner'], domains, producers)
            profiles = list(routes)
            allowed = {'fixer', *(['artist'] if project['scope']['art'] else []), *(['sound-designer'] if project['scope']['audio'] else [])}
            if not set(profiles) <= allowed:
                raise ConfigurationError('Repair expands the captured project scope')
            panel = None
            if not integration and not work.get('review_at_integration'):
                # Re-review only what the repair touches. Reviews that never ran stay owed.
                full = self._panel(task, {})
                owed = [] if reviewed else work.get('panel') if work.get('reviewed') else None
                if owed is not None:
                    wanted = {*owed, *rereview_profiles(full, decision.blocking, profiles)}
                    panel = [p for p in full if p in wanted] or None
                work['reviewed'] = bool(reviewed or work.get('reviewed'))
            rereview = 'integration' if work.get('review_at_integration') else panel or 'all'
            record.update(repairs=list(profiles), rereview=rereview)
            self._state.event(conn, root['root_id'], 'project_repair_routed', dict(task=task['id'], cycle=work['cycle'],
                              repairs=list(profiles), rereview=rereview))
            work.update(panel=panel)
            work.pop('attribution', None)
            origin = repair_origin(decision.blocking)
            if 'charges' not in work:  # keep a recorded task's earlier repairs on the audit trail
                work['charges'] = [dict(cycle=i, kind='product', reason='recorded before charges existed') for i in range(work['cycle'])]
            if origin == 'orchestration' and budget_used(work)[1] >= MAX_ORCHESTRATION_RECOVERIES:
                self._terminal(conn, root, project, 'human_review', 'Orchestration recovery limit reached: ' + '; '.join(decision.blocking)[:300])
                return True
            charge = dict(cycle=work['cycle'], kind=origin, reason=(origin + ' repair for: ' + '; '.join(decision.blocking))[:400])
            work['charges'].append(charge)
            self._state.event(conn, root['root_id'], 'project_repair_charged', dict(task=task['id'], charge=charge, used=list(budget_used(work)),
                              product_limit=definition.max_repairs + work.get('extra_repairs', 0), orchestration_limit=MAX_ORCHESTRATION_RECOVERIES))
            work.update(step='repairing', cycle=work['cycle']+1, blocking=list(decision.blocking), repairs=profiles, repair_findings=routes,
                        writer_inputs=list(dict.fromkeys([*self._inputs(project), work['writer_task'], *[r['task_id'] for r in rows]])),
                        last_gate=asdict(decision))
            return True
        self._terminal(conn, root, project, decision.decision, decision.reason)
        return True

    # A stop with one of these reasons concerns the whole project (references, environment, integrity), not one task: it ends the run.
    PROJECT_LEVEL = ('Approved references', 'references changed', 'Visual capability missing', 'requires unavailable', 'Image inspection cannot be verified',
                     'transition limit', 'Project root is unavailable', 'requires an absolute directory')

    def _retire_active(self, conn, root, project, reason):
        for token in project['active_keys']:
            key, cycle = token.rsplit(':', 1)
            for stage in self._controller._rows(conn, root, key, int(cycle))[:1]:
                task = self._board.get_task(conn, stage['task_id'])
                if task and task.status in ('ready', 'running'):
                    with controller_scope(conn, root['root_id']):
                        self._board.block_task(conn, task.id, reason=reason, kind='needs_input', expected_run_id=task.current_run_id)
        project['active_keys'] = []

    def _park(self, conn, root, project, phase, reason):
        """A task-scoped stop parks that task and nothing else: its work record (cycle, charges, extra repairs, findings) is kept exactly, no budget is reset, no card is
        deleted, and the tasks that do not depend on it stay schedulable. The project stops only when nothing runnable is left."""
        if phase not in ('blocked', 'human_review') or project.get('mode') != 'tasks' or not project.get('work') or any(marker in reason for marker in self.PROJECT_LEVEL):
            return False
        task = self._current(project)
        if task is None:
            return False
        done = {t['id'] for t in project['completed']}
        parked = set(project.get('parked') or {})
        if not any(t['id'] not in done and t['id'] not in parked and t['id'] != task['id'] and set(t['dependencies']) <= done for t in project['tasks']):
            return False   # no independent task can run now: parking would change nothing, so the stop keeps its whole-project shape (the task's work stays in place)
        self._retire_active(conn, root, project, 'Task parked: ' + reason)
        self._store_parked(conn, root, project, task['id'], phase, reason)
        return True

    def _store_parked(self, conn, root, project, task_id, phase, reason):
        tree = project['completed'][-1].get('manifest') if project.get('completed') else None   # the tree this task left behind when it parked
        factory = (project.get('terminal') or {}).get('factory', supervisor.FACTORY_DEPLOY)   # the deploy the stop happened under
        project.setdefault('parked', {})[task_id] = dict(phase=phase, reason=reason, work=project.pop('work'), last_node=project.get('last_node'), at=int(time.time()), tree=tree,
                                                         factory=factory)
        project.pop('active_task', None)
        project.setdefault('orchestration_log', []).append(dict(kind='task_parked', task=task_id, phase=phase, reason=reason[:400], at=int(time.time())))
        self._state.event(conn, root['root_id'], 'task_parked', dict(task=task_id, phase=phase, reason=reason[:1000]))

    def _stall_graph(self, project, stopped=None):
        """Why nothing can run: the parked tasks with their reasons, and every other unfinished task with what it waits on and which parked task it traces back to.
        `stopped` = (task id, phase, reason) of a task stopped in place (its work record has not been moved to `parked`), reported as parked."""
        done = {t['id'] for t in project['completed']}
        parked = dict(project.get('parked') or {})
        if stopped:
            parked[stopped[0]] = dict(phase=stopped[1], reason=stopped[2], work=project.get('work') or {})
        deps = {t['id']: list(t['dependencies']) for t in project['tasks']}

        def causes(task_id, seen):
            found = set()
            for dep in deps.get(task_id, []):
                if dep in done or dep in seen:
                    continue
                seen.add(dep)
                found |= {dep} if dep in parked else causes(dep, seen)
            return found
        order = [t['id'] for t in project['tasks']]
        return dict(total=len(order), completed=[t for t in order if t in done],
                    parked=[dict(id=t, phase=parked[t]['phase'], reason=parked[t]['reason'][:600], step=parked[t]['work'].get('step'), cycle=parked[t]['work'].get('cycle'))
                            for t in order if t in parked],
                    waiting=[dict(id=t, waiting_on=[d for d in deps[t] if d not in done], parked_causes=sorted(causes(t, set())))
                             for t in order if t not in done and t not in parked])

    @staticmethod
    def _stall_report(graph):
        lines = [f"No runnable task remains: {len(graph['completed'])} of {graph['total']} tasks are complete."]
        lines += [f"Parked, needs a human decision: {p['id']} ({p['phase']}: {p['reason'][:300]})" for p in graph['parked']]
        for w in graph['waiting']:
            why = ('traces back to parked ' + ', '.join(w['parked_causes'])) if w['parked_causes'] else 'its dependencies can never be satisfied (missing or cyclic)'
            lines.append(f"Waiting: {w['id']} needs {', '.join(w['waiting_on'])} ({why})")
        lines.append('Nothing was skipped or marked complete. Resume with a retry or a decision (optionally --task <parked id>) to continue.')
        return ' | '.join(lines)

    def _terminal(self, conn, root, project, phase, reason, graph=None):
        if project.get('terminal'):
            return
        if project.get('mode') == 'resolving':
            # The AI resolution itself failed (blocked, unusable or refused decision): the stop it was resolving goes to a human as it was,
            # with what the resolver reported. It is never retried by the supervisor again.
            resolving = project.pop('resolving')
            (project.get('escalations') or {}).pop(resolving['key'], None)   # the resolver's stronger model ends with its resolution
            self._retire_active(conn, root, project, 'AI resolution stopped: ' + reason)
            project['resume_mode'] = resolving['resume_mode']
            project['terminal'] = dict(resolving['terminal'], supervised='exhausted',
                                       reason=resolving['terminal']['reason'] + ' | The automatic resolution failed: ' + reason[:600])
            project['mode'] = 'retro'
            supervisor.record(project, dict(action='resolution_failed', category=resolving['category'], task=resolving['task'], detail=reason[:300]))
            self._state.event(conn, root['root_id'], 'autonomous_resolution_failed', dict(key=resolving['key'], reason=reason[:1000], task=resolving['task']))
            self._state.event(conn, root['root_id'], 'project_outcome', project['terminal'])
            return
        if self._park(conn, root, project, phase, reason):
            return
        if graph is None and project.get('mode') == 'tasks' and project.get('work') and len(self._incomplete(project)) > 1:
            # The task in progress stops the run (nothing independent can go on): say which unfinished tasks wait on it, or are parked, so the report is the whole blocking graph.
            task = self._current(project)
            graph = self._stall_graph(project, (task['id'], phase, reason)) if task else None
            if graph:
                reason += ' | Unfinished because of it: ' + '; '.join(f"{w['id']} (needs {', '.join(w['waiting_on'])})" for w in graph['waiting']) \
                          + ('; parked earlier: ' + ', '.join(p['id'] for p in graph['parked'] if p['id'] != task['id']) if len(graph['parked']) > 1 else '')
        project['resume_mode'] = project['mode']
        self._retire_active(conn, root, project, 'Project stopped: ' + reason)
        project['terminal'] = dict(phase=phase, reason=reason, at=int(time.time()), factory=supervisor.FACTORY_DEPLOY, **({'graph': graph} if graph else {}))
        project['mode'] = 'retro'
        self._state.event(conn, root['root_id'], 'project_outcome', project['terminal'])

    def _retro(self, conn, root, definition, context, project):
        inputs = list(dict.fromkeys([h['task_id'] for h in project['history'] if 'task_id' in h]))
        if project['terminal']['phase'] != 'delivered':
            # A stop is not the end of the project. The supervisor first tries a bounded recovery (project_supervisor.py); what it cannot recover
            # waits for a human and resumes where it stopped. The retro runs once, after delivery.
            if self._supervise(conn, root, definition, context, project):
                return True
            self._controller._stop(conn, root, project['terminal']['phase'] if project['terminal']['phase'] in ('blocked', 'human_review') else 'human_review', self._stop_text(project))
            project.update(mode='finished', active_keys=[])
            return False
        try:
            key = 'project-retro' + ('-' + str(project['recoveries']) if project.get('recoveries') else '')
            node = self._node(conn, root, definition, context, project, key, 'prepare', 'factory-retro', RETRO, inputs)
            if not node:
                return False
            row, result = node
            if not any(Path(p).name.startswith('RETRO') and Path(p).suffix == '.md' for p in result.metadata['artifacts']):
                raise ConfigurationError('Retrospective did not retain RETRO.md')
            project['retro'] = dict(task_id=row['task_id'], artifacts=result.metadata['artifacts'])
            # The retro's proposals feed the Factory's improvement backlog (improvements.collect). Optional data: a missing or unreadable file never holds delivery.
            items, problem = improvements.read_retro(result.metadata['artifacts'])
            if items:
                project['retro']['improvements'] = items
            if problem:
                project['retro']['improvements_problem'] = problem
        except ConfigurationError as exc:
            project['retro'] = dict(unavailable=str(exc))
            self._state.event(conn, root['root_id'], 'retro_unavailable', project['retro'])
        terminal = project['terminal']
        phase = terminal['phase']
        if 'unavailable' in project['retro'] and phase == 'delivered':
            if supervisor.settings(getattr(self._controller, 'autonomy', None)):
                # The retro improves the Factory, not the game: a failed retro is recorded as a Factory issue and never holds a finished game back.
                project.setdefault('factory_issues', []).append(dict(kind='retro_unavailable', reason=project['retro']['unavailable'][:500], at=int(time.time())))
            else:
                phase = 'human_review'
                terminal = dict(phase=phase, reason=project['retro']['unavailable'])
        if phase == 'delivered':
            delivery = {**project['delivery'], 'project_dir': context['project_dir'], 'retro': project['retro']}
            with controller_scope(conn, root['root_id']):
                conn.execute("UPDATE tasks SET status='done',completed_at=?,result=?,block_kind=NULL WHERE id=?", (int(time.time()), json.dumps(delivery), root['root_id']))
            self._board._append_event(conn, root['root_id'], 'completed', delivery)
            conn.execute("UPDATE factory_workflow_roots SET phase='delivered',reason=? WHERE root_id=?", (terminal['reason'],root['root_id']))
        else:
            self._controller._stop(conn, root, phase if phase in ('blocked', 'human_review') else 'human_review', terminal['reason'])
        project.update(mode='finished', active_keys=[])
        return False

    def _rewrite_on_moved_tree(self, conn, root, project, task, work):
        """A task restored onto files that changed while it was parked, after its writer had finished: that writer's output was verified (and
        maybe reviewed) on a tree that no longer exists, and evidence is only ever judged on the tree it describes. The cycle runs again from
        its last writer stage on the current tree, as a new attempt of the same stage (no repair is charged), and the verification and
        reviews of the cycle that already ran are superseded by new attempts."""
        prefix, cycle, writer = self._prefix(project, task), work['cycle'], work['writer_key']
        if '-repair-' in writer:
            work.update(step='repairing', repairs=[writer.rsplit('-repair-', 1)[1]])
        else:
            work['step'] = 'writing'
        stale = [f'{key}:{cycle}' for key in [prefix + '-verify', *(prefix + '-' + p for p in self.PROFILES)] if self._controller._rows(conn, root, key, cycle)]
        project['retry_keys'] = list(dict.fromkeys([*project.get('retry_keys', []), f'{writer}:{cycle}', *stale]))
        project.setdefault('orchestration_log', []).append(dict(kind='task_rewrite_on_moved_tree', task=task['id'], stage=f'{writer}:{cycle}', superseded=stale, at=int(time.time())))
        self._state.event(conn, root['root_id'], 'task_rewrite_on_moved_tree', dict(task=task['id'], stage=f'{writer}:{cycle}', superseded=stale))

    def _repair_done(self, conn, root, prefix, work):
        rows = self._controller._rows(conn, root, prefix + '-repair-' + work['repairs'][0], work['cycle'])
        return bool(rows) and rows[0]['accepted_run_id'] is not None

    def _style_note(self, conn, project):
        """The card text for stages that run after a completed task amended art/style/: the plan's pinned style hash is stale then."""
        for done in project.get('completed', []):
            changed = done.get('style_changed')
            if changed is None:  # completed before it was recorded: read the writer's own result
                row = conn.execute('SELECT * FROM factory_workflow_stages WHERE task_id=?', (done.get('writer_task'),)).fetchone()
                result = self._controller._result(conn, dict(row)) if row else None
                files = result.metadata.get('changed_files') if result is not None and result.valid else None
                changed = isinstance(files, list) and any(isinstance(p, str) and p.startswith('art/style/') for p in files)
            if changed:
                return '\n' + STYLE_CHANGED.format(id=done['id'])
        return ''

    def _check_scene_repair(self, project, result, repair, named=()):
        """With a scored scene history, a repair of scene findings must carry its diagnosis and plan, and must not be a blind or repeated one. Rejected otherwise
        (the stage fails, budget unchanged). `repair`: this repair answers [scene] findings; `named`: the files its findings name."""
        scene = project.get('scene')
        if not repair or not scene or not scene.get('attempts') or scene['attempts'][-1]['status'] != 'fail':
            return
        plan = result.metadata.get('scene_repair_plan')
        if not isinstance(plan, dict):
            raise ConfigurationError('A repair after a failed full-scene score must record metadata.scene_repair_plan with its diagnosis')
        problems = scene_loop.check_repair_plan(scene, plan, named)
        if problems:
            raise ConfigurationError('Scene repair rejected: ' + '; '.join(problems))
        project['scene_pending_repair'] = dict(signature=scene_loop.signature(plan['assets'], plan.get('instructions')), assets=list(plan['assets']), instructions=str(plan.get('instructions', ''))[:500])

    @staticmethod
    def _web_viewports(context):
        """How a reader of a web game screenshots it at a given size. Headless Chrome never makes a window narrower than 500px, so a 390px
        screenshot was a crop of a 500px page (snake, 2026-12-08: a false "touch button clipped at 390x844" HIGH finding and a repair cycle)."""
        return '\n' + WEB_VIEWPORTS if web_project(context.get('project_dir')) else ''

    @staticmethod
    def _web_mockup(project, context):
        """The approved art plan's mockup as the visual reference of a web game's full-scene gate (None for a Unity game or with approved reference images)."""
        return refs.approved_mockup(project) if web_project(context.get('project_dir')) else None

    def _record_scene(self, project, row, result, record, work, project_dir, incomplete=(), code=False):
        """Keep the scored attempt in the ledger (idempotent per task): scores, diagnosis, best verified result and the repair that led here.
        `code`: a web game draws its look in code, so every delivered file belongs to the result, not only the art."""
        hashes = {}
        try:
            for line in (Path(project_dir) / '.factory/SHA256SUMS').read_text().splitlines():
                digest, _, rel = line.partition('  ')
                if code or rel.startswith(('Assets/', 'art/')):
                    hashes[rel] = digest
        except (OSError, ValueError):
            hashes = {}
        differences, diagnosis = list(record['differences']), record['diagnosis']
        if incomplete:    # a scene that still misses required elements fails whatever it scored: record it as a failed attempt with that as the top difference
            differences = [dict(aspect='missing_detail', description='required elements are not in the scene: ' + ', '.join(incomplete), impact=5, responsible='scene settings',
                                repair='build the missing required elements into the scene: ' + ', '.join(incomplete))] + differences
            diagnosis = (diagnosis + ' ' if diagnosis else '') + 'The scene is incomplete: it is missing ' + ', '.join(incomplete) + ', so it cannot be accepted.'
        staged = record.get('staged') or []
        if staged:    # the capture looked unlike normal play: its score is not of the game, so it fails and is never the best result to restore
            differences = [staged_difference(staged)] + differences
            diagnosis = (diagnosis + ' ' if diagnosis else '') + 'The capture looks unlike normal play, so this score does not count.'
        project['scene'] = scene_loop.record_attempt(project.get('scene'), task_id=row['task_id'], score=record['score'], status='fail' if incomplete or staged else record['status'],
                                                     screenshot_sha256=record['screenshot'].get('sha256'), differences=differences, diagnosis=diagnosis,
                                                     assets_sha256=hashes, repair=project.pop('scene_pending_repair', None), snapshot=work.get('snapshot'), staged=bool(staged))

    def _earlier_attempt_files(self, conn, root, key, cycle, exclude=None):
        """The files the attempts of this same stage reported changing, except the attempt `exclude`. A retry starts on the tree they left, so
        their changes are this repair's own work and its start check must accept them; the findings name only some of the files a repair may
        have to touch (snake hud-layout, 2026-12-08: a rejected first attempt changed game.js and package.json, and no retry could pass its
        start check). A new card comes after every attempt so far, and an audit excludes the audited attempt, so both see the same list, also
        when a rejected handoff creates the retry card in the same call (snake game-shell, 2026-12-08)."""
        found = []
        for stage in self._controller._rows(conn, root, key, cycle):
            if stage['task_id'] == exclude:
                continue
            run = conn.execute('SELECT metadata FROM task_runs WHERE task_id=? AND metadata IS NOT NULL ORDER BY id DESC LIMIT 1', (stage['task_id'],)).fetchone()
            try:
                changed = json.loads(run[0]).get('changed_files') if run else None
            except (TypeError, ValueError, AttributeError):
                changed = None
            for path in changed if isinstance(changed, list) else []:
                path = str(path).strip()
                if ownable(path) and path not in found:
                    found.append(path)
        return found

    def _audit_start_check(self, conn, root, project, work, row, result, owned, repair):
        """Verify and record a repair writer's scope-aware start check. Fail closed: a start_check that is not from a repair card, names a file the task does not own, or used another baseline blocks."""
        check = result.metadata.get('start_check')
        if check is None:
            return
        baseline = str(work.get('manifest', ''))[:12]
        if isinstance(check, dict) and not owned and not check.get('accepted_owned') and not check.get('rejected_outside_scope'):
            # The worker ran a stricter owned check than its card asked for and it accepted nothing: harmless, noted, not a reason to stop a finished repair.
            project.setdefault('orchestration_log', []).append(dict(kind='start_check_ignored', task=row['task_id'], reason='the card gave no OWNED_PATHS and nothing was accepted', at=int(time.time())))
            return
        if not repair or not owned or not isinstance(check, dict):
            raise ConfigurationError('start_check is only valid on a repair task that was given OWNED_PATHS')
        check, reconciled = reconcile_start_check(check, owned)
        accepted, differed = check.get('accepted_owned'), check.get('differed')
        if (check.get('ok') is False or not isinstance(accepted, list) or not isinstance(differed, list) or not set(accepted) <= set(owned)
                or not set(accepted) <= set(differed) or not set(differed) <= set(owned)
                or check.get('baseline_sha12') != baseline or check.get('rejected_outside_scope') or check.get('added_outside_scope')):
            raise ConfigurationError('start_check rejected: accepted files must be owned by this repair and the baseline must be ' + baseline)
        entry = dict(kind='start_check_owned', task=row['task_id'], baseline=baseline, owned=sorted(owned), differed=sorted(differed), accepted=sorted(accepted),
                     at=int(time.time()))
        if reconciled:
            entry['reconciled'] = reconciled   # fields the worker left out or renamed, derived from fw's own record: nothing outside scope is accepted
        project.setdefault('orchestration_log', []).append(entry)
        self._state.event(conn, root['root_id'], 'project_start_check_owned', entry)

    def _refund_tool_defect(self, conn, root, project, kind, key, row, result):
        """A repair that ends BLOCKED with `metadata.tool_defect` did not fail as a repair: give its product charge back (bounded) and record why."""
        defect = result.metadata.get('tool_defect')
        work = project.get('work')
        if kind != 'repair' or not work or not isinstance(defect, str) or not defect.strip():
            return
        refunds = work.setdefault('tool_defect_refunds', [])
        charges = work.get('charges') or []
        if len(refunds) >= MAX_TOOL_DEFECT_REFUNDS or not charges or charges[-1].get('kind') != 'product':
            return
        refunds.append(dict(key=key, task_id=row['task_id'], defect=defect.strip()[:300], charge=charges.pop(), at=int(time.time())))
        project.setdefault('orchestration_log', []).append(dict(kind='tool_defect_refund', key=key, defect=defect.strip()[:300], used=list(budget_used(work)), at=int(time.time())))
        self._state.event(conn, root['root_id'], 'project_repair_refunded', dict(key=key, task_id=row['task_id'], defect=defect.strip()[:300], used=list(budget_used(work))))

    @staticmethod
    def _repair_limit_reason(task, work, decision):
        findings = '; '.join(f[:160] for f in decision.blocking[:5]) or 'no findings recorded'
        return ('Repair limit reached for task ' + task['id'] + ' after ' + str(budget_used(work)[0]) + ' product repair(s). Unresolved: ' + findings
                + '. A human decides: resume with {"extra_repairs": 1-2} and, to try a stronger model, {"model_overrides": {"<profile>": {"provider": "...", '
                '"model": "...", "effort": "high"}}}; or amend the plan in a new task. It does not go back to the architect.')

    def _retry_stage(self, conn, root, project, note, actor='human'):
        """Re-run only the stage the project stopped on: a new evidence_retry row supersedes the stopped one, which stays as history.

        Bounded per stage and cycle, and refused while the stage is still running (no duplicate execution). The supervisor's retries have their
        own bound and ledger, so an automatic retry never spends the retries a human has for the same stage."""
        keys = project.get('retry_keys', [])
        if not keys:
            raise ConfigurationError('retry_stage found no stopped stage to retry')
        human = actor == 'human'
        limit = MAX_STAGE_RETRIES if human else supervisor.SUPERVISOR_STAGE_RETRIES
        superseded, budgets = [], project.setdefault('stage_retries' if human else 'supervisor_stage_retries', {})
        for token in keys:
            key, cycle = token.rsplit(':', 1)
            rows = self._controller._rows(conn, root, key, int(cycle))
            if not rows:
                continue  # never created: the normal path creates it, nothing to supersede
            task = self._board.get_task(conn, rows[0]['task_id'])
            if task and task.status in ('triage', 'todo', 'ready', 'running'):
                raise ConfigurationError('Stage ' + key + ' is still ' + task.status + ' (' + rows[0]['task_id'] + '); a retry would run it twice')
            if budgets.get(token, 0) >= limit:
                raise ConfigurationError('Stage ' + key + ' has used its ' + str(limit) + (' human' if human else ' automatic') + ' stage retries; this needs a plan or tooling change, not another retry')
            budgets[token] = budgets.get(token, 0) + 1
            superseded.append(dict(key=token, task_id=rows[0]['task_id'], evidence_retry=rows[0]['evidence_retry'], attempt=budgets[token]))
        if not superseded:
            return
        kind = 'human_stage_retry' if human else 'autonomous_stage_retry'
        project.setdefault('orchestration_log', []).append(dict(kind=kind, stages=superseded, reason=note.strip()[:500], at=int(time.time())))
        self._state.event(conn, root['root_id'], kind, dict(stages=superseded, note=note[:500], execution_version=2))

    def _choose_task(self, conn, root, project, decided):
        """Which task a resume is about when tasks are parked. `park` parks the stopped task in progress (no budget or evidence changes) so independent tasks continue; `task`, or a resume from a
        'nothing runnable' stop, restores one parked task (the named one, else the first in plan order) with its work record exactly as it was. A plain resume of any other stop leaves parked tasks parked."""
        parked = project.get('parked') or {}
        if decided['park']:
            terminal = project.get('terminal') or {}
            if decided['retry_stage'] or decided['extra_repairs'] or decided['extra_handoff_retries'] or decided['on_exhaustion'] or decided['task']:
                raise ConfigurationError('park keeps the stopped task parked; it cannot be combined with a retry, a grant or a task choice for it')
            if not terminal or not project.get('work') or project.get('resume_mode') != 'tasks':
                raise ConfigurationError('park applies to a stopped task in progress; there is none')
            task = self._current(project)
            self._store_parked(conn, root, project, task['id'], terminal['phase'], terminal['reason'])
            return
        wanted = decided['task']
        if wanted and (wanted not in parked or project.get('work')):
            raise ConfigurationError('Task ' + wanted + ' is not parked' + (' (parked: ' + ', '.join(sorted(parked)) + ')' if parked else '') + ('; a task is in progress' if project.get('work') else ''))
        if not parked or project.get('work') or not (wanted or (project.get('terminal') or {}).get('graph')):
            return
        pick = wanted or next(t['id'] for t in project['tasks'] if t['id'] in parked)
        entry = parked.pop(pick)
        work = entry['work']
        latest = project['completed'][-1].get('manifest') if project.get('completed') else None
        if latest and entry.get('tree') != latest:
            # Other tasks were accepted while this one was parked, so the tree is theirs now, not this task's own blocked attempt. Its card starts
            # from the manifest the tree has now. Records parked before `tree` was stored have no tree, so they are treated as moved.
            project.setdefault('orchestration_log', []).append(dict(kind='task_rebased', task=pick, was=work.get('manifest'), now=latest, tree=entry.get('tree'), at=int(time.time())))
            work['manifest'] = latest
            work.pop('snapshot', None)
            work['tree_moved'] = True
        project.update(work=work, active_task=pick, last_node=entry.get('last_node'), resume_mode='tasks')
        if not parked:
            project.pop('parked')
        project.setdefault('orchestration_log', []).append(dict(kind='task_unparked', task=pick, at=int(time.time())))
        self._state.event(conn, root['root_id'], 'task_unparked', dict(task=pick))

    # ---- autonomous recovery (project_supervisor.py): what the Factory does itself before a stop waits for a human ----------------

    RESOLUTION_DECISIONS = ('retry', 'amend_task', 'dismiss_findings', 'extra_repairs', 'replan', 'factory_defect', 'escalate_to_human')
    NEVER_DISMISSED = ('security-reviewer', 'art-reviewer')   # security and art direction are never waived by the Factory itself
    STAGE_SUFFIXES = ('implement', 'verify', 'conflict-check')
    PROFILES = ('developer', 'artist', 'sound-designer', 'fixer', 'verifier', 'code-reviewer', 'security-reviewer', 'ui-ux-reviewer', 'art-reviewer', 'qa-tester')

    def _autonomy(self):
        return supervisor.settings(getattr(self._controller, 'autonomy', None))

    @staticmethod
    def _stop_stamp(terminal):
        return hashlib.sha256(((terminal or {}).get('phase', '') + '|' + (terminal or {}).get('reason', '')).encode()).hexdigest()[:12]

    def _stopped_task(self, project):
        """The task a stop is about when it stopped in place (its work record is still current), else None."""
        if not project.get('work'):
            return None
        if 'integration' in (project.get('resume_mode'), project.get('mode')):
            return project.get('integration')
        wanted = project.get('active_task')
        return next((t for t in project['tasks'] if t['id'] == wanted), None) if wanted else None

    @staticmethod
    def _task_by_id(project, task_id):
        if task_id == 'integration':
            return project.get('integration')
        return next((t for t in project.get('tasks', []) if t['id'] == task_id), None)

    def _owns_key(self, project, task, key):
        """Whether a stage key belongs to this task (task ids share prefixes: 'game' and 'game-loop')."""
        prefix = self._prefix(project, task) + '-'
        if not key.startswith(prefix):
            return False
        rest = key[len(prefix):]
        return rest in self.STAGE_SUFFIXES or rest in self.PROFILES or (rest.startswith('repair-') and rest[7:] in self.PROFILES)

    def _supervise(self, conn, root, definition, context, project):
        """Called where a non-delivered stop would wait for a human. True when a bounded recovery put the project back to work."""
        if not self._autonomy():
            return False
        terminal = project.get('terminal') or {}
        if terminal.get('phase') not in ('blocked', 'human_review'):
            return False
        book = supervisor.ledger(project)
        book.pop('waiting', None)
        stamp = self._stop_stamp(terminal)
        if self._updated_since_hand_over(book, stamp):
            # The Factory was redeployed after this stop went to a human, and the stop was a Factory defect or a failure outside the work: the fix
            # is new information, so the per-stop attempts start again (the run's hard cap does not). A stop that needs a person is never retried here.
            handed = book['brief']
            supervisor.new_epoch(project)
            project['terminal'] = terminal = {k: v for k, v in terminal.items() if k != 'supervised'}
            supervisor.record(project, dict(action='factory_update', category=handed['category'], task=handed.get('task'),
                                            detail='Factory deploy ' + str(supervisor.FACTORY_DEPLOY) + ' was installed after this stop; the Factory tries it again.'))
        if terminal.get('supervised') == 'exhausted':
            task = self._stopped_task(project)
            task_id = task['id'] if task else next((a['task'] for a in reversed(book['actions']) if a.get('task')), None)   # a stall: the parked task last worked on
            if (book.get('brief') or {}).get('stop') != stamp:
                self._hand_over(project, terminal.get('category') or supervisor.classify(terminal['reason'].split(' | ')[0]), terminal['reason'], task_id,
                                'the automatic attempts and the AI resolution did not resolve it')
            book['seen'] = stamp
            return False
        reason = terminal.get('reason', '')
        if supervisor.classify(reason) == 'stall':
            parked = project.get('parked') or {}
            outcomes = []
            for task_id in [t['id'] for t in project['tasks'] if t['id'] in parked]:
                entry = parked[task_id]
                outcome = self._act(conn, root, project, entry.get('category') or supervisor.classify(entry['reason']), entry['reason'], task_id, entry.get('last_node'), entry)
                if outcome is True:
                    return True
                outcomes.append((task_id, entry, outcome))
            human = next((o for o in outcomes if o[2][0] == 'human'), None)
            if human:
                others = '; '.join(f'{t} ({o[1]})' for t, _, o in outcomes if t != human[0])
                self._hand_over(project, human[1].get('category') or supervisor.classify(human[1]['reason']), human[1]['reason'], human[0], human[2][1] + (' | Also parked: ' + others if others else ''))
            elif outcomes:
                self._wait(project, outcomes[0][2][1])
            else:
                self._hand_over(project, 'stall', reason, None, 'the remaining tasks wait on a dependency that can never be satisfied')
            return False
        task = self._stopped_task(project)
        category = terminal.get('category') or supervisor.classify(reason)   # an AI resolution may have found the stop to be a Factory defect
        outcome = self._act(conn, root, project, category, reason, task['id'] if task else None, project.get('last_node'), None)
        if outcome is True:
            return True
        if outcome[0] == 'wait':
            self._wait(project, outcome[1])
        else:
            self._hand_over(project, category, reason, task['id'] if task else None, outcome[1])
        return False

    def _hand_over(self, project, category, reason, task_id, why):
        book = supervisor.ledger(project)
        stamp = self._stop_stamp(project.get('terminal'))
        book['brief'] = supervisor.brief(category, reason, project, task_id, dict(why=why, stop=stamp, factory=supervisor.FACTORY_DEPLOY))
        book['seen'] = stamp
        supervisor.record(project, dict(action='human', category=category, task=task_id, detail=why[:300], problem=str(reason or '')[:300]))   # problem: the improvement backlog's key

    def _wait(self, project, why):
        book = supervisor.ledger(project)
        stamp = self._stop_stamp(project.get('terminal'))
        now = int(time.time())
        book['waiting'] = dict(reason=why, since=now, retry_after=now + 600, stop=stamp)
        book['seen'] = stamp
        last = book['actions'][-1] if book['actions'] else {}
        if last.get('action') != 'wait' or last.get('detail') != why[:300]:
            supervisor.record(project, dict(action='wait', category='rate_limit', detail=why[:300]))

    def _stop_text(self, project):
        """The root's stop reason: what kind of stop this is for the owner, then the controller's own reason."""
        terminal = project['terminal']
        book = project.get('supervisor') or {}
        if not self._autonomy():
            return terminal['reason']
        if book.get('waiting'):
            return 'Waiting, no action needed (the Factory resumes by itself): ' + book['waiting']['reason'] + ' | ' + terminal['reason']
        if book.get('brief'):
            return supervisor.human_reason(book['brief']['category'], terminal['reason'])
        return terminal['reason']

    def _act(self, conn, root, project, category, reason, task_id, token, parked):
        """Choose and apply one bounded recovery for this stop: True when the project is back at work, else ('human'|'wait', why)."""
        if category in ('human', 'stall'):
            return ('human', supervisor.PLAIN.get(category, category))
        if category == 'controller' and (not supervisor.FACTORY_DEPLOY or (parked or project.get('terminal') or {}).get('factory') == supervisor.FACTORY_DEPLOY):
            return ('human', supervisor.PLAIN['controller'])   # a Factory defect needs a fixed Factory first; after the next deploy it is tried once more
        actions_left, resolutions_left = supervisor.budget_left(project)
        if actions_left <= 0:
            return ('human', 'the automatic recovery budget of this run is spent')
        sig = supervisor.signature(category, task_id, token, reason)
        step = category
        if supervisor.attempts(project, sig) >= supervisor.ATTEMPTS.get(category, 0):
            step = supervisor.FALLBACK.get(category)
            if not step:
                return ('human', str(supervisor.ATTEMPTS.get(category, 0)) + ' automatic attempt(s) did not fix it')
            sig += '>' + step
            if supervisor.attempts(project, sig) >= supervisor.ATTEMPTS.get(step, 0):
                return ('human', 'the automatic attempts and the AI resolution did not fix it')
        used = supervisor.attempts(project, sig)
        plan = self._playbook(project, step, reason, task_id, token, used, parked)
        if not isinstance(plan, dict):
            return plan
        if plan['action'] == 'resolve':
            if resolutions_left <= 0:
                return ('human', 'the AI resolution budget of this run is spent')
            supervisor.spend(project, sig)
            self._begin_resolution(conn, root, project, category, reason, task_id, token, sig, parked)
            return True
        decisions = dict(plan.get('decisions') or {})
        if parked is not None:
            decisions['task'] = task_id
        note = 'Factory supervisor (' + supervisor.PLAIN.get(category, category) + '): ' + plan['note']
        supervisor.spend(project, sig)
        applied = self._apply_decisions(conn, root, project, note, decisions, plan.get('reevaluate', False), plan.get('escalate') or {}, task_id, force=plan.get('force', False))
        if applied is not True:
            supervisor.record(project, dict(action='failed', category=category, task=task_id, signature=sig, detail=('could not ' + plan['action'] + ': ' + applied)[:300]))
            return ('human', 'the automatic ' + plan['action'] + ' could not be applied (' + applied[:200] + ')')
        entry = supervisor.record(project, dict(action=plan['action'], category=category, step=step, task=task_id, signature=sig, stage=token,
                                                detail=plan['note'][:300], escalations=dict(plan.get('escalate') or {})))
        self._state.event(conn, root['root_id'], 'autonomous_recovery', entry)
        return True

    def _playbook(self, project, step, reason, task_id, token, used, parked):
        """The deterministic recovery for a category: a plan dict, or ('human'|'wait', why)."""
        stage = supervisor.stage_of(token)
        key = stage[0] if stage else None
        level = ((project.get('escalations') or {}).get(key) or {}).get('level', 0) if key else 0
        task = self._task_by_id(project, task_id) if task_id else None
        if step == 'rate_limit':
            if key and level > 0:
                return dict(action='deescalate', decisions={'retry_stage': True}, escalate={key: level - 1}, force=True,
                            note='The stronger model this stage was moved to hit its provider limit; the stage runs again one rung lower.')
            since = (parked or project.get('terminal') or {}).get('at')
            if key and since is not None and time.time() - since >= 600:
                return dict(action='retry', decisions={'retry_stage': True}, note='The provider limit that stopped this stage was hit over ten minutes ago; the stage runs again.')
            return ('wait', 'a model provider hit its usage limit on ' + (key or 'a stage') + '; the Factory retries by itself when it clears')
        if step == 'configuration':
            if key and level > 0:
                return dict(action='deescalate', decisions={'retry_stage': True}, escalate={key: 0}, force=True,
                            note="The provider refused the stronger model this stage was moved to; the stage runs again on the profile's own model.")
            return ('human', 'a model provider refused the credentials or the model configured for this profile')
        if step == 'controller':
            return dict(action='retry', decisions={'retry_stage': True},
                        note='This stop was a Factory defect (' + reason[:200] + '). A newer Factory has been deployed since, so the stopped work runs again on it.')
        if not key and step in ('infrastructure', 'environment', 'worker_quality'):
            return ('human', 'no stopped stage is recorded that could run again')
        if step == 'infrastructure':
            return dict(action='retry', decisions={'retry_stage': True},
                        note='The previous attempt failed outside the work itself (' + reason[:240] + '). The stage runs again unchanged.')
        if step == 'environment':
            found = supervisor.probe_tools(reason)
            if not found:
                return ('human', 'a tool or engine this check needs is not available on this machine')
            return dict(action='escalate', decisions={'retry_stage': True}, escalate={key: level + 1},
                        note='This machine has the tools the stage reported missing: ' + '; '.join(f'{k} at {v}' for k, v in sorted(found.items()))
                             + '. Use them. A missing tool is never a pass, and these are not missing.')
        if step == 'worker_quality':
            decisions = {'retry_stage': True}
            if self._exhausted_handoffs(project, token):
                decisions['extra_handoff_retries'] = 1
            return dict(action='escalate', decisions=decisions, escalate={key: level + 1},
                        note='This stage returned an unusable result more than once (' + reason[:240] + '). It runs again on a stronger model: '
                             'read the rejection on your card and fix exactly that.')
        if step == 'plan_validation':
            current = ((project.get('escalations') or {}).get('project-architect') or {}).get('level', 0)
            return dict(action='escalate', decisions={'extra_handoff_retries': 1}, escalate={'project-architect': current + 1},
                        note='The plan failed the structural check after its corrections. A stronger model corrects it: fix exactly the listed validation errors and keep every valid part.')
        if step == 'repair_limit':
            if not task or task_id == 'integration' and not project.get('work') or not (project.get('work') or parked):
                return ('human', 'no task in progress that more repairs could go to')
            prefix = self._prefix(project, task)
            escalate = {prefix + '-repair-' + p: used + 1 for p in {'fixer', 'artist', 'sound-designer', task['owner']}}
            if used >= 1:
                escalate[prefix + '-verify'] = 1   # the second extension also re-checks with a stronger verifier
            # reevaluate: the gate judges the verification and reviews it already has again, now with the larger budget. Only the budget
            # changed, so re-running them would only repeat work (snake integration, 2026-12-08: the verifier and four reviewers ran again).
            return dict(action='extra_repairs', decisions={'extra_repairs': 1}, escalate=escalate, reevaluate=True,
                        note='The repair budget ran out with findings left. One more repair runs on a stronger model: fix the root cause of each remaining '
                             'finding, not its symptom, and never reduce what the task must deliver.')
        if step == 'judgment':
            return dict(action='resolve')
        return ('human', 'no automatic recovery exists for this stop')

    @staticmethod
    def _exhausted_handoffs(project, token):
        tries = project.get('handoff_retries', {})
        stage = supervisor.stage_of(token)
        plan = (project.get('plan_validation_retries') or {}).get(str(stage[1])) if stage and stage[0] == 'project-architect' else 0
        return tries.get(token, 0) >= MAX_HANDOFF_RETRIES or tries.get(str(token) + ':scan', 0) >= MAX_SCAN_RETRIES or (plan or 0) >= MAX_PLAN_VALIDATION_RETRIES

    def _apply_decisions(self, conn, root, project, note, decisions, reevaluate, escalate, task_id, amend=None, force=False):
        """Apply a supervisor decision through the audited human path, atomically: on any refusal nothing changes. True, or the refusal."""
        try:
            decided = normalize_decisions(decisions, note)
        except ConfigurationError as exc:
            return str(exc)
        trial = copy.deepcopy(project)
        nested = conn.in_transaction
        if nested:
            conn.execute('SAVEPOINT factory_supervisor')
        try:
            self._choose_task(conn, root, trial, decided)
            if amend:
                self._amend_task(conn, root, trial, task_id, amend, note)
            self._apply_recovery(conn, root, trial, note, decided, decisions, reevaluate, 'supervisor', (trial.get('terminal') or {}).get('phase'))
            for key, level in escalate.items():
                self._escalate(conn, root, trial, key, level, task_id, note, force)
        except (ConfigurationError, KeyError, StopIteration) as exc:
            if nested:
                conn.execute('ROLLBACK TO factory_supervisor')
                conn.execute('RELEASE factory_supervisor')
            return str(exc) or type(exc).__name__
        if nested:
            conn.execute('RELEASE factory_supervisor')
        trial.setdefault('orchestration_log', []).append(dict(kind='autonomous_resume', reevaluate=bool(reevaluate), retry_keys=list(trial.get('retry_keys', [])), at=int(time.time())))
        project.clear()
        project.update(trial)
        return True

    def _escalate(self, conn, root, project, key, level, task_id, note, force=False):
        """Run a stage key on a stronger (or, with force, weaker) rung of its model ladder. The model resolver applies it per card."""
        book = project.setdefault('escalations', {})
        previous = (book.get(key) or {}).get('level', 0)
        level = max(0, min(int(level), model_ladder.MAX_LEVEL))
        if not force:
            level = max(level, previous)
        if level == previous:
            return
        if level == 0:
            book.pop(key, None)
        else:
            book[key] = dict(level=level, task=task_id, reason=note[:300], at=int(time.time()))
        entry = dict(kind='model_escalation', key=key, level=level, previous=previous, task=task_id, at=int(time.time()))
        project.setdefault('orchestration_log', []).append(entry)
        self._state.event(conn, root['root_id'], 'model_escalation', entry)

    @staticmethod
    def _drop_escalations(project, task_id):
        """A task passed: its stronger models, its AI guidance and the notes of the resumes that brought the stopped work back end with it.
        A resume note is about the stopped stage ("your note is on its next card"); kept, it sat on every later card of every task (snake,
        2026-12-08: a note about a replan was still on gate-integration's cards hours later, and workers had to reason it away)."""
        book = project.get('escalations') or {}
        for key in [k for k, v in book.items() if v.get('task') == task_id]:
            del book[key]
        (project.get('task_guidance') or {}).pop(task_id, None)
        project.pop('recovery_note', None)
        project.pop('supervisor_note', None)

    @staticmethod
    def _keep_passed_tasks(project, tasks):
        """A replan may not change a task that already passed: its output was verified against that definition. The Factory, not the
        architect, holds the definition. It may have amended the task before the task passed, and the architect's own earlier plan does not
        show the amendment (snake, 2026-12-08: an exact copy of art-style-bible as first planned stopped the whole run). So the stored task,
        with its amendment record, is kept when the plan carries it unchanged or as a version the Factory itself replaced. Any other change,
        or a passed task the plan dropped, is a plan error the architect corrects with the exact text. Returns (tasks, errors, kept_stale)."""
        stored = {t['id']: t for t in project.get('tasks') or []}
        earlier = {}
        for record in project.get('amendments') or []:
            earlier.setdefault(record.get('task'), []).append(record.get('previous') or {})
        position = {t['id']: i for i, t in enumerate(tasks)}
        result, errors, kept = list(tasks), [], []
        for done in project.get('completed') or []:
            task_id = done.get('id')
            if task_id == 'integration' or task_id not in stored:
                continue
            mine = {k: v for k, v in stored[task_id].items() if k != 'amended'}
            if task_id not in position:
                errors.append(f'{task_id}: this task already passed and the plan dropped it; keep it unchanged, as your earlier plan defined it')
                continue
            theirs = tasks[position[task_id]]
            versions = [mine]
            for previous in earlier.get(task_id, []):
                version = {k: v for k, v in mine.items() if k != 'preserve'}
                version['description'] = previous.get('description', '')
                if previous.get('preserve'):
                    version['preserve'] = previous['preserve']
                versions.append(version)
            if theirs in versions:
                result[position[task_id]] = stored[task_id]
                if theirs != mine:
                    kept.append(task_id)
                continue
            changed = sorted(k for k in set(mine) | set(theirs) if mine.get(k) != theirs.get(k))
            errors.append(f'{task_id}: this task already passed, so a replan must keep it unchanged, but the plan changed its {", ".join(changed)}. '
                          f'Put new work in a new task. The passed task, to copy exactly: {json.dumps(mine, sort_keys=True)}')
        return result, errors, kept

    def _amend_task(self, conn, root, project, task_id, amend, note):
        """A validated amendment of one unfinished task's description (and preserve list). Recorded with the text it replaced."""
        task = next((t for t in project['tasks'] if t['id'] == task_id), None)
        if task is None or task_id in {t['id'] for t in project['completed']}:
            raise ConfigurationError('Only a task of the plan that has not passed can be amended')
        previous = dict(description=task.get('description', ''), preserve=task.get('preserve'))
        task['description'] = amend['description']
        if 'preserve' in amend:
            if amend['preserve']:
                task['preserve'] = amend['preserve']
            else:
                task.pop('preserve', None)
        task['amended'] = dict(by='supervisor', reason=note[:400], at=int(time.time()))
        record = dict(task=task_id, previous=previous, description=task['description'], preserve=task.get('preserve'), note=note[:500], at=int(time.time()))
        project.setdefault('amendments', []).append(record)
        self._state.event(conn, root['root_id'], 'task_amended', record)

    def _begin_resolution(self, conn, root, project, category, reason, task_id, token, sig, parked):
        """Put the project in 'resolving': one strong-model stage diagnoses the stop and picks one decision from a closed menu."""
        config = self._autonomy()
        book = supervisor.ledger(project)
        epoch = str(book['epoch'])
        book['resolutions'][epoch] = book['resolutions'].get(epoch, 0) + 1
        book['resolution_count'] = book.get('resolution_count', 0) + 1
        key = 'project-resolve-' + str(book['resolution_count'])
        dossier = self._dossier(conn, root, project, category, reason, task_id, token, parked)
        project['resolving'] = dict(n=book['resolution_count'], key=key, signature=sig, category=category, reason=reason[:4000], task=task_id,
                                    parked=parked is not None, token=token, terminal=project.pop('terminal'), resume_mode=project.get('resume_mode'),
                                    at=int(time.time()), invalid=0, dossier=dossier)
        project.pop('retro', None)
        project.update(mode='resolving', active_keys=[])
        self._escalate(conn, root, project, key, config['resolver_level'], None, 'AI resolution', force=True)
        entry = supervisor.record(project, dict(action='resolve', category=category, task=task_id, signature=sig, stage=token, detail=('AI resolution started: ' + reason)[:300]))
        self._state.event(conn, root['root_id'], 'autonomous_resolution_started', dict(entry, key=key))

    def _current_blocking(self, project, task_id):
        gate = next((h for h in reversed(project.get('history', [])) if h.get('task') == task_id and h.get('blocking')), None)
        if gate:
            return [str(b) for b in gate['blocking']]
        work = project.get('work') if project.get('active_task') == task_id else ((project.get('parked') or {}).get(task_id) or {}).get('work') or {}
        return [str(b) for b in (work or {}).get('blocking') or []]

    def _dossier(self, conn, root, project, category, reason, task_id, token, parked):
        """Everything the resolver needs, in one place: the stop, the task, what was tried, the evidence files and the plans."""
        task = self._task_by_id(project, task_id) if task_id else None
        work = (parked or {}).get('work') if parked is not None else project.get('work')
        evidence = []
        for h in reversed(project.get('history', [])):
            key = h.get('key') or ''
            if (task and not self._owns_key(project, task, key)) or (not task and not key.startswith('project-')) or key.startswith('project-resolve'):
                continue
            evidence.append({k: h[k] for k in ('key', 'profile', 'task_id', 'cycle', 'verdict', 'reason', 'findings', 'failed_checks', 'artifacts') if h.get(k)})
            if len(evidence) >= 12:
                break
        stopped = None
        stage = supervisor.stage_of(token)
        if stage:
            rows = self._controller._rows(conn, root, stage[0], stage[1])
            if rows:
                run = None
                try:
                    run = self._board.get_run(conn, rows[0].get('active_run_id')) if rows[0].get('active_run_id') else None
                except Exception:
                    run = None
                meta = getattr(run, 'metadata', None) or {}
                stopped = dict(key=stage[0], cycle=stage[1], task_id=rows[0]['task_id'], summary=str(getattr(run, 'summary', '') or '')[:600],
                               blocked_reason=str(meta.get('blocked_reason') or '')[:1500], plan_defect=str(meta.get('plan_defect') or '')[:800],
                               tool_defect=str(meta.get('tool_defect') or '')[:800], spec_conflicts=meta.get('spec_conflicts') or [],
                               findings=meta.get('findings') or [], artifacts=meta.get('artifacts') or [])
        grants = project.get('replan_grants', {})
        return dict(stop=dict(reason=reason[:3000], category=category, meaning=supervisor.PLAIN.get(category, '')), task=task,
                    task_state=dict(step=(work or {}).get('step'), cycle=(work or {}).get('cycle'), repairs_used=list(budget_used(work)) if work else None,
                                    extra_repairs=(work or {}).get('extra_repairs', 0), blocking=self._current_blocking(project, task_id) if task_id else []),
                    stopped_stage=stopped, evidence=list(reversed(evidence)),
                    already_tried=[a for a in supervisor.ledger(project)['actions'] if a.get('task') == task_id][-10:],
                    plans=[dict(profile=p['profile'], path=p.get('path')) for p in project.get('plans', [])],
                    constraints=[{k: c[k] for k in ('id', 'kind', 'reason', 'preserve', 'paths', 'colors', 'rules') if c.get(k)} for c in constraints_of(project, task_id)],
                    waivers=[{k: w[k] for k in ('id', 'path', 'source', 'claim', 'reason') if w.get(k)} for w in project.get('waivers', [])],
                    rulings=finding_rulings.card_view(project, task_id) if task_id else [],
                    completed_tasks=[t['id'] for t in project.get('completed', [])], parked_tasks=sorted(project.get('parked') or {}),
                    replans_left=max(0, MAX_REPLANS + grants.get('granted', 0) - project.get('replans', 0)))

    def _resolve(self, conn, root, definition, context, project):
        resolving = project['resolving']
        config = self._autonomy() or supervisor.settings(True)
        node = self._node(conn, root, definition, context, project, resolving['key'], 'prepare', config['resolver_profile'], RESOLVE, self._inputs(project), cycle=0)
        if not node:
            return False
        row, result = node
        try:
            decision = self._check_resolution(project, resolving, retained_json(result.metadata['artifacts'], 'resolution.json'), context)
        except ConfigurationError as exc:
            if resolving['invalid'] < 1:
                # One correction with the exact reason, like any malformed handoff; a second unusable resolution goes to a human.
                resolving['invalid'] += 1
                project.setdefault('handoff_rejections', {})[resolving['key']] = dict(attempt=1, max_attempts=2, rejected_task=row['task_id'], reason='resolution.json rejected: ' + str(exc),
                    instruction='Correct resolution.json so it can be applied (the reason says exactly what is wrong), keep your diagnosis, and attach RESOLUTION.md and resolution.json again.')
                project.setdefault('retry_keys', []).append(resolving['key'] + ':0')
                self._state.event(conn, root['root_id'], 'handoff_rejected', dict(key=resolving['key'], task_id=row['task_id'], reason=str(exc)[:600], attempt=1))
                return True
            raise ConfigurationError('The resolution could not be applied: ' + str(exc))
        return self._apply_resolution(conn, root, project, resolving, decision, row, result)

    def _check_resolution(self, project, resolving, document, context):
        """Deterministic guardrails on the resolver's decision. Returns the normalized decision; ConfigurationError says what is wrong."""
        if not isinstance(document, dict) or document.get('schema') != 'factory-resolution/v1':
            raise ConfigurationError('resolution.json must be an object with "schema": "factory-resolution/v1"')
        kind = document.get('decision')
        if kind not in self.RESOLUTION_DECISIONS:
            raise ConfigurationError('"decision" must be one of: ' + ', '.join(self.RESOLUTION_DECISIONS))
        diagnosis = document.get('diagnosis')
        if not isinstance(diagnosis, str) or len(diagnosis.strip()) < 40:
            raise ConfigurationError('"diagnosis" must state the root cause in at least 40 characters')
        task_id = resolving.get('task')
        if document.get('task') not in (None, '', task_id):
            raise ConfigurationError('"task" must be ' + json.dumps(task_id) + ', the task this stop is about')
        escalate = document.get('escalate', 0)
        if type(escalate) is not int or not 0 <= escalate <= model_ladder.MAX_LEVEL:
            raise ConfigurationError('"escalate" is 0, 1 or 2 (rungs above the stage\'s own model)')
        found = dict(decision=kind, diagnosis=diagnosis.strip()[:3000], escalate=escalate)
        if kind in ('retry', 'amend_task', 'extra_repairs', 'dismiss_findings'):
            note = document.get('note_to_worker')
            if not isinstance(note, str) or len(note.strip()) < 20:
                raise ConfigurationError('"note_to_worker" must tell the next attempt what to do differently (20+ characters)')
            found['note'] = note.strip()[:2000]
        if kind in ('amend_task', 'extra_repairs', 'dismiss_findings') and not task_id:
            raise ConfigurationError(kind + ' needs a task, and this stop is not about one')
        if kind in ('retry', 'amend_task') and not supervisor.stage_of(resolving.get('token')):
            raise ConfigurationError(kind + ' re-runs the stopped stage, and no stopped stage is recorded; choose replan or escalate_to_human')
        amend = document.get('amend')
        if kind == 'amend_task' and not isinstance(amend, dict):
            raise ConfigurationError('amend_task needs "amend": {"description": "..."}')
        if amend is not None:
            if kind not in ('amend_task', 'retry', 'extra_repairs'):
                raise ConfigurationError('"amend" goes with amend_task, retry or extra_repairs only')
            found['amend'] = self._check_amendment(project, task_id, amend)
        if kind == 'extra_repairs':
            repairs = document.get('repairs', 1)
            if type(repairs) is not int or not 1 <= repairs <= 2:
                raise ConfigurationError('"repairs" is 1 or 2')
            work = project.get('work') if project.get('active_task') == task_id else ((project.get('parked') or {}).get(task_id) or {}).get('work')
            if not work:
                raise ConfigurationError('extra_repairs needs the task in progress or parked; it is neither')
            found['repairs'] = repairs
        if kind == 'dismiss_findings':
            found['rulings'] = self._check_dismissals(project, task_id, document.get('dismiss'), context)
        if kind == 'replan':
            reason = document.get('reason')
            if not isinstance(reason, str) or len(reason.strip()) < 40:
                raise ConfigurationError('replan needs "reason": what the plan gets wrong (40+ characters)')
            found['reason'] = reason.strip()[:2000]
        if kind == 'escalate_to_human':
            found['human'] = self._check_human(document.get('human'))
        if kind == 'factory_defect':
            found['defect'] = self._check_defect(document.get('defect'))
        return found

    def _check_amendment(self, project, task_id, amend):
        if not isinstance(amend, dict) or set(amend) - {'description', 'preserve'}:
            raise ConfigurationError('"amend" may change only "description" and "preserve": a task\'s id, owner, dependencies, needs and visual requirements are fixed')
        task = next((t for t in project['tasks'] if t['id'] == task_id), None)
        if task is None or task_id in {t['id'] for t in project['completed']}:
            raise ConfigurationError('only a task of the plan that has not passed can be amended')
        description = amend.get('description')
        if not isinstance(description, str) or not 40 <= len(description.strip()) <= 6000:
            raise ConfigurationError('"amend.description" is the whole corrected task description, 40 to 6000 characters')
        found = dict(description=description.strip())
        if 'preserve' in amend:
            preserve = amend['preserve']
            if not isinstance(preserve, list) or len(preserve) > 20 or any(not isinstance(p, str) or not p.strip() or p.strip() in ('*', '**', '**/*', '/', '.', './')
                                                                          or p.strip().startswith('/') or '..' in p.split('/') for p in preserve):
                raise ConfigurationError('"amend.preserve" lists up to 20 concrete project paths or narrow globs')
            found['preserve'] = sorted({p.strip() for p in preserve})
        if refs.authoritative(project.get('reference_records', [])):
            clash = refs.find_contradictions(project['reference_records'], {'amended task ' + task_id: found['description']})
            if clash:
                raise ConfigurationError('the amended description contradicts approved reference requirements: ' + self._describe(clash))
        return found

    def _check_dismissals(self, project, task_id, items, context):
        if not isinstance(items, list) or not 1 <= len(items) <= 5:
            raise ConfigurationError('"dismiss" lists 1 to 5 findings')
        blocking = self._current_blocking(project, task_id)
        rulings = []
        for item in items:
            if not isinstance(item, dict) or set(item) - {'finding', 'path', 'claim', 'reason', 'evidence'}:
                raise ConfigurationError('each dismiss entry is {"finding", "path", "claim", "reason", "evidence"}')
            ref = item.get('finding')
            match = next((b for b in blocking if isinstance(ref, str) and ref.strip() and b.startswith(ref.strip())), None)
            if not match:
                raise ConfigurationError('dismiss names a finding that does not block this task now: ' + str(ref)[:80] + ' (blocking: ' + '; '.join(b[:70] for b in blocking[:6]) + ')')
            source = match.split(':', 1)[0]
            if source in self.NEVER_DISMISSED:
                raise ConfigurationError(source + ' findings are never dismissed automatically; they need a human')
            path = file_of(match)
            if not path or item.get('path') != path:
                raise ConfigurationError('dismiss "path" must be the file the finding cites: ' + str(path))
            claim = item.get('claim')
            if not isinstance(claim, list) or not 1 <= len(claim) <= 5 or any(not isinstance(t, str) or len(t.strip()) < 3 or t.strip().lower() not in match.lower() for t in claim):
                raise ConfigurationError('dismiss "claim" lists 1 to 5 terms (3+ characters) that appear in the finding text')
            rulings.append(dict(task=task_id, paths=[path], source=source, claim=[t.strip() for t in claim], verdict='false_positive',
                                reason=item.get('reason'), evidence=item.get('evidence')))
        finding_rulings.normalize_rulings(rulings, 'AI resolution', context['project_dir'])   # a bad entry is reported to the resolver now
        return rulings

    @staticmethod
    def _check_human(value):
        if not isinstance(value, dict):
            raise ConfigurationError('escalate_to_human needs "human": {"question", "context", "options", "recommendation"}')
        question, context, options, recommendation = value.get('question'), value.get('context'), value.get('options'), value.get('recommendation')
        if not isinstance(question, str) or len(question.strip()) < 10 or not isinstance(context, str) or len(context.strip()) < 20:
            raise ConfigurationError('"human.question" (10+ characters) and "human.context" (20+ characters) are required')
        if not isinstance(options, list) or not 2 <= len(options) <= 4 or any(not isinstance(o, dict) or not isinstance(o.get('label'), str) or len(o['label'].strip()) < 3
                                                                                or not isinstance(o.get('consequence'), str) or len(o['consequence'].strip()) < 5 for o in options):
            raise ConfigurationError('"human.options" lists 2 to 4 {"label", "consequence"}')
        if not isinstance(recommendation, str) or len(recommendation.strip()) < 10:
            raise ConfigurationError('"human.recommendation" says which option and why (10+ characters)')
        return dict(question=question.strip()[:500], context=context.strip()[:3000], recommendation=recommendation.strip()[:1000],
                    options=[dict(label=o['label'].strip()[:120], consequence=o['consequence'].strip()[:400]) for o in options])

    @staticmethod
    def _check_defect(value):
        if not isinstance(value, dict) or any(not isinstance(value.get(k), str) for k in ('where', 'what', 'fix')):
            raise ConfigurationError('factory_defect needs "defect": {"where", "what", "fix"}')
        where, what, fix = (value[k].strip() for k in ('where', 'what', 'fix'))
        if len(where) < 3 or len(what) < 40 or len(fix) < 20:
            raise ConfigurationError('"defect.where" names the Factory file, tool or card text at fault (3+ characters), "defect.what" says what is wrong '
                                     '(40+ characters) and "defect.fix" the change that would fix it (20+ characters)')
        return dict(where=where[:300], what=what[:1000], fix=fix[:1000])

    def _apply_resolution(self, conn, root, project, resolving, decision, row, result):
        report = next((a for a in result.metadata.get('artifacts', []) if Path(a).name.startswith('RESOLUTION') and Path(a).suffix == '.md'), None)
        project.pop('resolving', None)
        (project.get('escalations') or {}).pop(resolving['key'], None)   # the resolver's stronger model ends with its resolution
        project.update(terminal=resolving['terminal'], resume_mode=resolving['resume_mode'], mode='retro')
        task_id, kind = resolving['task'], decision['decision']
        base = dict(category=resolving['category'], task=task_id, signature=resolving['signature'], resolver_task=row['task_id'], decision=kind,
                    diagnosis=decision['diagnosis'][:600], report=report)
        if kind == 'escalate_to_human':
            human = decision['human']
            project['terminal'] = dict(project['terminal'], supervised='exhausted')
            book = supervisor.ledger(project)
            book['brief'] = supervisor.brief(resolving['category'], resolving['reason'], project, task_id,
                                             dict(why='the AI resolution judged this a decision for you', diagnosis=decision['diagnosis'], question=human['question'],
                                                  context=human['context'], choices=human['options'], recommendation=human['recommendation'], report=report,
                                                  stop=self._stop_stamp(project['terminal']), ai_decision=True, factory=supervisor.FACTORY_DEPLOY))
            entry = supervisor.record(project, dict(action='human', **base, detail=('AI resolution: ' + human['question'])[:300], problem=resolving['reason'][:300]))
            self._state.event(conn, root['root_id'], 'autonomous_resolution', entry)
            return True
        if kind == 'factory_defect':
            # The Factory's own code, tool or instructions are wrong, so no decision on the menu can work. That is not a question for the owner:
            # the stop is recorded as a Factory defect, which waits for a fixed Factory and runs the stopped stage again by itself after the next
            # deploy (snake, 2026-12-08: an escalation for a controller defect stayed stopped after the fix was deployed until someone resumed it).
            defect, parked = decision['defect'], project.get('parked') or {}
            if resolving['parked'] and task_id in parked:
                parked[task_id]['category'] = 'controller'
            else:
                project['terminal'] = dict(project['terminal'], category='controller')
            project['terminal'] = dict(project['terminal'], supervised='exhausted')
            book = supervisor.ledger(project)
            book['brief'] = supervisor.brief('controller', resolving['reason'], project, task_id,
                                             dict(why='the AI resolution found a defect in the Factory itself, so no recovery decision could work', diagnosis=decision['diagnosis'],
                                                  defect=defect, report=report, stop=self._stop_stamp(project['terminal']), factory=supervisor.FACTORY_DEPLOY))
            what = 'Factory defect (AI resolution): ' + defect['what']
            entry = supervisor.record(project, dict(action='human', **dict(base, category='controller'), detail=what[:300], problem=what[:300]))
            self._state.event(conn, root['root_id'], 'autonomous_resolution', entry)
            return True
        note = 'Factory supervisor (AI resolution): ' + decision['diagnosis'][:700] + (' Next: ' + decision['note'] if decision.get('note') else '')
        if kind == 'replan':
            outcome = self._apply_replan(conn, root, project, task_id, decision['reason'], note)
        else:
            decisions, reevaluate, escalate = {}, False, {}
            stage = supervisor.stage_of(resolving['token'])
            if resolving['parked']:
                decisions['task'] = task_id
            if kind in ('retry', 'amend_task'):
                decisions['retry_stage'] = True
                if stage and decision['escalate']:
                    escalate[stage[0]] = decision['escalate']
            elif kind == 'extra_repairs':
                decisions['extra_repairs'] = decision['repairs']
                if decision['escalate']:
                    task = self._task_by_id(project, task_id)
                    prefix = self._prefix(project, task)
                    escalate = {prefix + '-repair-' + p: decision['escalate'] for p in {'fixer', 'artist', 'sound-designer', task['owner']}}
            elif kind == 'dismiss_findings':
                decisions['rulings'] = decision['rulings']
                reevaluate = True
            outcome = self._apply_decisions(conn, root, project, note, decisions, reevaluate, escalate, task_id, amend=decision.get('amend'))
        if outcome is not True:
            project['terminal'] = dict(project['terminal'], supervised='exhausted',
                                       reason=project['terminal']['reason'] + ' | The AI resolution (' + kind + ') could not be applied: ' + outcome[:400])
            entry = supervisor.record(project, dict(action='resolution_failed', **base, detail=outcome[:300]))
            self._state.event(conn, root['root_id'], 'autonomous_resolution_failed', entry)
            return True
        if task_id and decision.get('note') and kind != 'replan':
            # The diagnosis and what to do differently stay on every card of this task until it passes; a later automatic retry's own note
            # (supervisor_note) is about that retry only and must not replace them.
            project.setdefault('task_guidance', {})[task_id] = dict(note=note[:2800], resolver_task=row['task_id'], report=report, at=int(time.time()))
        entry = supervisor.record(project, dict(action='resolution', **base, detail=decision['diagnosis'][:300]))
        self._state.event(conn, root['root_id'], 'autonomous_resolution', entry)
        return True

    def _apply_replan(self, conn, root, project, task_id, reason, note):
        trial = copy.deepcopy(project)
        trial.pop('terminal', None)
        trial.pop('retro', None)
        trial.update(mode=trial.get('resume_mode') or 'tasks', active_keys=[])
        task = self._task_by_id(trial, task_id) if task_id and task_id != 'integration' else None
        findings = self._current_blocking(trial, task_id) if task_id else []
        done = {r[0] for r in conn.execute("SELECT id FROM tasks WHERE status='done'")}
        inputs = [h['task_id'] for h in trial.get('history', []) if h.get('task_id') in done][-6:]
        if not self._replan(conn, root, trial, task, 'AI resolution: ' + reason, findings, inputs):
            return 'the replan budget of this run is spent'
        trial['supervisor_note'] = note
        trial.setdefault('orchestration_log', []).append(dict(kind='autonomous_replan', reason=reason[:400], at=int(time.time())))
        project.clear()
        project.update(trial)
        return True

    def wants_revisit(self, conn, root):
        """A stopped run the supervisor has not looked at (stopped by an older Factory, before autonomy was on) or whose wait is due."""
        if not self._autonomy() or not root or root['phase'] not in ('blocked', 'human_review'):
            return False
        row = conn.execute('SELECT document FROM factory_project_execution WHERE root_id=?', (root['root_id'],)).fetchone()
        if not row:
            return False
        project = json.loads(row[0])
        terminal = project.get('terminal') or {}
        if project.get('mode') != 'finished' or project.get('awaiting') or terminal.get('phase') not in ('blocked', 'human_review'):
            return False
        book = project.get('supervisor') or {}
        if book.get('waiting'):
            return time.time() >= book['waiting'].get('retry_after', 0)
        return book.get('seen') != self._stop_stamp(terminal) or self._updated_since_hand_over(book, self._stop_stamp(terminal))

    @staticmethod
    def _updated_since_hand_over(book, stamp):
        """This stop went to a human as a Factory defect or a failure outside the work, and a different Factory deploy is installed now."""
        brief = book.get('brief') or {}
        return bool(supervisor.FACTORY_DEPLOY and brief.get('stop') == stamp and brief.get('category') in supervisor.RETRY_AFTER_DEPLOY
                    and not brief.get('ai_decision') and brief.get('factory') != supervisor.FACTORY_DEPLOY)

    def revisit(self, conn, root, definition):
        """Let the supervisor look at a stopped run once: the stop goes through the same path as a fresh one (recover, wait or hand over)."""
        row = conn.execute('SELECT document FROM factory_project_execution WHERE root_id=?', (root['root_id'],)).fetchone()
        project = migrate_project(json.loads(row[0]))
        project['mode'] = 'retro'
        self._save(conn, root, project)
        return self.reconcile(conn, root, definition)

    def resume(self, conn, root, note, decisions=None, reevaluate=False):
        # Validate a human decision before anything changes; an invalid one leaves the project exactly as it was.
        decided = normalize_decisions(decisions, note)
        row = conn.execute('SELECT document FROM factory_project_execution WHERE root_id=?', (root['root_id'],)).fetchone()
        project = json.loads(row[0]) if row else {}
        self._choose_task(conn, root, project, decided)
        if decided['extra_repairs'] and 'work' not in project:
            raise ConfigurationError('extra_repairs applies to a task in progress; none is')
        if decided['plan_correction'] and 'plan_review' not in (project.get('mode'), project.get('resume_mode')):
            raise ConfigurationError('plan_correction applies to a plan-review stop; this project did not stop there')
        awaiting = project.get('awaiting')
        if decisions and awaiting and not project.get('terminal'):
            raise ConfigurationError('Waivers and constraints apply to a blocked stage, not to plan approval')
        if root['phase'] == 'blocked' and awaiting and not project.get('terminal'):
            # Approval is an explicit, bound decision. 'REJECT: <feedback>' returns the plan to the director; only the exact phrase
            # "APPROVE <root> <plan sha12> <references digest12|none>" approves. Any other note (a recovery note, a retry reason) approves nothing.
            profile, text = awaiting['profile'], note.strip()
            rejected = text.upper().startswith('REJECT:')
            if rejected and not text[7:].strip():
                raise ConfigurationError('A rejection requires feedback for the director')
            if not rejected:
                phrase = self._approval_phrase(root['root_id'], project)
                if not (text == phrase or text.startswith(phrase + ' ')):
                    raise ConfigurationError('This root awaits a human decision on the art-director plan. Approve with exactly "' + phrase + '" (optionally followed by a comment), '
                                             'or reject with "REJECT: <feedback>". A recovery note never approves a plan.')
            del project['awaiting']
            if rejected:
                project['plans'] = [p for p in project['plans'] if p['profile'] != profile]
                project.setdefault('director_feedback', {})[profile] = text[7:].strip()
                project.setdefault('director_gen', {})[profile] = project.get('director_gen', {}).get(profile, 0) + 1
            else:
                approval = dict(sha256=awaiting['sha256'], note=text)
                if awaiting.get('mockup'):
                    # The human approved the plan by looking at this mockup: pin its bytes. With no approved reference image it is the game's visual source of truth.
                    try:
                        approval.update(mockup=awaiting['mockup'], mockup_sha256=hashlib.sha256(Path(awaiting['mockup']).read_bytes()).hexdigest())
                    except OSError:
                        pass
                project.setdefault('approvals', {})[profile] = approval
            self._save(conn, root, project)
            conn.execute("UPDATE factory_workflow_roots SET phase='project',reason='' WHERE root_id=?", (root['root_id'],))
            decision = dict(profile=profile, decision='rejected' if rejected else 'approved', sha256=awaiting['sha256'], note=text, execution_version=2)
            self._state.event(conn, root['root_id'], 'human_plan_decision', decision)
            self._board._append_event(conn, root['root_id'], 'workflow_resumed', dict(note=note))
            return
        self._apply_recovery(conn, root, project, note, decided, decisions, reevaluate, 'human', root['phase'])
        supervisor.new_epoch(project)   # a human acted: new information, so the supervisor's per-stop budgets start again
        project.setdefault('orchestration_log', []).append(dict(kind='human_resume', reevaluate=bool(reevaluate), retry_keys=list(project.get('retry_keys', [])), at=int(time.time())))
        self._save(conn, root, project)
        conn.execute("UPDATE factory_workflow_roots SET phase='project',reason='' WHERE root_id=?", (root['root_id'],))
        self._state.event(conn, root['root_id'], 'human_resume', dict(note=note, execution_version=2))
        self._board._append_event(conn, root['root_id'], 'workflow_resumed', dict(note=note))

    def _apply_recovery(self, conn, root, project, note, decided, decisions, reevaluate, actor, phase):
        """Apply a validated recovery decision to the in-memory project: the shared path of a human resume and of the supervisor.
        ``phase`` is the stop the decision answers (the root's phase for a human; the stop's own phase for the supervisor, which acts before
        the root is stopped). The caller saves the project."""
        human = actor == 'human'
        exhausted = {k: v for k, v in project.get('handoff_retries', {}).items() if v >= (MAX_SCAN_RETRIES if k.endswith(':scan') else MAX_HANDOFF_RETRIES)}
        exhausted_plan = {k: v for k, v in project.get('plan_validation_retries', {}).items() if v >= MAX_PLAN_VALIDATION_RETRIES}
        if decided['extra_handoff_retries'] and not (exhausted or exhausted_plan):
            raise ConfigurationError('extra_handoff_retries applies to a stage whose handoff or plan-correction retries are exhausted; none is')
        if decided['retry_stage'] and reevaluate:
            raise ConfigurationError('retry_stage re-runs the stopped stage; reevaluate judges its existing evidence. Choose one')
        stopped = ('blocked', 'human_review') if reevaluate or decided['extra_handoff_retries'] or decided['retry_stage'] \
            or decided['extra_repairs'] or decided['model_overrides'] or decided['park'] or decided['task'] else ('blocked',)
        if phase not in stopped or project.get('terminal', {}).get('phase') not in stopped:
            raise ConfigurationError('Only an infrastructure-blocked project can resume; changed scope requires a new task')
        project.update(mode=project['resume_mode'], active_keys=[], recoveries=project.get('recoveries', 0)+1)
        if human:
            project['recovery_note'] = note
            project.pop('supervisor_note', None)
        else:
            project['supervisor_note'] = note
        for rejection in project.get('handoff_rejections', {}).values():
            rejection.pop('token', None)   # a human acted: a rejection after this resume is not a repeat of one before it
        if decided['extra_handoff_retries']:
            # A bounded, audited human grant: the exhausted budgets get this many attempts back. Approvals, the approved plan and every other state stay as they are.
            grant = decided['extra_handoff_retries']
            for key, value in exhausted.items():
                project['handoff_retries'][key] = max(0, (MAX_SCAN_RETRIES if key.endswith(':scan') else MAX_HANDOFF_RETRIES) - grant)
            for key in exhausted_plan:
                project['plan_validation_retries'][key] = max(0, MAX_PLAN_VALIDATION_RETRIES - grant)
            project.setdefault('orchestration_log', []).append(dict(kind='human_handoff_grant' if human else 'autonomous_handoff_grant', amount=grant, budgets=sorted([*exhausted, *('plan:' + k for k in exhausted_plan)]),
                                                                   reason=note.strip()[:500], at=int(time.time())))
        if decided['model_overrides']:
            # A human chose another model for these profiles in this project: later stages of the profile use it (the resolver validates it
            # against the model catalog). Recorded, never silent.
            kept = project.setdefault('model_overrides', {})
            for profile, spec in decided['model_overrides'].items():
                if spec is None:
                    kept.pop(profile, None)  # dropped by the human: the profile's own configured model applies again; the log below records it
                else:
                    kept[profile] = dict(spec, note=note.strip()[:300], at=int(time.time()))
            project.setdefault('orchestration_log', []).append(dict(kind='human_model_override', profiles=sorted(decided['model_overrides']),
                                                                   models={p: (s['provider'] + '/' + s['model'] if s else 'profile default') for p, s in decided['model_overrides'].items()},
                                                                   reason=note.strip()[:500], at=int(time.time())))
        project.setdefault('scan_resolved', []).extend(i for i in re.findall(r'SCAN-BENIGN ([0-9a-f]{8})', note) if i not in project.get('scan_resolved', []))
        if project.get('references_digest'):
            task = self._board.get_task(conn, root['root_id'])
            current = refs.load_references(self._controller._context(task)['project_dir'])['digest']
            if current != project['references_digest']:
                phrase = 'APPROVE-REFERENCES ' + current[:12]
                if phrase not in note:
                    raise ConfigurationError('The approved references changed since the run started. A human must re-approve them: include "' + phrase + '" in the resume note. '
                                             'Recovery alone never re-approves references.')
                project.pop('references_digest', None)
        project.pop('terminal', None);project.pop('retro', None)
        new_rulings = []
        if decided['rulings']:
            task = self._board.get_task(conn, root['root_id'])
            project_dir = self._controller._context(task)['project_dir']
            if not project_dir:
                raise ConfigurationError('A ruling binds project files, but this run has no project directory')
            new_rulings = finding_rulings.normalize_rulings(decided['rulings'], note, project_dir)
            finding_rulings.merge(project, new_rulings)
            self._state.event(conn, root['root_id'], 'human_ruling' if human else 'autonomous_ruling', dict(note=note.strip()[:500], rulings=new_rulings, execution_version=2))
        known = {w['id'] for w in project.setdefault('waivers', [])}
        project['waivers'].extend(w for w in decided['waivers'] if w['id'] not in known)
        stored = [constraint_view(c) for c in project.setdefault('constraints', [])]  # decisions recorded before ids existed get one now
        project['constraints'] = stored + [c for c in decided['constraints'] if c['id'] not in {k['id'] for k in stored}]
        if decided['plan_correction']:
            project['plan_class_overrides'] = dict(gen=project.get('gen', 0), ids=decided['plan_correction'], note=note.strip()[:500], at=int(time.time()))
        if decided['extra_replans']:
            grants = project.setdefault('replan_grants', dict(granted=0, consumed=0, log=[]))
            grants['granted'] += decided['extra_replans']
            grants['log'].append(dict(kind='granted', amount=decided['extra_replans'], reason=note.strip()[:500], at=int(time.time())))
        if decided['on_exhaustion'] and 'work' in project:
            project['work']['on_exhaustion'] = decided['on_exhaustion']
        if decided['extra_repairs']:
            # Granted to the task in progress only: it lives in that task's work record and disappears with it.
            project['work']['extra_repairs'] = project['work'].get('extra_repairs', 0) + decided['extra_repairs']
        if decisions:
            self._state.event(conn, root['root_id'], 'human_decision' if human else 'autonomous_decision', dict(note=note, waivers=[w['id'] for w in decided['waivers']], rulings=[r['id'] for r in new_rulings],
                              constraints=decided['constraints'], extra_repairs=decided['extra_repairs'],
                              extra_replans=decided['extra_replans'], extra_handoff_retries=decided['extra_handoff_retries'], on_exhaustion=decided['on_exhaustion'], plan_correction=decided['plan_correction'],
                              execution_version=2))
        gen = project.get('gen', 0)
        if 'work' in project:
            work = project['work']
            task = self._current(project)
            prefix = self._prefix(project, task)
            if decisions and work['step'] == 'repairing' and work['repairs'] and work['cycle'] > 0 and not work.get('tree_moved') and not self._repair_done(conn, root, prefix, work):
                # The repairs were dispatched against findings the decision may have changed: retire the stalled repair and
                # judge the evidence that already exists again, instead of repeating verification or review work. The stalled card is left
                # on the board (blocked, harmless): archiving needs its own transaction, which this one already holds.
                # A task restored onto a tree that moved has no evidence about the current tree to judge: its repair runs again instead.
                stalled = [f'{prefix}-repair-{profile}:{work["cycle"]}' for profile in work['repairs']]
                done = self._controller._rows(conn, root, work['writer_key'], work['cycle']) if work.get('writer_key') else []
                if done and done[0]['accepted_run_id'] is not None:
                    # An earlier repair of this cycle already changed the tree: verify that tree again instead of rolling the cycle back
                    # to a writer that cycle never had.
                    work.update(step='verifying', repairs=[])
                    work.pop('repair_findings', None)
                    project['retry_keys'] = stalled
                    stalled = None
                if stalled is not None:
                    work.update(step='reviewing', cycle=work['cycle'] - 1, repairs=[])
                    if work.get('charges'):
                        work['charges'].pop()  # the repair that never ran was never spent
                    work.pop('repair_findings', None)
                    # A repair that is still needed for the same profile reuses the stage key of the card that stalled (possibly one the worker
                    # blocked itself); it must start as a new attempt, not stop on that card again.
                    project['retry_keys'] = stalled
            elif reevaluate:
                # Judge the evidence that already exists again under the current rules: no stage is retried or repeated.
                project['retry_keys'] = []
            elif work['step'] in ('verifying', 'reviewing'):
                keys = [prefix + '-verify', *[prefix + '-' + p for p in self._panel(task, work, project.get('qa_tester', False))]]
                tokens = [f'{key}:{work["cycle"]}' for key in keys]
                stalled = project.get('last_node') if decided['retry_stage'] else None
                if decided['retry_stage'] and stalled not in tokens:
                    # A stop recorded before last_node existed: the stalled stage is the only one of this cycle with a row that was never accepted.
                    pending = [t for t in tokens if (rows := self._controller._rows(conn, root, *t.rsplit(':', 1)[:1], int(t.rsplit(':', 1)[1])))
                               and rows[0]['accepted_run_id'] is None]
                    stalled = pending[0] if len(pending) == 1 else None
                if stalled in tokens:
                    # An explicit stage retry re-runs only the stage that stopped; verification and reviews already accepted stay as they are.
                    work['step'] = 'verifying' if stalled == tokens[0] else 'reviewing'
                    project['retry_keys'] = [stalled]
                else:
                    work['step'] = 'verifying'
                    project['retry_keys'] = tokens
            else:
                profile = work['repairs'][0] if work['step'] == 'repairing' else task['owner']
                key = prefix + ('-repair-' + profile if work['step'] == 'repairing' else '-implement')
                project['retry_keys'] = [f'{key}:{work["cycle"]}']
        elif project['mode'] == 'scope':
            project['retry_keys'] = ['project-scope:0']
        elif project['mode'] == 'plan_review':
            project['retry_keys'] = [f'project-plan-review:{gen}']
        elif project['mode'] == 'planning':
            captured = {p['profile'] for p in project['plans']}
            missing = [p for p in project['planners'] if p != 'architect' and p not in captured]
            project['retry_keys'] = [f"project-{p}:{project.get('director_gen', {}).get(p, 0)}" for p in missing] or [f'project-architect:{gen}']
        else:
            project['retry_keys'] = []
        if decided['retry_stage']:
            self._retry_stage(conn, root, project, note, actor)
        if reevaluate:
            project['retry_keys'] = []  # whatever the stopped mode, judge the existing evidence instead of retrying a stage

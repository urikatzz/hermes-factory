"""Normalize worker evidence without consulting mutable profile defaults."""
from dataclasses import dataclass
import json
import re
from pathlib import PurePath

from .findings import SEVERITIES, normalize as normalize_findings
from .model_policy import ConfigurationError
from .project_decisions import validate_spec_conflicts
from .tool_incidents import validate_tool_incidents


@dataclass(frozen=True)
class StageResult:
    valid: bool
    reason: str
    kind: str
    run_id: int | None
    metadata: dict


VERDICTS = {'prepare': ('DONE','BLOCKED'), 'implement': ('DONE','BLOCKED'), 'repair': ('DONE','BLOCKED'), 'review': ('NO_BLOCKING_FINDINGS','CHANGES_REQUIRED'), 'verify': ('PASS','FAIL')}


def legacy_results(metadata):
    """A verifier handoff written before acceptance criteria were removed reports ac_results {"AC1": "pass"|"fail"|"unverified:<cause>"}.
    Its content is kept as what it means now: a failure is a finding, a missing test hook is a harness gap, a missing environment blocks."""
    results = metadata.pop('ac_results', None)
    if not isinstance(results, dict):
        return
    findings = list(metadata.get('findings') or [])
    gaps = dict(metadata.get('environment_gaps') or {}) if isinstance(metadata.get('environment_gaps'), dict) else {}
    harness = list(metadata.get('harness_gaps') or [])
    for key, outcome in results.items():
        if outcome in ('fail', 'unverified:code'):
            findings.append(f'F{len(findings) + 1}|HIGH|-|{key} {outcome}')
        elif outcome == 'unverified:harness':
            harness.append(f'{key}: no test or probe hook')
        elif outcome == 'unverified:environment':
            gaps.setdefault(key, 'environment')
            metadata['environment_blocked'] = True
    metadata.update(findings=normalize_findings(findings, changes_required=True), environment_gaps=gaps, harness_gaps=harness, legacy_results=results)


def normalize_handoff(task, run, expected_stage):
    kind = expected_stage['kind']
    def invalid(reason):
        return StageResult(False, reason, kind, run.get('id') if run else None, {})
    if not run or task.get('status') != 'done' or expected_stage.get('active_run_id', task.get('current_run_id')) != run.get('id'):
        return invalid('Missing or stale completed worker run')
    if run.get('task_id') != task.get('id') or run.get('profile') != expected_stage['profile'] or not run.get('claim_lock') or run.get('outcome') != 'completed':
        return invalid('Worker ownership evidence is missing')
    metadata = run.get('metadata') or {}
    if isinstance(metadata,str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return invalid('Malformed handoff metadata')
    if not isinstance(metadata,dict):
        return invalid('Malformed handoff metadata')
    metadata = dict(metadata)
    metadata['source_profile'] = expected_stage['profile']
    required = dict(contract='factory-worker/v2',workflow_contract='factory-workflow/v1',root=expected_stage['root_id'],stage_key=expected_stage['stage_key'],cycle=expected_stage['cycle']+1)
    wrong = [k for k,v in required.items() if metadata.get(k) != v]
    if wrong:
        # Name each wrong field and its required value. Told only "mismatch", a worker may resend the same identity (snake hud-layout,
        # 2026-12-08: a second-round reviewer reported cycle 1 on a card headed CYCLE 2).
        return invalid('Workflow handoff identity or contract mismatch: ' + '; '.join(
            'metadata.%s must be %s, not %s' % (k, json.dumps(required[k]), json.dumps(metadata.get(k), default=str)[:80]) for k in wrong)
            + (" (metadata.cycle is the CYCLE in this card's header)" if 'cycle' in wrong else ''))
    verdict = metadata.get('verdict')
    if verdict not in VERDICTS[kind]:
        return invalid('Unsupported stage verdict')
    # The metadata is the record. The summary is prose for humans; its first line is not compared with anything.
    if verdict == 'BLOCKED':
        return StageResult(True, '', kind, run['id'], metadata)
    if kind != 'prepare' and not re.fullmatch('[a-f0-9]{12}', str(metadata.get('manifest_sha12',''))):
        return invalid('Missing code manifest digest: writers rebuild the manifest with fw.py manifest and report its sha12; readers report the manifest they reviewed')
    # Retired fields from before acceptance criteria were removed are accepted and ignored.
    for retired in ('ac_ids','ac_ids_reported','style_acs'):
        metadata.pop(retired, None)
    artifacts = metadata.get('artifacts')
    if artifacts is None and kind != 'prepare':
        artifacts = metadata['artifacts'] = []
    if not isinstance(artifacts,list) or any(not isinstance(p,str) or not p.startswith('/') for p in artifacts):
        return invalid('artifacts must be a list of absolute paths of files attached with kanban_complete')
    if kind == 'prepare' and not artifacts:
        return invalid('A planning stage must attach the plan it wrote (kanban_complete artifacts)')
    retained = expected_stage.get('retained_artifacts')
    if retained is not None and any(path not in retained for path in artifacts):
        if kind not in ('implement', 'repair'):
            return invalid('Artifact is not a retained completion attachment: list only files you attached in this run')
        # A writer works in PROJECT_DIR, a workspace the kanban keeps no attachments from, and no gate reads a writer's artifacts: its evidence is
        # its metadata and the project files its readers check. A file it lists anyway is noted, never a reason to redo the stage (snake,
        # 2026-12-08: the game-shell fixer and the integration artist each cost a retry run for listing a report they wrote in the project).
        metadata['unretained_artifacts'] = [p for p in artifacts if p not in retained][:20]
        artifacts = metadata['artifacts'] = [p for p in artifacts if p in retained]
    raw = metadata.get('findings') or []
    if not isinstance(raw,list):
        raw = [raw]
    if kind in ('implement','repair'):
        # A writer's own findings are notes, not what the gate decides on (readers' findings are).
        metadata['findings'] = normalize_findings(raw)[:15]
        if len(raw) > 15:
            metadata['writer_notes'] = [str(f)[:300] for f in raw[15:]][:30]
    else:
        findings = normalize_findings(raw, changes_required=verdict in ('CHANGES_REQUIRED','FAIL'))
        # More than 15 is not a malformed handoff: the extra ones count as truncated (they stay in the retained report).
        if len(findings) > 15:
            extra = len(findings) - 15
            findings = sorted(findings, key=lambda f: SEVERITIES.index(f.split('|',2)[1]))[:15]
            metadata['findings_truncated'] = int(metadata.get('findings_truncated') or 0) + extra
        metadata['findings'] = findings
    classes = metadata.get('finding_classes')
    if classes is not None and (not isinstance(classes, dict) or any(not isinstance(k, str) or v not in ('correction', 'architectural') for k, v in classes.items())):
        return invalid('Invalid finding classes')
    truncated = metadata.get('findings_truncated',0)
    if type(truncated) is not int or truncated<0:
        return invalid('Invalid truncated finding count')
    checks = metadata.get('failed_checks',[])
    if not isinstance(checks,list):
        return invalid('Invalid failed check evidence')
    normalized_checks=[]
    for check in checks:
        if isinstance(check,str) and check.strip():
            normalized_checks.append(dict(cmd=check,preexisting=check.strip().lower().startswith('preexisting:')))
        elif isinstance(check,dict) and isinstance(check.get('cmd',check.get('command')),str) and type(check.get('preexisting',False)) is bool:
            normalized_checks.append({**check,'cmd':check.get('cmd',check.get('command')),'preexisting':check.get('preexisting',False)})
        else:
            return invalid('Invalid failed check evidence')
    metadata['failed_checks'] = normalized_checks
    failed_count=metadata.get('checks_failed',len(normalized_checks))
    if type(failed_count) is not int or failed_count<0:
        return invalid('Invalid failed check count')
    metadata['checks_failed']=failed_count
    if kind == 'verify':
        legacy_results(metadata)
    incident_problem = validate_tool_incidents(metadata)
    if incident_problem:
        return invalid(incident_problem)
    try:
        if 'spec_conflicts' in metadata:
            metadata['spec_conflicts'] = validate_spec_conflicts(metadata)
    except ConfigurationError as error:
        return invalid(str(error))
    if kind == 'verify':
        archive_pattern = r'src-' + re.escape(metadata['manifest_sha12']) + r'(?:_[0-9]+)?\.tgz'
        archives = [path for path in metadata['artifacts'] if re.fullmatch(archive_pattern,PurePath(path).name)]
        attached = metadata.get('snapshot_attached',True)
        if type(attached) is not bool or (attached and len(archives)!=1) or (not attached and archives):
            return invalid('Missing or ambiguous retained manifest snapshot: attach exactly one src-<manifest sha12>.tgz from fw.py snapshot, or set snapshot_attached false')
        metadata['snapshot'] = archives[0] if attached else None
        metadata['snapshot_attached'] = attached
        commands = metadata.get('publish_commands') or []
        metadata['publish_commands'] = [c for c in (commands if isinstance(commands,list) else [commands]) if isinstance(c,str) and c.strip()]
        gaps = metadata.get('environment_gaps') or {}
        if isinstance(gaps,list):
            gaps = {str(g): 'environment' for g in gaps}
        if not isinstance(gaps,dict):
            return invalid('environment_gaps must map what could not be checked to the missing environment')
        metadata['environment_gaps'] = {str(k): str(v) for k,v in gaps.items()}
        harness = metadata.get('harness_gaps') or []
        metadata['harness_gaps'] = [str(h) for h in (harness if isinstance(harness,list) else [harness]) if str(h).strip()]
        metadata['environment_blocked'] = bool(metadata.get('environment_blocked'))
        if metadata.get('release_audit') not in ('PASS','FAIL'):
            metadata['release_audit'] = 'PASS' if verdict == 'PASS' else 'FAIL'
    return StageResult(True, '', kind, run['id'], metadata)

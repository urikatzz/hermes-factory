"""Pure policy for same-manifest review, bounded repairs and human escalation."""
from dataclasses import dataclass

from .findings import BLOCKING, file_of, is_blocking, severity as parsed_severity
from .finding_rulings import dismissed_entry, fingerprint, ruling_for
from .project_decisions import waiver_for
from .tool_incidents import tool_blockers


@dataclass(frozen=True)
class GateDecision:
    decision: str
    reason: str
    blocking: tuple = ()
    waived: tuple = ()


VISUAL_ASSET_SUFFIXES = ('.png', '.jpg', '.jpeg', '.webp', '.tga', '.psd', '.exr', '.bmp', '.gif')


def evaluate_cycle(writer, readers, previous_cycle, max_repairs, repairs_used, context):
    if not writer.valid:
        return GateDecision('human_review',writer.reason)
    if writer.metadata['verdict']=='BLOCKED':
        return GateDecision('blocked',str(writer.metadata.get('blocked_reason','Writer blocked')))
    if not readers:
        return GateDecision('wait','Waiting for selected reviewers and verifier')
    blocking, waived = [], []
    for reader in readers:
        if not reader.valid:
            return GateDecision('human_review',reader.reason)
        data = reader.metadata
        reader_start=len(blocking)
        if data['manifest_sha12'] != writer.metadata['manifest_sha12']:
            return GateDecision('human_review','Review manifest does not match the writer')
        blockers=tool_blockers(data)
        if blockers:
            return GateDecision('human_review','Required tools or security checks could not run: '+'; '.join(blockers))
        if reader.kind=='verify':
            unity_waived=False
            if data.get('environment_blocked'):
                gaps=data.get('environment_gaps') or {}
                if context.get('unity_ci') and gaps and all(v=='unity_editor' for v in gaps.values()):
                    waived.extend(k+': pending repo CI (Unity)' for k in gaps);unity_waived=True
                else:
                    return GateDecision('human_review','Verification needs an unavailable environment: '+(', '.join(f'{k} ({v})' for k,v in gaps.items()) or 'not stated'))
            verifier_items=len(blocking)
            gaps=['harness: '+gap for gap in data.get('harness_gaps') or []]
            if data['release_audit']=='FAIL' or data['verdict']=='FAIL':
                blocking.extend(gaps)
            else:
                # The verifier passed the work: a hook it suggests is advice for the project, not a defect, and no repair can stop a verifier
                # suggesting one (snake render-board, 2026-12-08: three PASS verdicts, two repairs, then parked). A hook the work cannot be
                # judged without fails the verdict instead.
                waived.extend(gap+' (advisory: the verifier passed the work)' for gap in gaps)
            failed_checks=data.get('failed_checks',[])
            if failed_checks or data.get('checks_failed',0):
                blocking.append('Verifier checks failed')
            if any(check['preexisting'] or check.get('fix_available') is False for check in failed_checks):
                return GateDecision('human_review','A required failed check is preexisting or has no available fix',tuple(blocking),tuple(waived))
            if data['release_audit']=='FAIL' or data['verdict']=='FAIL':
                findings_block=any(is_blocking(f) for f in data.get('findings',[]))
                if not findings_block and len(blocking)==verifier_items and not unity_waived:
                    # A failed verification with no stated reason still fails; the verifier's report says why.
                    blocking.append('Verifier or release audit failed')
        # BLOCKER and HIGH always block. A reader that asks for changes (CHANGES_REQUIRED) also means its MEDIUM findings; waivers and rulings still apply.
        changes=data.get('verdict')=='CHANGES_REQUIRED'
        for finding in data.get('findings',[]):
            finding=data['source_profile']+':'+finding
            severity=parsed_severity(finding)
            path=(file_of(finding) or '').lower()
            if (context.get('visual_final_only') and severity=='MEDIUM' and data['source_profile']!='art-reviewer' and path.endswith(VISUAL_ASSET_SUFFIXES)):
                # How an image asset looks is judged once, by the final art review of the complete game, never by another reviewer and never per asset.
                waived.append(finding+': non-blocking, visual quality of an asset is judged only by the final art review')
            elif severity in BLOCKING or (changes and severity=='MEDIUM'):
                ruling=ruling_for(finding,context.get('task_id'),context.get('rulings'))
                waiver=None if ruling else waiver_for(finding,context.get('waivers'))
                if ruling:
                    # A human already ruled on this finding (matched by fingerprint and claim, not by the reviewer's F-number or wording)
                    # and the files it judged are unchanged: it does not block and does not spend repair budget. Its text is kept.
                    waived.append(dismissed_entry(finding,ruling,fingerprint(finding,context.get('task_id'))))
                elif waiver:
                    # A scoped human waiver: the finding keeps its original text and is never counted as passed.
                    waived.append(f"{finding}: waived by human decision {waiver['id']}: {waiver['reason']}")
                else:
                    blocking.append(finding)
            else:
                waived.append(finding+': non-blocking finding retained')
        if data.get('findings_truncated',0)>0:
            blocking.append('Review remaining findings in retained report')
        if changes and not any(parsed_severity(f) in ('BLOCKER','HIGH','MEDIUM') for f in data.get('findings',[])):
            # Changes requested with no finding to act on: the retained report is the reason. A repair reads it; no human is needed for a format slip.
            blocking.append(data['source_profile']+': changes requested; the reasons are in its retained report')
        if (data.get('preexisting') or data.get('fix_available') is False) and len(blocking)>reader_start:
            return GateDecision('human_review','Blocking evidence is preexisting or has no available fix',tuple(blocking))
    if not any(reader.kind=='verify' for reader in readers):
        return GateDecision('human_review','Independent verifier evidence is missing')
    if not blocking:
        return GateDecision('pass','All selected checks passed',(),tuple(waived))
    previous = set((previous_cycle or {}).get('blocking',[]))
    rejected = writer.metadata.get('rejected_findings',[])
    for finding in blocking:
        if finding in previous and any(str(item).split('|',1)[0] in (finding.split('|',1)[0],finding.split('|',1)[0].split(':',1)[-1]) for item in rejected):
            return GateDecision('human_review','Rejected blocking finding recurred',tuple(blocking),tuple(waived))
    if repairs_used>=max_repairs:
        return GateDecision('human_review','Captured repair limit reached',tuple(blocking),tuple(waived))
    return GateDecision('repair','Repair required',tuple(blocking),tuple(waived))

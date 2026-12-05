"""Separate tool incidents from verification blockers.

A worker may hit the safety guard or a missing tool while doing otherwise sound work. That is an *incident* to record,
not by itself a blocked task. The controller blocks only when a required tool stayed unavailable (or when an unresolved
incident affects what the stage had to establish). Rejected commands are always kept in the evidence; nothing is hidden.

Structured evidence, one entry per refused or unavailable command, in metadata ``tool_incidents``::

    {"command": "rm -rf scratch", "reason": "safety_guard", "required": false, "resolved": true,
     "alternative": "fw.py clean", "affects": "optional: what it kept the stage from checking"}

Results without ``tool_incidents`` keep the legacy rule: any non-empty ``blocked_tools`` blocks.
When both are present each ``blocked_tools`` command must appear in ``tool_incidents``, so a real blocker cannot be
dropped from the structured view.
"""


def _command(entry):
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        value = entry.get('cmd', entry.get('command'))
        return value if isinstance(value, str) else None
    return None


def _same_command(a, b):
    """Workers paraphrase a command (a prefix such as `python3`, a shortened argument list); containment either way is the same command."""
    a, b = ' '.join(a.split()), ' '.join(b.split())
    return bool(a) and bool(b) and (a in b or b in a)


def validate_tool_incidents(metadata):
    """Return a reason when incident evidence is malformed, else None."""
    if 'tool_incidents' not in metadata:
        return None
    legacy = metadata.get('blocked_tools', [])
    if not isinstance(legacy, list):
        return 'Invalid blocked tool evidence'
    incidents = metadata['tool_incidents']
    if not isinstance(incidents, list):
        return 'Invalid tool incident evidence'
    commands = set()
    for item in incidents:
        if not isinstance(item, dict):
            return 'Invalid tool incident evidence'
        command, reason, alternative = item.get('command'), item.get('reason'), item.get('alternative')
        if not isinstance(command, str) or not command.strip() or not isinstance(reason, str) or not reason.strip():
            return 'Invalid tool incident evidence: command and reason are required'
        if type(item.get('required')) is not bool or type(item.get('resolved')) is not bool:
            return 'Invalid tool incident evidence: required and resolved must be booleans'
        if not isinstance(alternative, str):
            return 'Invalid tool incident evidence: alternative must be text (empty when none)'
        if item['resolved'] and not alternative.strip():
            return 'Invalid tool incident evidence: a resolved incident must name the alternative that worked'
        commands.add(command.strip())
    for entry in legacy:
        command = _command(entry)
        if command is None or not any(_same_command(command, known) for known in commands):
            return 'Blocked tool is not accounted for in tool_incidents'
    return None


def tool_blockers(metadata):
    """Descriptions of what still blocks the stage; empty means execution may continue."""
    if 'tool_incidents' not in metadata:
        legacy = metadata.get('blocked_tools') or []
        return [f'blocked tool: {_command(e) or e}' for e in (legacy if isinstance(legacy, list) else [legacy])]
    blockers = []
    for item in metadata['tool_incidents']:
        if item['resolved']:
            continue
        if item['required']:
            affects = item.get('affects') or item.get('affected_criteria')   # affected_criteria: older handoffs
            scope = (', '.join(map(str, affects)) if isinstance(affects, list) else str(affects or '')) or 'a required step'
            blockers.append(f"unresolved tool incident: {item['command']} ({item['reason']}) affects {scope}")
    return blockers

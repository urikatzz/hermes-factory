"""One reading of a review finding, shared by the gate, routing, waivers, rulings and constraints.

A finding is a short line ``F<n>|<SEVERITY>|<file[:line]>|<problem>``, optionally prefixed by the reporting profile
(``code-reviewer:F2|HIGH|src/a.py:10|...``). Findings recorded before acceptance criteria were removed carry an extra
field (``F2|HIGH|AC3|src/a.py|...``); they are read the same way, the old field is ignored.

Format is never a reason to reject work: ``normalize`` turns whatever a worker wrote into the canonical line, keeping its
text, so a finding is judged on what it says.
"""
import re

SEVERITIES = ('BLOCKER', 'HIGH', 'MEDIUM', 'LOW', 'NIT')
BLOCKING = ('BLOCKER', 'HIGH')
_SOURCE = re.compile(r'([a-z]+(?:-[a-z]+)*):(?=F[0-9]+\|)')
_LEGACY_FIELD = re.compile(r'(?:AC[0-9A-Za-z-]*|-)?')


def parse(finding):
    """dict(source, id, severity, path, text) or None when the line has no recognisable severity."""
    if not isinstance(finding, str):
        return None
    source = None
    match = _SOURCE.match(finding)
    body = finding
    if match:
        source, body = match.group(1), finding[match.end():]
    parts = body.split('|')
    if len(parts) < 3 or parts[1].strip().upper() not in SEVERITIES:
        return None
    rest = parts[2:]
    if len(rest) >= 3 and _LEGACY_FIELD.fullmatch(rest[0].strip()):
        rest = rest[1:]   # the retired criterion field of an older finding
    path = rest[0].strip() if len(rest) >= 2 else '-'
    text = '|'.join(rest[1:]).strip() if len(rest) >= 2 else rest[0].strip()
    return dict(source=source, id=parts[0].strip(), severity=parts[1].strip().upper(), path=path or '-', text=text)


def severity(finding):
    parsed = parse(finding)
    return parsed['severity'] if parsed else None


def is_blocking(finding):
    return severity(finding) in BLOCKING


def file_of(finding):
    """The file a finding cites (without line or region), or None."""
    parsed = parse(finding)
    if not parsed:
        return None
    path = parsed['path'].split(':', 1)[0].strip()
    return path if path and path != '-' else None


def path_field(finding):
    """The whole path field (may hold a region and several files separated by ';')."""
    parsed = parse(finding)
    return parsed['path'] if parsed else ''


def canonical(parsed):
    return f"{parsed['id']}|{parsed['severity']}|{parsed['path']}|{parsed['text']}"


def normalize(items, *, changes_required=False):
    """Canonical finding lines from whatever a worker reported. A line without a severity keeps its text and is HIGH when the reader asked
    for changes (it is the reason the reader gave), else MEDIUM (recorded, not blocking). Numbering is filled in where missing."""
    result = []
    for index, item in enumerate(items or [], 1):
        if isinstance(item, dict):
            sev = str(item.get('severity', '')).upper()
            parsed = dict(id=str(item.get('id') or f'F{index}'), severity=sev if sev in SEVERITIES else ('HIGH' if changes_required else 'MEDIUM'),
                          path=str(item.get('path') or item.get('file') or '-'), text=str(item.get('text') or item.get('problem') or item.get('finding') or '').strip())
        else:
            parsed = parse(item)
            if parsed is None:
                text = str(item).strip()
                if not text:
                    continue
                parsed = dict(id=f'F{index}', severity='HIGH' if changes_required else 'MEDIUM', path='-', text=text)
        if not re.fullmatch(r'F[0-9]+', parsed['id']):
            parsed['id'] = f'F{index}'
        parsed['text'] = parsed['text'].replace('\n', ' ')[:1000] or '(no description)'
        result.append(canonical(parsed))
    return result

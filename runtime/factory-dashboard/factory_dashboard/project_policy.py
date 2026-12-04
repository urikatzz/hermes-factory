"""Pure project planning, reviewer selection and specialist repair policy."""
import re
from .model_policy import ConfigurationError
from .project_decisions import validate_preserve

V2_PROFILES = (
    'factory-orchestrator', 'architect', 'developer', 'fixer',
    'art-director', 'artist', 'art-reviewer',
    'audio-director', 'sound-designer',
    'code-reviewer', 'security-reviewer', 'ui-ux-reviewer',
    'verifier', 'factory-retro',
)
DOMAINS = ('art', 'audio', 'ui', 'ux')
# Architect reruns caused by plan-review findings, declared plan defects or exhausted task repairs.
MAX_REPLANS = 2
REPAIR_OWNERS = {'developer': 'fixer', 'artist': 'artist', 'sound-designer': 'sound-designer'}
# Reviewers whose discipline a specialist repair changes. Audio has no specialist reviewer: code reviewers read its recipes.
REPAIR_REVIEWERS = {'fixer': ('code-reviewer', 'security-reviewer', 'qa-tester'),
                    'artist': ('art-reviewer',), 'sound-designer': ('code-reviewer',)}
# The one code reviewer. Its model is whatever the operator sets on this profile; the id stays for existing profiles and runs.
CODE_REVIEWER = 'code-reviewer'


def validate_scope(scope):
    if not isinstance(scope, dict) or set(scope) != set(DOMAINS) or any(type(v) is not bool for v in scope.values()):
        raise ConfigurationError('Scope requires art, audio, ui and ux booleans')
    return dict(scope)


def planning_profiles(scope):
    scope = validate_scope(scope)
    return [*(['art-director'] if scope['art'] else []),
            *(['audio-director'] if scope['audio'] else []), 'architect']


def review_profiles(needs):
    """The one code reviewer and the security reviewer on every task, plus the specialists the task needs."""
    validate_scope(needs)
    profiles = [CODE_REVIEWER, 'security-reviewer']
    # One UI/UX reviewer (profile id ui-ux-reviewer) covers both the ui and the ux need.
    profiles += [*(['ui-ux-reviewer'] if needs['ui'] or needs['ux'] else []), *(['art-reviewer'] if needs['art'] else [])]
    return list(dict.fromkeys(profiles))


def unity_project(project_dir):
    """True when PROJECT_DIR, or a folder one level below it, is a Unity project (has ProjectSettings/ProjectVersion.txt)."""
    from pathlib import Path
    if not project_dir:
        return False
    root = Path(project_dir)
    try:
        return (root / 'ProjectSettings' / 'ProjectVersion.txt').is_file() or any(
            (child / 'ProjectSettings' / 'ProjectVersion.txt').is_file() for child in root.iterdir() if child.is_dir() and not child.name.startswith('.'))
    except OSError:
        return False


def blocking_findings(findings):
    result = []
    for finding in findings:
        _, severity, ac, _, _ = finding.split('|', 4)
        if severity in ('BLOCKER', 'HIGH') or (severity == 'MEDIUM' and ac != '-'):
            result.append(finding)
    return result


def finding_ac(finding):
    """Acceptance ID of a gate finding: 'AC1: fail' or 'profile:F1|HIGH|AC1|path|text'."""
    parts = finding.split('|', 4)
    value = parts[2] if len(parts) == 5 else finding.split(':', 1)[0]
    return value if re.fullmatch(r'AC(?:[0-9]+|-GATE)', value) else None


def scope_additions(value, scope):
    """Domains the architect found necessary after the orchestrator left them out. Widening only."""
    if value in (None, []):
        return []
    if not isinstance(value, list) or len(set(value)) != len(value) or any(d not in DOMAINS or scope[d] for d in value):
        raise ConfigurationError('scope_additions must list missing art, audio, ui or ux domains')
    return list(value)


def rereview_profiles(panel, findings, repairs):
    """After a repair: reviewers who raised blocking findings plus those covering the repaired discipline."""
    wanted = {f.split(':', 1)[0] for f in findings if re.match(r'[a-z]+(?:-[a-z]+)*-reviewer:F[0-9]+\|', f)}
    for profile in repairs:
        wanted.update(REPAIR_REVIEWERS[profile])
    return [p for p in panel if p in wanted]


def validate_plan(document, scope, project_ac_ids):
    validate_scope(scope)
    if not isinstance(document, dict) or 'tasks' not in document:
        raise ConfigurationError('Project plan must contain a tasks list')  # extra informational top-level keys are ignored
    tasks = document['tasks']
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 40:
        raise ConfigurationError('Project plan requires 1 to 40 small tasks')
    by_id = {}
    covered = set()
    errors = []
    for task in tasks:
        try:
            if not isinstance(task, dict) or set(task) - {'risk', 'preserve', 'visual'} != {'id', 'title', 'owner', 'dependencies', 'acceptance', 'needs'}:
                raise ConfigurationError('Invalid task fields')
            if 'preserve' in task:
                task['preserve'] = validate_preserve(task['preserve'])
            if task.get('risk', 'normal') not in ('normal', 'high'):
                raise ConfigurationError('Task risk must be normal or high')
            key = task['id']
            if not isinstance(key, str) or not re.fullmatch('[a-z][a-z0-9-]{0,23}', key) or key == 'integration' or key in by_id:
                raise ConfigurationError('Invalid or duplicate task ID')
            if isinstance(task['title'], str) and len(task['title']) > 200:
                task['title'] = task['title'][:197].rstrip() + '...'  # over-long titles are trimmed, not fatal
            if not isinstance(task['title'], str) or not task['title'].strip() or len(task['title']) > 200:
                raise ConfigurationError('Invalid task title')
            if task['owner'] not in ('developer', 'artist', 'sound-designer'):
                raise ConfigurationError('Invalid task owner')
            needs = validate_scope(task['needs'])
            if any(needs[d] and not scope[d] for d in DOMAINS):
                raise ConfigurationError('Task expands the captured project scope')
            for owner, domain in [('artist', 'art'), ('sound-designer', 'audio')]:
                if task['owner'] == owner and not needs[domain]:
                    raise ConfigurationError('Asset task must declare its specialist domain')
            ac = task['acceptance']
            if not isinstance(ac, dict) or not ac or any(not isinstance(k, str) or not re.fullmatch(r'AC(?:[0-9]+|-GATE)', k)
                    or not isinstance(v, str) or not v.strip() for k, v in ac.items()):
                raise ConfigurationError('Task requires numbered acceptance criteria (keys AC1, AC2.., each a non-empty string)')
            covered.update(ac)
            deps = task['dependencies']
            if not isinstance(deps, list) or any(not isinstance(d, str) for d in deps) or len(deps) != len(set(deps)):
                raise ConfigurationError('Invalid task dependencies')
            by_id[key] = task
        except ConfigurationError as error:
            label = task.get('id') if isinstance(task, dict) and isinstance(task.get('id'), str) else 'task #' + str(tasks.index(task) + 1)
            errors.append(f'{label}: {error}')
    if errors:
        raise ConfigurationError('; '.join(errors))
    # Advisory checks (every project AC covered, criterion length, ACs inside the architecture plan) are not enforced:
    # the architect skill teaches them and the final integration cycle runs over every project AC.
    ordered, visiting, ancestors = [], set(), {}

    def visit(key):
        if key in visiting:
            raise ConfigurationError('Task dependency cycle')
        if key in ancestors:
            return ancestors[key]
        if key not in by_id:
            raise ConfigurationError('Unknown task dependency')
        visiting.add(key)
        inherited = set()
        for dep in by_id[key]['dependencies']:
            inherited.update(visit(dep))
            inherited.add(dep)
        visiting.remove(key)
        ancestors[key] = inherited
        ordered.append(by_id[key])
        return inherited

    for key in by_id:
        visit(key)
    for task in ordered:
        if task['owner'] == 'developer':
            for domain, owner in [('art', 'artist'), ('audio', 'sound-designer')]:
                # Only when the plan produces assets of this kind: an art director may legitimately plan integration of
                # existing assets with no new production, and plan review judges coverage against the director plans.
                produced = any(t['owner'] == owner for t in ordered)
                if produced and task['needs'][domain] and not any(by_id[d]['owner'] == owner for d in ancestors[task['id']]):
                    raise ConfigurationError('Code integration must depend on the required asset producer')
    return ordered


def uncovered_acs(tasks, project_ac_ids):
    """Project acceptance IDs that no task states, in plan order."""
    stated = {ac for task in tasks for ac in task['acceptance']}
    return [ac for ac in project_ac_ids if ac not in stated]


def describe_acs(plan_text, acs, limit=600):
    """The first PLAN.md line that defines each acceptance ID ("AC3: ...", "- **AC3** ...", "| AC3 | ..."), so integration work states what to build."""
    found = {}
    for ac in acs:
        pattern = re.compile(r'^[\s#>*|-]*\**' + re.escape(ac) + r'\b\**\s*[:.|)-]*\s*(.+)$', re.M)
        match = pattern.search(plan_text or '')
        if match and match.group(1).strip():
            found[ac] = match.group(1).strip()[:limit]
    return found


CODE_SUFFIXES = ('.cs', '.py', '.js', '.mjs', '.ts', '.tsx', '.jsx', '.go', '.rs', '.java', '.kt', '.swift', '.c', '.cc', '.cpp', '.h', '.hpp',
                 '.gd', '.lua', '.shader', '.hlsl', '.asmdef', '.yaml', '.yml', '.sh')


def _is_code_file(finding):
    parts = finding.split('|', 4)
    path = parts[3].strip().split(':', 1)[0].lower() if len(parts) == 5 else ''
    return path.endswith(CODE_SUFFIXES)


def declared_domains(value):
    """The repair domains a reader declared: a list of names, or a mapping of name to findings where an empty entry declares nothing."""
    if isinstance(value, dict):
        return [d for d, items in value.items() if items]
    return list(value) if isinstance(value, (list, tuple)) else []


def route_findings(findings, owner, repair_domains=(), ac_owners=None):
    """Map each repair profile to only the blocking findings it must fix, in repair order.

    Routing follows who can act on the finding: an art-reviewer finding about an asset goes to the artist but one about a code file
    goes to the code fixer; every other reviewer's finding goes to the fixer; verifier and gate findings go to the declared repair
    domains, the owners of the failing acceptance criteria (integration) or the task owner. Only a repair domain that a reader
    declared explicitly, with no finding of its own, falls back to seeing all findings.
    ac_owners (final integration) maps an acceptance ID to the owners of the tasks that produced it."""
    fallback = REPAIR_OWNERS.get(owner, 'fixer')
    routes, unattributed = {}, []
    for domain in repair_domains:
        if domain not in ('code', 'art', 'audio'):
            raise ConfigurationError('Unsupported repair domain')
        routes.setdefault({'code': 'fixer', 'art': 'artist', 'audio': 'sound-designer'}[domain], [])
    for finding in findings:
        source = finding.split(':', 1)[0]
        if source == 'art-reviewer':
            routes.setdefault('fixer' if _is_code_file(finding) else 'artist', []).append(finding)
        elif re.match(r'[a-z]+(?:-[a-z]+)*-reviewer:F[0-9]+\|', finding):
            routes.setdefault('fixer', []).append(finding)
        elif repair_domains:
            unattributed.append(finding)
        else:
            owners = (ac_owners or {}).get(finding_ac(finding))
            for profile in ([REPAIR_OWNERS[o] for o in owners] if owners else [fallback]):
                routes.setdefault(profile, []).append(finding)
    for domain in repair_domains:
        routes[{'code': 'fixer', 'art': 'artist', 'audio': 'sound-designer'}[domain]].extend(unattributed)
    if not routes:
        routes[fallback] = []
    routes = {p: f or list(findings) for p, f in routes.items()}  # an explicitly declared domain with no finding of its own sees them all
    ordered = [p for p in ('artist', 'sound-designer', 'fixer') if p in routes]
    if len(ordered) > 1 and 'fixer' not in ordered:
        ordered.append('fixer')
        routes['fixer'] = list(findings)
    return {p: list(dict.fromkeys(routes[p])) for p in ordered}


def repair_profiles(findings, owner, repair_domains=(), ac_owners=None):
    """Repair profiles in repair order (see route_findings)."""
    return list(route_findings(findings, owner, repair_domains, ac_owners))


# Repair budgets. A product repair answers a genuine defect in the work and consumes the captured repair budget. A repair that answers only
# a verification-harness failure is an orchestration recovery: it has its own, smaller, bounded budget so that infrastructure trouble
# can never use up the product budget. Both are recorded on the task so every charge is auditable.
MAX_ORCHESTRATION_RECOVERIES = 2
_HARNESS_ONLY = re.compile(r'AC(?:[0-9]+|-GATE): unverified:harness')
_VERDICT_MARKER = ('Verifier or release audit failed',)


def repair_origin(blocking):
    """'orchestration' when every blocking item is a harness-unverified criterion (or the verdict marker that follows from it), else 'product'.
    A failed check, a failed criterion or any reviewer or verifier finding is a product defect."""
    meaningful = [item for item in blocking if item not in _VERDICT_MARKER]
    if meaningful and all(_HARNESS_ONLY.fullmatch(item) for item in meaningful):
        return 'orchestration'
    return 'product'


def budget_used(work):
    """(product repairs charged, orchestration recoveries charged). A task recorded before charges existed counts each cycle as product."""
    charges = work.get('charges')
    if charges is None:
        return work.get('cycle', 0), 0
    return sum(c['kind'] == 'product' for c in charges), sum(c['kind'] == 'orchestration' for c in charges)


# Plan correction: a localized wording, metadata or consistency defect in an approved plan is fixed in place, off the architectural replan
# budget, and may never change the architecture or the acceptance criteria.
MAX_PLAN_CORRECTIONS = 2
_TASK_ARCHITECTURE = ('id', 'title', 'owner', 'dependencies', 'acceptance', 'needs', 'risk')
_HASH_TOKEN = re.compile(r'\b[0-9a-f]{8,64}\b')


def finding_id(finding):
    """'code-reviewer:F2|MEDIUM|...' or 'F2|MEDIUM|...' -> 'F2'."""
    head = finding.split('|', 1)[0]
    return head.split(':', 1)[-1].strip()


def plan_architecture_diff(old_tasks, new_tasks):
    """Task ids whose architecture changed between two plans (added, removed, or any field except ``preserve``). Empty means the correction
    stayed within wording, metadata and constraints."""
    old, new = {t['id']: t for t in old_tasks}, {t['id']: t for t in new_tasks}
    changed = sorted(set(old) ^ set(new))
    for key in set(old) & set(new):
        if any(old[key].get(f, 'normal' if f == 'risk' else None) != new[key].get(f, 'normal' if f == 'risk' else None) for f in _TASK_ARCHITECTURE):
            changed.append(key)
    return sorted(changed)


def missing_baseline_tokens(old_text, new_text):
    """Hash-like integrity baselines present in the original plan text but absent from the corrected one: baselines are kept, never replaced."""
    return sorted(set(_HASH_TOKEN.findall(old_text)) - set(_HASH_TOKEN.findall(new_text)))

"""Autonomous recovery: what the Factory does itself when a project stage stops, before a human is asked.

Every stop the project controller raises used to end in a human decision. Most of them are not decisions at all: a worker crashed, a
cheap model kept returning a malformed handoff, a repair budget ran out one cycle early, a verifier claimed a tool was missing. This
module classifies each stop by the controller's own reason, chooses a bounded recovery from a fixed playbook and returns it; the
controller applies it through the same audited decision path a human resume uses (``ProjectController._apply_recovery``).

Execution priority (cheapest that can work first)
    1. deterministic action  retry a crashed stage, wait for a provider rate limit, probe a "missing" tool, step a model back down
    2. model escalation      run the failing stage again on the next rung of the model ladder (model_ladder.py), with a grant
    3. AI resolution         a strong model diagnoses the stop and picks one decision from a closed menu; code validates and applies it
    4. human                 creative direction, approvals, missing hardware/software, or every bounded attempt above spent

Bounds (never an infinite loop)
    Each stop has a signature (category + stage or task). A signature gets a fixed number of attempts per category; the same signature
    after its attempts goes to the next level, and finally to a human. A project also has an overall cap of autonomous actions and of AI
    resolutions per epoch; a human resume starts a new epoch (new information), within a hard cap for the whole run.

Honesty
    Nothing here marks work complete, skips a stage, weakens a check or edits evidence. Recovery only re-runs stages, grants bounded
    budgets, raises the model, or applies a validated decision that is recorded with its reason. Every action is kept in
    ``project['supervisor']['actions']`` and emitted as an event, and the dashboard shows it.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time

LIMIT = re.compile(r'rate.?limit|HTTP 429|usage limit|too many requests|overloaded|quota', re.I)
REJECTED = re.compile(r"rejected this profile's credential or model|terminal provider error|exit 78|invalid api key|authentication", re.I)



def deployed_version(home=None):
    """Which Factory deploy is installed (runtime/deploy_factory.py writes state/factory/deployed.json), or None."""
    from .project_references import hermes_root
    path = Path(home or hermes_root(os.environ, Path.home() / '.hermes')) / 'state' / 'factory' / 'deployed.json'
    try:
        found = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return str(found.get('version') or '') or None if isinstance(found, dict) else None


# The deploy this controller was loaded from (read once, when the gateway starts). A stop that was a Factory defect or a failure outside the
# work is tried once more after each new deploy, because a Factory fix is new information. Stops that need a person are never retried this way.
FACTORY_DEPLOY = deployed_version()
RETRY_AFTER_DEPLOY = ('controller', 'infrastructure', 'environment', 'configuration')

MAX_ACTIONS_PER_EPOCH = 20
MAX_RESOLUTIONS_PER_EPOCH = 4
MAX_ACTIONS_TOTAL = 80
SUPERVISOR_STAGE_RETRIES = 3          # per stage and cycle, separate from the human's own MAX_STAGE_RETRIES
ACTION_LOG_LIMIT = 200

# attempts per signature before the next level takes over
ATTEMPTS = {'infrastructure': 2, 'environment': 1, 'worker_quality': 2, 'plan_validation': 2, 'repair_limit': 2, 'judgment': 1,
            'rate_limit': 24, 'configuration': 1, 'controller': 1}   # controller: only after a new Factory deploy (FACTORY_DEPLOY)   # a provider limit can last hours: 24 retries at least ten minutes apart
# where a category goes when its own attempts are spent (None: a human)
FALLBACK = {'worker_quality': 'judgment', 'repair_limit': 'judgment', 'plan_validation': 'judgment'}

# The controller's own stop texts, first match wins. Categories:
#   human           a creative or approval decision that belongs to the owner
#   controller      the Factory itself is inconsistent (a defect to fix in the Factory, not in the game)
#   rate_limit      a provider limit; it clears with time
#   configuration   credentials or the model catalog refuse a model
#   infrastructure  a worker or the board failed, not the work
#   environment     a tool or engine a check needs is reported missing
#   plan_validation the architect's plan keeps failing the structural check
#   repair_limit    the repair budget of a task ran out
#   worker_quality  a worker keeps returning an unusable handoff
#   judgment        a contradiction or a blocked task that needs a diagnosis and a decision
#   stall           nothing can run because tasks are parked
RULES = (
    ('stall', ('No runnable task remains',)),
    ('human', ('Approved references changed', 're-approve the reference', 'Plan prose the reviewer could not rule on', 'Awaiting human approval')),
    ('controller', ('Project transition limit exceeded', 'Project root is unavailable', 'Project requires an absolute directory', 'Captured writer evidence is no longer valid')),
    ('rate_limit', ('Worker infrastructure failure (rate_limit)',)),
    ('configuration', ('Worker infrastructure failure (provider_rejected)', 'Worker infrastructure failure (model_config)')),
    ('infrastructure', ('Worker infrastructure failure', 'Project stage requires intervention', 'Image inspection cannot be verified',
                        'Missing or stale completed worker run', 'Worker ownership evidence is missing',
                        'Review manifest does not match the writer', 'Cannot compare the corrected plan text')),
    ('environment', ('Verification requires unavailable environment', 'Review requires unavailable tools', 'Required tools or security checks could not run',
                     'Verification needs an unavailable environment', 'Visual capability missing')),
    ('plan_validation', ('Plan still failed validation',)),
    ('repair_limit', ('Repair limit reached for task', 'Captured repair limit reached')),
    ('worker_quality', ('Repeated rejection, not retried', 'Unsupported block', 'BLOCKED without a reason', 'Reference inspection rejected',
                        'Approved-reference check rejected', 'start_check', 'Scene repair rejected', 'scene_repair_plan',
                        'Review requires an explicit successful verifier', 'Independent verifier evidence is missing', 'did not retain')),
    ('judgment', ('Stage blocked', 'Specification conflict', 'Tool defect reported', 'Repair conflicts with an approved constraint',
                  'Repair expands the captured project scope', 'preexisting or has no available fix', 'Rejected blocking finding recurred',
                  'names an unknown constraint', 'constraint outside the question', 'Replan changed a task that already passed',
                  'Plan correction budget exhausted', 'Plan review findings remain', 'Required reference elements have no task',
                  'Style bible still contradicts', 'Scope contradicts', 'scope can be amended only once', 'Task dependencies have not passed',
                  'Plan correction changed the architecture', 'Plan correction review found', 'Orchestration recovery limit reached')),
)

PLAIN = {
    'human': 'needs your creative or approval decision',
    'controller': 'the Factory itself is inconsistent; this is a Factory defect, not a problem with your game',
    'rate_limit': 'a model provider hit its usage limit; the Factory retries automatically when it clears',
    'configuration': 'a model provider refused the configured credentials or model',
    'infrastructure': 'a worker process or the board failed, not the work itself',
    'environment': 'a check needs a tool or engine that is not available on this machine',
    'plan_validation': 'the architect\'s plan keeps failing the structural check',
    'repair_limit': 'the repairs for a task ran out before every finding was fixed',
    'worker_quality': 'a worker keeps returning an unusable result',
    'judgment': 'a contradiction or a blocked task needs a diagnosis and a decision',
    'stall': 'nothing can run until a parked task is resolved',
}


def settings(value):
    """Normalized autonomy settings, or None when autonomous recovery is off. ``True`` means the defaults."""
    if not value:
        return None
    base = dict(enabled=True, resolver_profile='architect', resolver_level=2)
    if isinstance(value, dict):
        if value.get('enabled') is False:
            return None
        base.update({k: v for k, v in value.items() if k in base})
    return base


def classify(reason):
    text = str(reason or '')
    for category, markers in RULES:
        if any(marker in text for marker in markers):
            return category
    return 'worker_quality'   # an unrecognised stop: one stronger attempt is cheap; it recurs into judgment, then a human


def stage_of(token):
    """'task-x-implement:2' -> ('task-x-implement', 2); None for anything else."""
    if not isinstance(token, str) or ':' not in token:
        return None
    key, _, cycle = token.rpartition(':')
    return (key, int(cycle)) if cycle.isdigit() else None


def signature(category, task_id, token, reason):
    """What makes two stops "the same problem": category, the task (or project stage) and, where it matters, the stage and cycle."""
    stage = stage_of(token)
    if category in ('repair_limit', 'judgment'):
        head = re.sub(r'[0-9a-f]{6,}|\d+', '#', str(reason or ''))[:160]
        basis = [category, task_id or 'project', head if category == 'judgment' else '']
    elif category in ('infrastructure', 'worker_quality', 'rate_limit', 'configuration', 'environment'):
        basis = [category, task_id or 'project', stage[0] if stage else '', str(stage[1]) if stage else '']
    else:
        basis = [category, task_id or 'project']
    return category + ':' + hashlib.sha256('|'.join(basis).encode()).hexdigest()[:12]


def ledger(project):
    found = project.setdefault('supervisor', {})
    found.setdefault('actions', [])
    found.setdefault('signatures', {})
    found.setdefault('epoch', 0)
    found.setdefault('resolutions', {})
    return found


def attempts(project, sig):
    book = ledger(project)
    return book['signatures'].get(str(book['epoch']) + '/' + sig, 0)


def spend(project, sig):
    book = ledger(project)
    key = str(book['epoch']) + '/' + sig
    book['signatures'][key] = book['signatures'].get(key, 0) + 1


def budget_left(project):
    """(actions left this epoch, resolutions left this epoch) within the run's hard cap."""
    book = ledger(project)
    epoch = book['epoch']
    counted = [a for a in book['actions'] if a.get('action') not in ('human', 'wait', 'factory_update') and a.get('category') != 'rate_limit']   # waiting out a provider limit costs nothing
    mine = [a for a in counted if a.get('epoch') == epoch]
    used_total = len(counted)
    actions = min(MAX_ACTIONS_PER_EPOCH - len(mine), MAX_ACTIONS_TOTAL - used_total)
    return max(0, actions), max(0, MAX_RESOLUTIONS_PER_EPOCH - book['resolutions'].get(str(epoch), 0))


def record(project, entry):
    """Keep one autonomous action (or a hand-over to the human) on the ledger. Returns the stored entry."""
    book = ledger(project)
    stored = dict(entry, n=(book['actions'][-1]['n'] + 1 if book['actions'] else 1), epoch=book['epoch'], at=int(time.time()))
    book['actions'].append(stored)
    del book['actions'][:-ACTION_LOG_LIMIT]
    return stored


def new_epoch(project):
    """A human acted: their decision is new information, so the per-epoch budgets start again (the run's hard cap does not)."""
    book = ledger(project)
    book['epoch'] += 1
    book.pop('brief', None)
    book.pop('waiting', None)


# --- deterministic diagnosis of a dead worker --------------------------------------------------------------------------------------

def dead_worker(conn, task_id):
    """Why the dispatcher gave up on a stage card, from the board's own events: {kind, detail} or None when the worker blocked itself.

    kind: rate_limit | provider_rejected | model_config | timeout | crash."""
    try:
        rows = conn.execute('SELECT kind, payload FROM task_events WHERE task_id=? ORDER BY id DESC LIMIT 40', (task_id,)).fetchall()
    except sqlite3.Error:
        return None
    texts, gave_up = [], False
    for kind, payload in rows:
        if kind in ('completed', 'unblocked', 'workflow_retry'):
            break
        if kind == 'blocked' and not gave_up:
            return None   # the worker's own kanban_block: a work decision, handled as such
        if kind in ('gave_up', 'crashed', 'timed_out', 'spawn_failed'):
            gave_up = gave_up or kind in ('gave_up', 'timed_out', 'spawn_failed')
            try:
                data = json.loads(payload or '{}')
            except ValueError:
                data = {'error': str(payload)}
            texts.append((kind, ' '.join(str(data.get(k) or '') for k in ('error', 'worker_output', 'exit_kind', 'reason')).strip(), data))
    if not gave_up or not texts:
        return None
    blob = ' '.join(t for _, t, _ in texts)
    if LIMIT.search(blob):
        kind = 'rate_limit'
    elif 'Model is not configured' in blob:
        kind = 'model_config'
    elif any(d.get('terminal_provider') for _, _, d in texts) or REJECTED.search(blob):
        kind = 'provider_rejected'
    elif any(k == 'timed_out' for k, _, _ in texts):
        kind = 'timeout'
    else:
        kind = 'crash'
    detail = next((t for _, t, _ in texts if t), '')
    return dict(kind=kind, detail=re.sub(r'\s+', ' ', detail)[:300])


# --- deterministic environment probe -----------------------------------------------------------------------------------------------

TOOLS = {'node': ('node',), 'nodejs': ('node',), 'npm': ('npm',), 'npx': ('npx',), 'python': ('python3',), 'python3': ('python3',),
         'git': ('git',), 'ffmpeg': ('ffmpeg',), 'blender': ('blender',), 'eslint': ('eslint',), 'chrome': ('google-chrome', 'chromium'),
         'chromium': ('chromium',), 'playwright': ('playwright',), 'unity': ('unity',), 'imagemagick': ('magick', 'convert'), 'convert': ('convert',)}
EXTRA_PATHS = ('~/.local/bin', '/opt/homebrew/bin', '/usr/local/bin', '/Applications/Blender.app/Contents/MacOS')
KNOWN_FILES = {'chrome': '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', 'blender': '/Applications/Blender.app/Contents/MacOS/Blender',
               'playwright': '~/Library/Caches/ms-playwright'}


def probe_tools(text):
    """Tools named in a 'missing environment' stop that this machine actually has: {name: path}. Read-only; installs nothing."""
    found = {}
    search = os.pathsep.join([os.environ.get('PATH', '')] + [os.path.expanduser(p) for p in EXTRA_PATHS])
    for word in set(re.findall(r'[A-Za-z][A-Za-z0-9_.+-]{1,30}', str(text or '').lower())):
        if word not in TOOLS:
            continue
        for binary in TOOLS[word]:
            path = shutil.which(binary, path=search)
            if path:
                found[word] = path
                break
        if word not in found and word in KNOWN_FILES and Path(os.path.expanduser(KNOWN_FILES[word])).exists():
            found[word] = os.path.expanduser(KNOWN_FILES[word])
    return found


# --- decision brief for a human ----------------------------------------------------------------------------------------------------

def brief(category, reason, project, task_id=None, extra=None):
    """What the owner sees instead of a log: the problem in plain words, what the Factory already tried, the options and a recommendation."""
    book = ledger(project)
    tried = [dict(n=a['n'], action=a['action'], detail=a.get('detail', '')[:200], at=a['at']) for a in book['actions']
             if (task_id is None or a.get('task') == task_id) and a.get('action') not in ('human', 'wait')][-8:]
    options, recommendation = _options(category, project, task_id)
    found = dict(category=category, plain=PLAIN.get(category, ''), problem=str(reason or '')[:1200], task=task_id, tried=tried,
                 options=options, recommendation=recommendation, at=int(time.time()))
    if extra:
        found.update(extra)
    return found


def _options(category, project, task_id):
    """Options map to the runs page's recovery actions (runs_service.RECOVERY_ACTIONS), so each one is a button."""
    retry = dict(action='retry_stage', label='Run the stopped stage again', consequence='Re-runs only the stage that stopped; earlier results stay.')
    repairs = dict(action='extra_repairs', label='Give the task 1-2 more repairs', consequence='The same findings get another fix attempt, on a stronger model.')
    park = dict(action='park', label='Park this task and continue with the rest', consequence='Independent tasks keep going; this task waits for you.')
    reevaluate = dict(action='reevaluate', label='Re-judge the existing evidence under the current rules', consequence='No stage runs again.')
    resume = dict(action='resume', label='Resume after you fixed the cause', consequence='The stopped stage runs again with your note.')
    if category == 'stall':
        bring_back = dict(action='resume_task', label='Bring the parked task back with your decision',
                          consequence='The parked task resumes where it stopped; your note is on its next card.')
        return [bring_back, reevaluate], 'Read why the parked task stopped (below), write the fix in the note and bring it back.'
    if category == 'human':
        return [resume], 'Look at the change and confirm it in the resume note; the Factory cannot approve creative direction itself.'
    if category == 'environment':
        return [resume, park], 'Install or start the missing tool, then resume. A missing tool is never counted as a pass.'
    if category == 'configuration':
        return [resume], 'Fix the provider credentials or the model catalog for this profile, then resume.'
    if category == 'controller':
        return [resume, reevaluate], ('This is a Factory defect, not a problem with your game: it needs a fix in the Factory. After the fixed Factory is deployed '
                                      'the run tries again by itself; resuming before that may repeat it.')
    if category == 'rate_limit':
        return [resume], 'Nothing to do: the Factory resumes by itself when the provider limit clears.'
    if category == 'repair_limit':
        return [repairs, park, retry], 'More repairs only help if the findings were shrinking; read the recorded diagnosis first.'
    return [retry, park, reevaluate], 'Read the diagnosis below; if the task itself is wrong, describe the change in the resume note.'


def human_reason(category, reason):
    """The stop text a human sees on the board: what kind of decision this is, then the controller's own reason."""
    return 'Needs you (' + PLAIN.get(category, category) + '): ' + str(reason or '')


# --- the owner's view of a run (runs page) -----------------------------------------------------------------------------------------

ACTION_WORDS = {
    'retry': 'Ran the stopped stage again', 'escalate': 'Moved the stage to a stronger model', 'deescalate': 'Stepped the stage back to a cheaper model',
    'extra_repairs': 'Granted one more repair on a stronger model', 'resolve': 'Started an AI diagnosis of the stop', 'resolution': 'Applied the AI diagnosis',
    'resolution_failed': 'The AI diagnosis could not be applied', 'human': 'Handed the decision to you', 'wait': 'Waiting for a provider limit to clear',
    'failed': 'A recovery could not be applied', 'factory_update': 'The Factory was updated; tried the stop again',
}
STEP_WORDS = {'writing': 'writing', 'verifying': 'verifying', 'reviewing': 'reviewing', 'repairing': 'repairing findings', 'deciding': 'deciding'}


def control_view(project, phase):
    """What the owner needs at a glance, from the project document alone (read-only): what the Factory is doing, whether it progresses,
    what it is recovering by itself, which stages run on a stronger model, and whether the owner is needed (with the decision brief)."""
    if not isinstance(project, dict) or not project:
        return None
    book = project.get('supervisor') or {}
    tasks = [t for t in project.get('tasks', []) if isinstance(t, dict) and t.get('id')]
    titles = {t['id']: t.get('title') or t['id'] for t in tasks}
    done = [t.get('id') for t in project.get('completed', []) if isinstance(t, dict)]
    parked = sorted(project.get('parked') or {})
    resolving, waiting, brief_ = project.get('resolving'), book.get('waiting'), book.get('brief')
    stopped = phase in ('blocked', 'human_review')
    mode, work, active = project.get('mode'), project.get('work') or {}, project.get('active_task')
    name = lambda task_id: titles.get(task_id) or ('integration' if task_id == 'integration' else task_id or 'the run')
    if resolving:
        state, now = 'recovering', ('Recovering by itself: a stronger model is diagnosing why "' + name(resolving.get('task')) + '" stopped ('
                                    + PLAIN.get(resolving.get('category'), 'a stop') + ').')
    elif stopped and waiting:
        state, now = 'waiting', 'Waiting for a model provider limit to clear. The Factory resumes by itself; nothing is needed from you.'
    elif project.get('awaiting') and not project.get('terminal'):
        state, now = 'approval', 'Waiting for your approval of the ' + str((project['awaiting'] or {}).get('profile') or 'director').replace('-', ' ') + ' plan.'
    elif stopped:
        state, now = 'needs_you', 'Stopped: ' + ((brief_ or {}).get('plain') or 'it needs a decision from you') + '.'
    elif phase == 'delivered':
        state, now = 'delivered', 'Delivered.'
    elif mode in ('scope', 'planning', 'plan_review'):
        state, now = 'working', 'Planning the game: ' + {'scope': 'scoping the request', 'planning': 'directors and architect are planning', 'plan_review': 'reviewing the plan'}[mode] + '.'
    elif mode == 'integration':
        state, now = 'working', 'Assembling and checking the whole game (integration).'
    elif mode == 'tasks' and active:
        cycle = work.get('cycle') or 0
        state, now = 'working', ('Building "' + name(active) + '": ' + STEP_WORDS.get(work.get('step'), work.get('step') or 'starting')
                                 + (' (repair round ' + str(cycle) + ')' if cycle else '') + '.')
    else:
        state, now = 'working', 'Working.'
    actions = book.get('actions') or []
    recent = [dict(n=a.get('n'), at=a.get('at'), action=a.get('action'), words=ACTION_WORDS.get(a.get('action'), a.get('action')),
                   category=a.get('category'), task=a.get('task'), detail=str(a.get('detail') or '')[:300]) for a in actions[-15:]][::-1]
    stamps = [t.get('at') for t in project.get('completed', []) if isinstance(t, dict)]   # a task passing is progress
    scene = project.get('scene') or {}
    attempts_ = scene.get('attempts') or []
    return dict(
        state=state, now=now, needs_you=state in ('needs_you', 'approval'),
        brief=brief_ if state == 'needs_you' else None,
        waiting=waiting if state == 'waiting' else None,
        recovering=dict(task=resolving.get('task'), category=resolving.get('category'), since=resolving.get('at'), stage=resolving.get('key')) if resolving else None,
        progress=dict(done=len(done), total=len(tasks), parked=parked, active=active, last_progress_at=max([s for s in stamps if s] or [0]) or None),
        escalations=[dict(stage=k, level=v.get('level'), task=v.get('task'), reason=str(v.get('reason') or '')[:200], at=v.get('at'))
                     for k, v in sorted((project.get('escalations') or {}).items()) if isinstance(v, dict)],
        recent=recent,
        counts=dict(automatic=sum(1 for a in actions if a.get('action') not in ('human', 'wait')), handed_to_you=sum(1 for a in actions if a.get('action') == 'human'),
                    diagnoses=book.get('resolution_count', 0), amendments=len(project.get('amendments') or [])),
        amendments=[dict(task=a.get('task'), at=a.get('at'), note=str(a.get('note') or '')[:300]) for a in (project.get('amendments') or [])[-5:]],
        factory_issues=list(project.get('factory_issues') or [])[-5:],
        visual=dict(score=attempts_[-1]['score'], status=attempts_[-1]['status'], best=(scene.get('best') or {}).get('score'), attempts=len(attempts_)) if attempts_ else None)

"""Choose a v2 project's execution path from the captured scope and validated plan."""
import re

LIGHT_TASK_LIMIT = 3
FIRST_PLAYABLE = 'first-playable'
# A backstop for obvious new game requests when an older scope worker omits the classification.
# Scoping handles genre names, other languages and new games in existing repositories.
GAME_REQUEST = re.compile(r'\b(?:game|platformer|roguelike|endless runner)\b'
                          r'(?![ -](?:asset|audio|art|editor|engine|launcher|tool|server|guide|library|dashboard|design|sound|tracker|mod)\w*)', re.I)


def capture_workflow(context, metadata, task_type):
    requested = context.get('workflow_mode', 'auto')
    size = metadata.get('workflow_size')
    asset_only = task_type in ('art', 'audio')
    light = not asset_only and (requested == 'light' or requested == 'auto' and size == 'small')
    new_game = context.get('project_mode') == 'new' and task_type == 'feature' and GAME_REQUEST.search(context.get('request', ''))
    playable = not asset_only and (context.get('playable_first') or metadata.get('playable_first') is True or bool(new_game))
    return dict(requested=requested, size=size if size in ('small', 'standard') else 'unknown',
                light_candidate=light, playable_first=playable)


def select_workflow(project, tasks, context):
    """Only promote to full on a replan. A missing decision belongs to an older, full project."""
    workflow = project.get('workflow')
    if not workflow:
        return
    if project.get('replans'):
        reason = 'Architectural replan'
    elif workflow['requested'] == 'full':
        reason = 'Full workflow requested'
    elif any(t.get('risk') == 'high' for t in tasks):
        reason = 'Plan includes high-risk work'
    elif len(tasks) > LIGHT_TASK_LIMIT:
        reason = f'Plan exceeds {LIGHT_TASK_LIMIT} tasks'
    elif not workflow['light_candidate']:
        reason = 'Scope is standard, specialist-only or unclassified'
    else:
        reason = ''
    # A single change can be the final assembly only when it already covers every required discipline.
    scope = project['scope']
    single = (not reason and len(tasks) == 1 and tasks[0]['owner'] == 'developer' and tasks[0]['needs'] == scope
              and not (scope['art'] or scope['audio'] or workflow['playable_first'] or context.get('qa_tester')
                       or project.get('reference_records')))
    workflow.update(mode='full' if reason else 'light', single_delivery=single,
                    reason=reason or ('Light workflow requested' if workflow['requested'] == 'light' else 'Small, normal-risk plan'))


def is_delivery(task, work):
    return task['id'] == 'integration' or work.get('single_delivery', False)


def needs_play_test(project, task):
    return project.get('workflow', {}).get('playable_first', False) and task['id'] in (FIRST_PLAYABLE, 'integration')


def workflow_status(project):
    """Expose the choice and the last passed milestone without sending worker logs to the browser."""
    flow = project.get('workflow', {})
    status = {}
    if flow.get('mode'):
        status.update(workflow_mode=flow['mode'], workflow_reason=flow['reason'])
    if flow.get('playable_first'):
        passed = {task['id'] for task in project.get('completed', []) if task.get('playable')}
        status['playable_status'] = ('verified at delivery' if 'integration' in passed else
                                     'verified' if FIRST_PLAYABLE in passed else 'pending')
    return status

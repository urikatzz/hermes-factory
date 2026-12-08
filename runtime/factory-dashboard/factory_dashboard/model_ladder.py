"""Model escalation: the stronger model a profile moves to when its cheap captured model keeps failing the same stage.

A ladder is ordered per provider, from the cheap default to the strongest model the Factory may use. Level 0 is always the profile's own
captured model (the immutable snapshot). Level n climbs n rungs above the rung of the captured model; a captured model that is not on
its provider's ladder starts below the first rung. A rung the role's model catalog refuses is skipped downwards, so an escalation can
never select a model the operator did not allow for that role. Copilot is never a ladder provider (unlicensed on this installation).

The Factory escalates per attempt, not per project: the supervisor records the level on the stage card it retries (``card_models``) and
the model resolver applies it to that card only. A finished task drops its escalation, so the next task starts cheap again.
"""
import json
import os
from pathlib import Path

from .model_policy import ConfigurationError
from .task_settings import RoleSettings

# Cheap -> strong. Efforts climb with the model: a stronger model on low effort wastes most of the reason to escalate.
DEFAULT_LADDERS = {
    'anthropic': (('claude-haiku-5-5', 'low'), ('claude-sonnet-5-5', 'medium'), ('claude-opus-5-5', 'high')),
    'openai-codex': (('gpt-6-luna', 'low'), ('gpt-6.1-terra', 'medium'), ('gpt-6.1-sol', 'high')),
}
MAX_LEVEL = 2
FORBIDDEN_PROVIDERS = ('copilot',)


def ladders(hermes_home=None):
    """The configured ladders: ``state/factory/escalation.json`` {"ladders": {provider: [[model, effort], ...]}} overrides the defaults per provider."""
    found = {k: tuple(v) for k, v in DEFAULT_LADDERS.items()}
    home = Path(hermes_home) if hermes_home else None
    if home is None:
        root = os.environ.get('FACTORY_HERMES_HOME') or os.environ.get('HERMES_HOME')
        home = Path(root) if root else Path.home() / '.hermes'
    try:
        data = json.loads((home / 'state' / 'factory' / 'escalation.json').read_text())
    except (OSError, ValueError):
        return found
    for provider, rungs in (data.get('ladders') or {}).items() if isinstance(data, dict) else ():
        if provider in FORBIDDEN_PROVIDERS or not isinstance(rungs, list):
            continue
        clean = tuple((str(r[0]), str(r[1])) for r in rungs if isinstance(r, (list, tuple)) and len(r) == 2)
        if clean:
            found[provider] = clean
    return found


def escalated(base, level, allowed=None, table=None):
    """(RoleSettings, applied level) for ``base`` climbed ``level`` rungs. ``allowed(RoleSettings) -> bool`` is the role's catalog check.

    Returns the base itself at level 0, for an unknown provider, or when no stronger rung is allowed."""
    level = max(0, min(int(level or 0), MAX_LEVEL))
    if level == 0 or base.provider in FORBIDDEN_PROVIDERS:
        return base, 0
    rungs = (table or ladders()).get(base.provider)
    if not rungs:
        return base, 0
    names = [m for m, _ in rungs]
    start = names.index(base.model) if base.model in names else -1
    for step in range(level, 0, -1):
        index = min(start + step, len(rungs) - 1)
        if index <= start:
            continue
        model, effort = rungs[index]
        choice = RoleSettings(base.provider, model, effort)
        try:
            if allowed is None or allowed(choice):
                return choice, step
        except ConfigurationError:
            continue
    return base, 0


def describe(choice):
    return f'{choice.provider}/{choice.model} ({choice.effort})'

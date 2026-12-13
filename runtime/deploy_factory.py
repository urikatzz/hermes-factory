#!/usr/bin/env python3
"""Deploy the Factory controller, dashboard and art/audio tools from tracked source into the live Hermes home, and roll it back.

    python3 runtime/deploy_factory.py --dry-run            # what would change (nothing is written)
    python3 runtime/deploy_factory.py --label supervisor   # back up, then sync every live copy that differs
    python3 runtime/deploy_factory.py --verify             # every live copy equals tracked source and every registered tool is installed? (exit 1 if not)
    python3 runtime/deploy_factory.py --rollback ~/.hermes/backups/<label>-<stamp>

Targets (each only where it already exists in the live home):
  plugin     plugins/factory-models and every profiles/*/plugins/factory-models: exactly the bundle bundle_factory_plugin.py builds
  dashboard  factory-dashboard/: factory_dashboard/*.py, its assets, scripts/*.py and the plugin entry point
  skills     the installed art, audio, web and Unity modules, linters, capture scripts and Unity editor helper
             (existing files only: a skill's installer chose them), and every file of a skill tracked whole under
             runtime/factory-skills/worker/<name>/ (factory-worker, task-writing, factory-retro) where that skill is installed
  patches    the installed hermes-patches toolkit, leaving the Hermes checkout untouched
  scripts    scripts/*.py: the installed cron scripts from runtime/factory-scripts (existing files only; a new cron script is
             installed together with its job)

Only files whose bytes differ are written. Each write is atomic (temp file, then rename); new modules go first and every plugin's
__init__.py last, so a worker that starts mid-deploy imports a consistent plugin. Every replaced or added file is recorded in
<backup>/manifest.json with the replaced bytes kept under <backup>/files/, so --rollback restores the exact previous state.
Every deploy and rollback also writes state/factory/deployed.json (the deploy's id). The restarted gateway reads it once: a run that stopped
on a Factory defect or a failure outside the work, and was handed to a human under an older deploy, is tried once more by the supervisor.
Nothing is restarted: the gateway keeps the old code in memory until `hermes gateway restart` (when no task runs), and the
dashboard until its server restarts. Run the test suites first (scripts/run_all_tests.py).
"""
import argparse
import filecmp
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
DASH = REPO / 'runtime' / 'factory-dashboard'
HOME = Path(os.environ.get('HERMES_HOME') or Path.home() / '.hermes')


def plan(home, bundle):
    """[(source, destination)] for every live file that differs from tracked source (added files included), in a safe write order."""
    pairs = []
    plugins = [home / 'plugins' / 'factory-models', *sorted((home / 'profiles').glob('*/plugins/factory-models'))]
    for plugin in [p for p in plugins if p.is_dir()]:
        for source in sorted((bundle / 'factory_dashboard').glob('*.py')):
            pairs.append((source, plugin / 'factory_dashboard' / source.name))
        pairs.append((bundle / 'plugin.yaml', plugin / 'plugin.yaml'))
        pairs.append((bundle / '__init__.py', plugin / '__init__.py'))
    app = home / 'factory-dashboard'
    if app.is_dir():
        for source in sorted((DASH / 'factory_dashboard').glob('*.py')):
            pairs.append((source, app / 'factory_dashboard' / source.name))
        for source in sorted(p for p in (DASH / 'factory_dashboard' / 'assets').iterdir() if p.is_file()):
            pairs.append((source, app / 'factory_dashboard' / 'assets' / source.name))
        for source in sorted((DASH / 'scripts').glob('*.py')):
            pairs.append((source, app / 'scripts' / source.name))
        pairs.append((DASH / 'integrations/hermes_factory_models/__init__.py', app / 'integrations/hermes_factory_models/__init__.py'))
        pairs.append((DASH / 'tool-registry.json', app / 'tool-registry.json'))       # the runs page shows each tool's install state
    for skill in sorted(p for p in (home / 'factory-skills' / 'worker').glob('*') if p.is_dir()):
        # A skill install carries only the modules it needs (its installer chose them): replace those, never add others.
        for package in ('factory_art', 'factory_audio', 'factory_web', 'factory_unity', 'factory_unity/editor'):
            for source in sorted(p for p in (REPO / package).glob('*') if p.is_file() and p.suffix in ('.py', '.mjs', '.cs')):
                if (skill / package / source.name).is_file():
                    pairs.append((source, skill / package / source.name))
        for tool in ('art_lint.py', 'audio_lint.py', 'web_scene_capture.py', 'unity_scene_capture.py'):
            if (skill / 'scripts' / tool).is_file():
                pairs.append((REPO / 'scripts' / tool, skill / 'scripts' / tool))
        tracked = REPO / 'runtime' / 'factory-skills' / 'worker' / skill.name
        if tracked.is_dir():
            # A skill tracked whole in the repo: the installed copy gets every one of its files (cards and skill text change together).
            for source in sorted(p for p in tracked.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.name != '.DS_Store'):
                pairs.append((source, skill / source.relative_to(tracked)))
    scripts = home / 'scripts'
    for source in sorted((REPO / 'runtime' / 'factory-scripts').glob('*.py')):
        if (scripts / source.name).is_file():
            pairs.append((source, scripts / source.name))
    if (home / 'hermes-patches').is_dir():
        kit = REPO / 'runtime/hermes-patches'
        for pattern in ('patches/*.patch', '*.py', 'README.md', 'manifest.json'):
            for source in sorted(kit.glob(pattern)):
                pairs.append((source, home / 'hermes-patches' / source.relative_to(kit)))
    changed = [(s, d) for s, d in pairs if not d.exists() or not filecmp.cmp(s, d, shallow=False)]
    # New modules first, then changed ones, every entry point (__init__.py) last.
    return sorted(changed, key=lambda pair: (pair[1].name == '__init__.py', pair[1].exists()))


def put(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name('.' + destination.name + '.deploy-new')
    shutil.copy2(source, temporary)
    os.replace(temporary, destination)


def stamp(home, version, label, files):
    """Record which deploy is installed (project_supervisor.deployed_version reads it)."""
    record = home / 'state' / 'factory' / 'deployed.json'
    record.parent.mkdir(parents=True, exist_ok=True)
    temporary = record.with_name('.deployed.json.deploy-new')
    temporary.write_text(json.dumps(dict(version=version, label=label, at=int(time.time()), files=files, repo=str(REPO)), indent=1) + '\n')
    os.replace(temporary, record)


def deploy(home, label, dry):
    with tempfile.TemporaryDirectory() as temp:
        sys.path.insert(0, str(DASH / 'scripts'))
        from bundle_factory_plugin import bundle_plugin
        bundle = bundle_plugin(Path(temp) / 'bundle')
        changes = plan(home, bundle)
        if not changes:
            print('Live copies already equal tracked source; nothing to deploy.')
            return None
        for source, destination in changes:
            print(('would ' if dry else '') + ('replace ' if destination.exists() else 'add ') + str(destination.relative_to(home)))
        if dry:
            print(f'{len(changes)} file(s) would change.')
            return None
        backup = home / 'backups' / f'{label}-{time.strftime("%Y%m%dT%H%M%S")}'
        (backup / 'files').mkdir(parents=True)
        manifest = dict(label=label, at=int(time.time()), repo=str(REPO), files=[])
        for source, destination in changes:
            relative = destination.relative_to(home)
            existed = destination.exists()
            if existed:
                kept = backup / 'files' / relative
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, kept)
            manifest['files'].append(dict(path=str(relative), existed=existed))
            (backup / 'manifest.json').write_text(json.dumps(manifest, indent=1))   # kept current: a failure midway can still be rolled back
            put(source, destination)
        stamp(home, backup.name, label, len(changes))
        print(f'Deployed {len(changes)} file(s) as {backup.name}. Backup and rollback manifest: {backup}')
        print('Next: `python3 runtime/restart_gateway.py` (pauses the active runs, restarts the gateway once no card runs, resumes them), '
              'then restart the dashboard server. Until the gateway restarts, workers already run the new code and the gateway the old.')
        for tool in missing_tools(home):
            print(f"WARNING: {tool['name']} is not installed at {tool['installed']}; cards tell workers to run it, so install it before a run needs it.")
        return backup


def rollback(home, backup):
    manifest = json.loads((backup / 'manifest.json').read_text())
    for entry in reversed(manifest['files']):
        destination = home / entry['path']
        if entry['existed']:
            put(backup / 'files' / entry['path'], destination)
            print('restored ' + entry['path'])
        elif destination.exists():
            destination.unlink()
            print('removed ' + entry['path'])
    stamp(home, 'rollback-' + time.strftime('%Y%m%dT%H%M%S') + '-of-' + backup.name, 'rollback', len(manifest['files']))
    print(f"Rolled back {len(manifest['files'])} file(s) from {backup}. Restart the gateway and the dashboard to load them.")


def missing_tools(home):
    """Tools the cards tell workers to run (runtime/factory-dashboard/tool-registry.json) that are not installed in this home: a run would block on each."""
    registry = json.loads((DASH / 'tool-registry.json').read_text())
    return [tool for tool in registry['tools'] if not (home / tool['installed']).is_file()]


def verify(home):
    with tempfile.TemporaryDirectory() as temp:
        sys.path.insert(0, str(DASH / 'scripts'))
        from bundle_factory_plugin import bundle_plugin
        changes = plan(home, bundle_plugin(Path(temp) / 'bundle'))
    for _, destination in changes:
        print('differs: ' + str(destination.relative_to(home)))
    print('Every live copy equals tracked source.' if not changes else f'{len(changes)} live file(s) differ from tracked source.')
    missing = missing_tools(home)
    for tool in missing:
        print(f"missing tool: {tool['name']} is not installed at {tool['installed']} (cards tell workers to run it)")
    print('Every registered tool is installed.' if not missing else f'{len(missing)} registered tool(s) are not installed.')
    return not changes and not missing


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--label', default='factory-deploy', help='backup folder name prefix')
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--rollback', type=Path, metavar='BACKUP')
    parser.add_argument('--home', type=Path, default=HOME, help='Hermes home (default: $HERMES_HOME or ~/.hermes)')
    args = parser.parse_args()
    home = args.home.expanduser()
    if args.rollback:
        rollback(home, args.rollback.expanduser())
    elif args.verify:
        sys.exit(0 if verify(home) else 1)
    else:
        deploy(home, args.label, args.dry_run)


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
"""The Factory's improvement backlog across every run board (active and archived), read-only on the boards.

    factory_improvements.py                      # open and recurred entries, most urgent first
    factory_improvements.py --all --json         # every entry as JSON
    factory_improvements.py --mark KEY done "fixed in deploy owner-alerts-20261208T015912"

An entry is a retro proposal, a Factory-defect stop or a Factory issue, merged across runs by its stable key. Marking one done records the
decision in state/factory/improvement-status.json; if the same problem is seen in a later run it shows as `recurred`.
"""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from factory_dashboard import improvements                     # noqa: E402
from factory_dashboard.board_registry import BoardRegistry      # noqa: E402


def boards(home):
    return improvements.board_paths(BoardRegistry(home / 'state/factory/board-registry.db', home / 'kanban/boards', home / 'kanban.db', create=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--home', type=Path, default=Path(os.environ.get('HERMES_HOME') or Path.home() / '.hermes'))
    parser.add_argument('--all', action='store_true', help='include entries marked done or rejected')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--mark', nargs=3, metavar=('KEY', 'STATUS', 'NOTE'), help='record a decision: done, rejected or open')
    args = parser.parse_args()
    status_path = args.home / 'state/factory/improvement-status.json'
    if args.mark:
        print(json.dumps(improvements.mark(status_path, *args.mark)))
        return
    entries = [e for e in improvements.collect(boards(args.home), improvements.load_status(status_path)) if args.all or e['status'] in ('open', 'recurred')]
    if args.json:
        print(json.dumps(entries, indent=1))
        return
    if not entries:
        print('The improvement backlog is empty.')
    for entry in entries:
        print('[%s] %s%s (%d run(s), seen %d time(s)): %s' % (entry.get('priority', 'medium'), entry['kind'], ' RECURRED' if entry['status'] == 'recurred' else '',
                                                             len(entry['runs']), entry['count'], entry['title']))
        for label in ('observed', 'proposal', 'validation', 'report'):
            if entry.get(label):
                print('    %s: %s' % (label, str(entry[label])[:300]))
        print('    key: ' + entry['key'])


if __name__ == '__main__':
    main()

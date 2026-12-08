"""The tool registry is complete: every tool a card or a tracked skill tells a worker to run is registered, with tracked source and tests.

deploy_factory.py --verify then checks that each registered tool is installed, so a missing tool is found at deploy time, not by a run that blocks.
"""
import json
from pathlib import Path
import re
import unittest

REPO = Path(__file__).resolve().parents[2]
REGISTRY = json.loads((REPO / 'runtime/factory-dashboard/tool-registry.json').read_text())
CARD_SOURCES = [*(REPO / 'runtime/factory-dashboard/factory_dashboard').glob('*.py'), *(REPO / 'runtime/factory-skills/worker').glob('*/*.md'),
                *(REPO / 'factory_web/install').glob('*.md'), *(REPO / 'factory_unity/install').glob('*.md')]
TOOL = re.compile(r'\b([a-z][a-z0-9_]*\.(?:py|sh))\b')
NOT_TOOLS = {'__init__.py'}


def named_in(path):
    """Tool file names a card source or a skill mentions."""
    return set(TOOL.findall(path.read_text()))


class ToolRegistryTest(unittest.TestCase):
    def test_every_tool_a_card_names_is_registered(self):
        registered = {tool['name'] for tool in REGISTRY['tools']}
        named = {}
        for path in CARD_SOURCES:
            for name in named_in(path) - NOT_TOOLS:
                named.setdefault(name, path.name)
        # The cards name worker tools by file name; anything else they mention with .py (a project file a worker writes) is not a Factory tool.
        tools = {name: where for name, where in named.items() if (REPO / 'scripts' / name).is_file() or name in registered
                 or name in ('fw.py', 'unity_gate.sh')}
        self.assertEqual(sorted(set(tools) - registered), [], 'named in cards but not in runtime/factory-dashboard/tool-registry.json')

    def test_every_registered_tool_has_tracked_source_and_tests(self):
        self.assertEqual(REGISTRY['schema'], 'factory-tool-registry/v1')
        for tool in REGISTRY['tools']:
            self.assertTrue((REPO / tool['source']).is_file(), tool['name'] + ': source ' + tool['source'])
            self.assertTrue(tool['tests'] and all((REPO / test).is_file() for test in tool['tests']), tool['name'] + ': tests')
            self.assertTrue(len(tool['purpose']) > 20 and tool['installed'].endswith(tool['name']), tool['name'])


if __name__ == '__main__':
    unittest.main()

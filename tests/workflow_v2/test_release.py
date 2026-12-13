from dataclasses import asdict
import json
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

from board_fixture import REPO
sys.path.insert(0,str(REPO/'scripts'))
from factory_dashboard.task_settings import RoleSettings
from factory_dashboard.task_settings_store import TaskSettingsStore
from factory_dashboard.workflow_templates import WorkflowTemplates
from factory_dashboard.workflow_capture import WorkflowCapture
from factory_dashboard.project_policy import V2_PROFILES


class ReleaseTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('yaml'), 'Installer uses the Hermes Python environment with PyYAML')
    def test_private_install_backs_up_and_refuses_stale_preview(self):
        import yaml
        import shutil
        from install_project_workflows import release_files,preview,install
        with tempfile.TemporaryDirectory() as directory:
            home=Path(directory)/'home';home.mkdir()
            shutil.copytree(REPO/'runtime/factory-dashboard',home/'factory-dashboard',ignore=shutil.ignore_patterns('__pycache__'))
            store=TaskSettingsStore(home/'state/factory/task-settings.db')
            roles={p:RoleSettings('test','model','high') for p in V2_PROFILES if p!='factory-retro'}
            store.seed_defaults(roles)
            capture=WorkflowCapture(store,WorkflowTemplates(store));capture.initialize();capture.set_enabled(True)
            (home/'state/factory/model-catalog.json').write_text(json.dumps(dict(profiles={p:dict(default=dict(provider='test',model='model'),models=[dict(provider='test',model='model')]) for p in roles})))
            for owner in [home,*[home/'profiles'/p for p in roles]]:
                (owner/'plugins/factory-models').mkdir(parents=True)
                (owner/'config.yaml').write_text(yaml.safe_dump(dict(model=dict(provider='test',default='model'),kanban=dict(dispatch_profiles=[]))))
                (owner/'SOUL.md').write_text('# Original role\n')
            worker=home/'factory-skills/worker/factory-worker/SKILL.md';worker.parent.mkdir(parents=True)
            worker.write_text('---\nname: factory-worker\n---\nOriginal contract\n')
            files,_=release_files(home);expected=preview(home,files)
            config=home/'profiles/architect/config.yaml';original=config.read_text();config.write_text(original+'# Concurrent change\n')
            with self.assertRaisesRegex(ValueError,'stale'):
                install(home,expected,Path(directory)/'rejected-backup')
            config.write_text(original)
            result=install(home,expected,Path(directory)/'backup')
            self.assertTrue((Path(result['backup'])/'task-settings.db').is_file())
            self.assertIn('factory-retro',store.read_defaults().roles)
            self.assertEqual(capture.preview({'type':'feature'}).execution_version,2)
            self.assertTrue((home/'profiles/factory-retro/plugins/factory-models/factory_dashboard/project_controller.py').is_file())
            self.assertIn('fw.py" playable', worker.read_text())
            self.assertIn('Original contract', worker.read_text())
            self.assertEqual((worker.parent / 'scripts/fw.py').read_bytes(), (REPO / 'runtime/factory-skills/worker/factory-worker/scripts/fw.py').read_bytes())
            self.assertIn('first-playable', (worker.parent.parent/'task-writing/SKILL.md').read_text())
            for role in ('architect','art-director','art-reviewer','code-reviewer'):
                self.assertIn('vision',yaml.safe_load((home/'profiles'/role/'config.yaml').read_text())['platform_toolsets']['cli'],role)
                self.assertIn('Authority, highest first',(home/'profiles'/role/'SOUL.md').read_text())
            self.assertNotIn('vision',yaml.safe_load((home/'profiles/developer/config.yaml').read_text()).get('platform_toolsets',{}).get('cli',[]))
            files,_=release_files(home)
            self.assertEqual(preview(home,files)['changes'],[])

    def test_activation_only_creates_new_revisions_and_preserves_snapshots(self):
        from install_project_workflows import activate_templates
        with tempfile.TemporaryDirectory() as directory:
            store=TaskSettingsStore(Path(directory)/'settings.db')
            store.seed_defaults({p:RoleSettings('test','model','high') for p in V2_PROFILES})
            templates=WorkflowTemplates(store)
            capture=WorkflowCapture(store,templates);capture.initialize();capture.set_enabled(True)
            sid=store.capture_task('board','old','test',workflow_selection={'type':'feature'})
            old=store.get_snapshot(sid)
            self.assertEqual(old.workflow.execution_version,1)
            activate_templates(store)
            updated=capture.preview({'type':'feature'})
            self.assertEqual(updated.execution_version,2)
            self.assertEqual(updated.revision,old.workflow.revision+1)
            self.assertEqual(store.get_snapshot(sid).workflow.execution_version,1)
            activate_templates(store)
            self.assertEqual(capture.preview({'type':'feature'}).revision,updated.revision)

    def test_the_previous_managed_block_upgrades_to_the_authority_block_in_place(self):
        from install_project_workflows import BASE,MANAGED,managed_text
        upgraded=managed_text('Role intro\n\n'+BASE+'# Rest\n')
        self.assertEqual(upgraded,'Role intro\n\n'+MANAGED+'# Rest\n')
        self.assertEqual(managed_text(upgraded),upgraded)
        from install_project_workflows import _PREVIOUS_AUTHORITY
        self.assertEqual(managed_text('Role intro\n\n'+_PREVIOUS_AUTHORITY+'# Rest\n'),upgraded)
        self.assertIn('never blocks for lacking vision',MANAGED)
        from install_project_workflows import _WITHOUT_TOOLS
        self.assertEqual(managed_text('Role intro\n\n'+_WITHOUT_TOOLS+'# Rest\n'),upgraded)
        self.assertIn('your tools are kanban and skills only',' '.join(MANAGED.split()))
        self.assertIn('do not apply',MANAGED)

    def test_deployed_worker_instructions_are_accepted_by_the_installer_and_edits_are_preserved(self):
        from install_project_workflows import managed_text
        text = (REPO / 'runtime/factory-skills/worker/factory-worker/SKILL.md').read_text()
        self.assertEqual(managed_text(text, skill=True), text)
        with self.assertRaisesRegex(ValueError, 'manual review'):
            managed_text(text.replace('metadata.playable_first', 'custom field'), skill=True)

    def test_plugin_bundle_contains_project_controller_and_policy(self):
        import importlib.util
        path=REPO/'runtime/factory-dashboard/scripts/bundle_factory_plugin.py'
        spec=importlib.util.spec_from_file_location('project_bundle',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory)/'plugin';module.bundle_plugin(out)
            self.assertTrue((out/'factory_dashboard/project_controller.py').is_file())
            self.assertTrue((out/'factory_dashboard/project_policy.py').is_file())

    def test_every_module_a_bundled_module_imports_is_bundled(self):
        """The bundler copies a fixed module list: a new module the controller imports must be added to it, or the gateway's plugin fails to
        import and every run board stops. Checks every relative import, module level or inside a function, of every bundled module."""
        import ast
        path=REPO/'runtime/factory-dashboard/scripts/bundle_factory_plugin.py'
        spec=importlib.util.spec_from_file_location('closure_bundle',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory)/'plugin';module.bundle_plugin(out)
            package=out/'factory_dashboard'
            missing=[]
            for source in sorted(package.glob('*.py')):
                for node in ast.walk(ast.parse(source.read_text())):
                    if isinstance(node,ast.ImportFrom) and node.level==1:
                        names=[node.module.split('.')[0]] if node.module else [a.name for a in node.names if (REPO/'runtime/factory-dashboard/factory_dashboard'/(a.name+'.py')).is_file()]
                        missing+=[source.name+' imports '+n for n in names if not (package/(n+'.py')).is_file()]
            self.assertEqual(missing,[],'add these modules to bundle_factory_plugin.py')


if __name__ == '__main__': unittest.main()

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import board_fixture
from factory_dashboard.model_policy import ConfigurationError
from factory_dashboard.project_evidence import validate_comparison
from factory_dashboard.workflow_handoffs import StageResult


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.directory=Path(self.temp.name)
        self.plan=dict(profile='art-director',sha256='a'*64)
        self.record=dict(schema='factory-comparison/v1',plan_sha256='a'*64,manifest_sha12='abcdef123456',
                         mode='rendered_asset',source='tool',outcome='pass',
                         criteria=[dict(rule='S1',expected='Rounded silhouette',observed='Rounded silhouette',outcome='pass')],
                         evidence=[str(self.directory/'render.png')])
        (self.directory/'render.png').write_bytes(b'image')

    def result(self):
        path=self.directory/'comparison.json';path.write_text(json.dumps(self.record))
        return StageResult(True,'','review',1,dict(manifest_sha12='abcdef123456',verdict='NO_BLOCKING_FINDINGS',
                                                  artifacts=[str(path),*self.record['evidence']],findings=[]))

    def test_asset_render_is_not_final_in_engine_approval(self):
        result=self.result()
        validate_comparison('art-reviewer',result,[self.plan],False)
        with self.assertRaisesRegex(ConfigurationError,'rendered evidence'):
            validate_comparison('art-reviewer',result,[self.plan],True)

    def test_stale_director_plan_cannot_approve_new_assets(self):
        self.record['plan_sha256']='b'*64
        with self.assertRaisesRegex(ConfigurationError,'director plan'):
            validate_comparison('art-reviewer',self.result(),[self.plan],False)

    def test_only_the_art_reviewer_has_a_perceptual_comparison(self):
        with self.assertRaisesRegex(ConfigurationError,'No perceptual comparison'):
            validate_comparison('audio-reviewer',self.result(),[self.plan],False)

    def test_a_director_mismatch_cannot_be_reported_as_nonblocking(self):
        self.record['outcome']='fail';self.record['criteria'][0]['outcome']='fail'
        result=self.result()
        result.metadata.update(verdict='NO_BLOCKING_FINDINGS',findings=['F1|LOW|render.png|Wrong silhouette'])
        with self.assertRaisesRegex(ConfigurationError,'CHANGES_REQUIRED'):
            validate_comparison('art-reviewer',result,[self.plan],False)
        # Asking for changes is what makes a mismatch block at the gate, whatever severity the reviewer gave its findings.
        result.metadata.update(verdict='CHANGES_REQUIRED')
        validate_comparison('art-reviewer',result,[self.plan],False)

    def test_scratch_evidence_references_resolve_after_attachment_retention(self):
        self.record['evidence']=['/deleted/scratch/render.png']
        result=self.result()
        result.metadata['artifacts']=[str(self.directory/'comparison.json'),str(self.directory/'render.png')]
        validate_comparison('art-reviewer',result,[self.plan],False)

    def test_naming_the_approved_plan_mockup_is_not_evidence_and_not_an_error(self):
        # snake integration, 2026-12-08: the art reviewer listed the approved plan mockup (another task's attachment) next to its own capture.
        mockup = str(self.directory / 'director' / 'plan-mockup.png')
        plan = dict(self.plan, mockup=mockup)
        self.record['evidence'] = [str(self.directory / 'render.png'), mockup]
        result = self.result()
        result.metadata['artifacts'] = [str(self.directory / 'comparison.json'), str(self.directory / 'render.png')]
        record = validate_comparison('art-reviewer', result, [plan], False)
        self.assertEqual(record['evidence'], [str(self.directory / 'render.png')])
        self.record['evidence'] = [mockup]                          # the reference alone is no evidence of the review
        with self.assertRaisesRegex(ConfigurationError, 'the approved mockup is the reference, not evidence'):
            validate_comparison('art-reviewer', self.result(), [plan], False)

    def test_evidence_attached_under_another_name_is_the_same_evidence_and_a_wrong_path_is_named(self):
        # snake integration, 2026-12-08: the reviewer compared scene/scene.png and attached the same bytes as scene-final.png; the
        # review was stopped with an error that named no path and ran again on a stronger model.
        capture = self.directory / 'workspace' / 'scene' / 'scene.png'; capture.parent.mkdir(parents=True); capture.write_bytes(b'capture')
        attached = self.directory / 'scene-final.png'; attached.write_bytes(b'capture')
        def result():
            self.record['evidence'] = [str(capture)]
            r = self.result(); r.metadata['artifacts'] = [str(self.directory / 'comparison.json'), str(attached)]
            return r
        self.assertEqual(validate_comparison('art-reviewer', result(), [self.plan], False)['evidence'], [str(attached)])
        capture.write_bytes(b'another capture')                          # other bytes: this review never retained it, and the error says so
        with self.assertRaisesRegex(ConfigurationError, r'Comparison evidence \S+/scene\.png is not a retained attachment of this review: .*scene-final\.png'):
            validate_comparison('art-reviewer', result(), [self.plan], False)
        (self.directory / 'render_1.png').write_bytes(b'image 1')          # a name two attachments share is still refused, by name
        self.record['evidence'] = [str(self.directory / 'render.png')]
        r = self.result(); r.metadata['artifacts'] = [str(self.directory / 'comparison.json'), str(self.directory / 'render.png'), str(self.directory / 'render_1.png')]
        with self.assertRaisesRegex(ConfigurationError, r'matches several retained attachments \(render\.png, render_1\.png\)'):
            validate_comparison('art-reviewer', r, [self.plan], False)

    def test_with_an_approved_reference_the_comparison_must_cite_it_and_hold_a_holistic_judgement(self):
        with self.assertRaisesRegex(ConfigurationError,'Invalid perceptual comparison record'):
            validate_comparison('art-reviewer',self.result(),[self.plan],False,True)  # a plain comparison no longer suffices
        self.record['references']=[dict(id='lookd',sha256='c'*64)]
        self.record['holistic']=dict(verdict='accept',summary='x',dimensions={},screenshots=['render.png'])
        self.assertTrue(validate_comparison('art-reviewer',self.result(),[self.plan],False,True))  # key set is right; the content rules live in validate_reference_comparison

if __name__ == '__main__': unittest.main()

"""Synthetic only: no login, real campaign data or network requests."""
import io
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from api import Trace
from semantic_demo import fixture
from hybrid_creative import (CreativeSession, make_packet, validate_suggestion,
                             verify_applied, apply_suggestion, _selected_indices)
from evaluation.baseline import render_report


class HybridCreativeTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.x=fixture('synthetic','Test a clearer opening sentence.','Explore our sample guide today.')
        self.x.evidence['brief']='Synthetic brief only.'
        self.x.evidence['deliveries'][0]['video_segment_metrics']=[]
        self.plan=dict(case_id='synthetic',allocations_json=[dict(scope=dict(scope_id='market'),ad_variant_id='synthetic-ad',allocation_usd=40)],
            decision_metrics_json=[],creative_recommendations_json=[dict(ad_variant_id='synthetic-ad',source_id='synthetic-ad',element='lead sentence',
                reference='Explore our sample guide today.',proposed_change='Change the opening sentence.')],
            comparisons_json=[dict(status='proposed',comparison_id=None,arms=['current','lead sentence edit'],varied=['lead sentence — Change the opening sentence.'],
                held_fixed=['offer','CTA','audience','placement','budget','measurement window'],decision_rule='Only test when eligible.')],
            evidence_refs_json=[],rationale='Preserve budget and constraints.',unallocated_budget_usd=10)
        self.answer=dict(decision='suggest',source_id='synthetic-ad',evidence_kind='copy',evidence_index=0,
            quote='sample guide',observation='',element='lead sentence',proposed_change='Open with the words Explore the sample guide.',
            reason='Test whether a direct opening helps eligible readers.')
        self.review=dict(decision='accept',reason='The proposal keeps all controls.')
        self.stream=io.StringIO(); self.trace=Trace(self.stream,'synthetic')
        self.session=CreativeSession(2,self.root,permission_confirmed=True)

    def packet(self):
        return make_packet(self.x,self.plan,{},self.root)[0]

    def run_review(self,second=None):
        answers=iter([self.answer,second or self.review])
        def mock(prompt,schema,images,cache,validator,**kwargs):
            kwargs['on_usage'](dict(input_tokens=100,output_tokens=20))
            answer=next(answers); validator(answer)
            return dict(cached=False,answer=answer)
        with patch('hybrid_creative.run_batch',side_effect=mock):
            return self.session.refine(self.x,self.plan,{},self.root,self.trace)

    def test_explicit_permission(self):
        with self.assertRaises(ValueError): CreativeSession(2,self.root)

    def test_valid_edit_and_invariant_fields(self):
        revised,usage=self.run_review()
        self.assertNotEqual(revised,self.plan)
        self.assertEqual(usage['calls'],2)
        self.assertEqual(usage['input_tokens'],200)
        self.assertEqual(usage['output_tokens'],40)
        for k in ('allocations_json','decision_metrics_json','unallocated_budget_usd','evidence_refs_json','rationale'):
            self.assertEqual(revised[k],self.plan[k])
        a,b=revised['comparisons_json'][0],self.plan['comparisons_json'][0]
        self.assertEqual({k:v for k,v in a.items() if k!='varied'},{k:v for k,v in b.items() if k!='varied'})
        self.assertIn('sample guide',revised['creative_recommendations_json'][0]['reference'])
        self.trace.record('synthetic','creative_ai_applied',scope='future test edit only')
        events=[json.loads(line) for line in self.stream.getvalue().splitlines()]
        verify_applied(self.x,revised,{},self.root,events)
        revised['creative_recommendations_json'][0]['proposed_change']='Invented alteration'
        with self.assertRaises(ValueError): verify_applied(self.x,revised,{},self.root,events)

    def test_reviewer_disagreement_keeps_original(self):
        revised,usage=self.run_review(dict(decision='reject',reason='Unclear control.'))
        self.assertIs(revised,self.plan)
        self.assertEqual(usage['calls'],2)

    def test_unverified_source_quote_variable(self):
        for change in (dict(source_id='other'),dict(quote='invented'),dict(element='offer'),dict(evidence_index=1)):
            with self.assertRaises(ValueError): validate_suggestion(dict(self.answer,**change),self.packet())

    def test_no_funded_base_skips(self):
        self.plan['allocations_json']=[]
        with patch('hybrid_creative.run_batch') as mock:
            result,usage=self.session.refine(self.x,self.plan,{},self.root,self.trace)
        mock.assert_not_called(); self.assertIs(result,self.plan); self.assertEqual(usage['calls'],0)

    def test_guard_stops(self):
        with patch('hybrid_creative.run_batch',side_effect=RuntimeError('Included allowance guard failed')) as mock:
            for _ in range(2):
                result,usage=self.session.refine(self.x,self.plan,{},self.root,self.trace)
                self.assertIs(result,self.plan); self.assertEqual(usage['calls'],0)
            mock.assert_called_once()

    def test_unknown_usage_stops(self):
        def failed(*args,**kwargs):
            kwargs['on_usage'](None); raise RuntimeError('usage unavailable')
        with patch('hybrid_creative.run_batch',side_effect=failed):
            result,usage=self.session.refine(self.x,self.plan,{},self.root,self.trace)
        self.assertIs(result,self.plan); self.assertEqual(usage['unknown_usage'],1); self.assertTrue(self.session.stopped)

    def test_cache_usage(self):
        responses=[dict(cached=True,answer=a,usage=dict(input_tokens=100,output_tokens=20)) for a in (self.answer,self.review)]
        with patch('hybrid_creative.run_batch',side_effect=responses):
            result,usage=self.session.refine(self.x,self.plan,{},self.root,self.trace)
        self.assertNotEqual(result,self.plan); self.assertEqual(usage['cached_calls'],2); self.assertEqual(usage['calls'],0)

    def test_visual_and_playback_location(self):
        packet=self.packet()
        packet['images']=[dict(image_index=1,delivery='synthetic-event',card=2,ms=2000,windows=[[1000,3000]])]
        a=dict(self.answer,evidence_kind='image',evidence_index=1,quote='',observation='A blue icon appears centrally.')
        revised=apply_suggestion(self.plan,packet,a)
        self.assertIn('played interval 1000-3000 ms',revised['creative_recommendations_json'][0]['reference'])
        packet['images'][0]['ms']=3000
        with self.assertRaises(ValueError): validate_suggestion(a,packet)
        self.assertEqual(_selected_indices(12)[-1],11)

    def test_unserved_ocr_excluded(self):
        frames={'synthetic-event':[dict(ms=2000,ocr='unknown scene',card=1,served_window=False)]}
        p=make_packet(self.x,self.plan,frames,self.root)[0]
        self.assertEqual(p['observations'],[])

    def test_report_keeps_unresolved(self):
        rows=[dict(case_id='synthetic',verdict='unresolved',evidence='pass',reasoning='unresolved',decision='pass',errors=[],issues=['semantic review'])]
        report=render_report(rows,'test')
        self.assertIn('synthetic - unresolved',report)
        self.assertIn('semantic review',report)
        self.assertNotIn('synthetic - pass',report)

"""Synthetic fallback route tests; no network or contest data."""
import io,json,tempfile,unittest
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch
from api import Trace
from semantic_demo import fixture
from hybrid_creative import CreativeSession
from hybrid_review import prepare,validate,apply,verify,route

class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup); self.root=Path(temp.name)
        self.x=fixture('synthetic','Compare the test design.','Explore our sample guide today.')
        self.x.evidence['brief']='Synthetic brief only.'
        self.plan=dict(case_id='synthetic',allocations_json=[],decision_metrics_json=[],creative_recommendations_json=[],comparisons_json=[],evidence_refs_json=[],rationale='Hold pending evidence.',unallocated_budget_usd=50)
        self.issues=['local checks only, verify test design','creative_clearance']
        self.packet=prepare(self.x,self.plan,self.issues)[0]
        self.answer=dict(decision='suggest',topic='test design',evidence_index=1,quote='test design',question='Were the treatment and control assigned independently?')
    def test_route(self):
        self.assertEqual(route(self.issues),['test design','creative'])
        self.assertIsNone(prepare(self.x,self.plan,['unrelated']))
    def test_invariants(self):
        revised=apply(self.plan,self.packet,self.answer)
        self.assertEqual({k:v for k,v in revised.items() if k!='rationale'},{k:v for k,v in self.plan.items() if k!='rationale'})
        self.assertIn('not a verified finding',revised['rationale'])
    def test_bad_evidence(self):
        for fields in [dict(quote='invented'),dict(evidence_index=999),dict(topic='peer comparability'),dict(question='Launch now.')]:
            with self.assertRaises(ValueError): validate(dict(self.answer,**fields),self.packet)
    def run_mock(self,decision='accept'):
        stream=io.StringIO(); trace=Trace(stream,'synthetic'); session=CreativeSession(2,self.root,permission_confirmed=True)
        answers=iter([self.answer,dict(decision=decision,reason='Review result.')])
        def mock(prompt,schema,images,cache,validator,**kwargs):
            self.assertEqual(images,[]); kwargs['on_usage'](dict(input_tokens=10,output_tokens=5)); a=next(answers); validator(a); return dict(cached=False,answer=a)
        with patch('hybrid_creative.run_batch',side_effect=mock):
            revised,usage=session.refine(self.x,self.plan,{},self.root,trace,issues=self.issues)
        if revised is not self.plan: trace.record('synthetic','review_ai_applied',scope='unresolved review question only')
        trace.record('synthetic','evaluation',issues=self.issues)
        return revised,usage,[json.loads(l) for l in stream.getvalue().splitlines()]
    def test_replay_and_usage(self):
        p,u,e=self.run_mock(); self.assertEqual(u['calls'],2); self.assertEqual(u['input_tokens'],20); verify(self.x,p,e)
        p['rationale']+=' altered'; self.assertRaises(ValueError,verify,self.x,p,e)
    def test_rejection(self):
        p,u,e=self.run_mock('reject'); self.assertIs(p,self.plan); self.assertEqual(u['calls'],2)
    def test_flags_preserved(self):
        p,u,e=self.run_mock(); e[-1]['data']['issues']=[]; self.assertRaises(ValueError,verify,self.x,p,e)

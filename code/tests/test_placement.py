import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from datetime import date

from batch import checkpoint,restore
from experiment import schedule
from placement import match,duration,approvals
from production import encode
from reasoning import without_placement
from optimization import Problem, Option, Cap


class PlacementTests(unittest.TestCase):
    def test_loss_of_eligibility(self):
        a,b=("local","first"),("local","second")
        p=Problem(500,(Option(a,500,2),Option(b,350,1)),(Cap("shared",(a,b),300),))
        scenario=without_placement(p,a)
        self.assertEqual(scenario.amounts,{b:300})
        self.assertEqual(scenario.remaining,200)
        self.assertEqual(p.caps[0].members,(a,b))

    def setUp(self):
        self.rule="maximum 4-second video slot with order-ahead"
        self.clip=dict(segment_start_ms=1200,segment_end_ms=5200)
        self.bundle=dict(ad=dict(ad_copy="",cta="",media_path="clip"),
                         delivery=dict(scope_id="s",ad_id="a",delivery_id="d"),
                         video_segment_metrics=[self.clip])
        self.frame=dict(ocr="Order ahead",ms=1500,served_window=True)

    def test_inclusive(self):
        self.assertTrue(match(self.rule,self.bundle,[self.frame]))
        self.clip["segment_end_ms"]+=1
        self.assertIsNone(match(self.rule,self.bundle,[self.frame]))

    def test_unserved(self):
        self.assertIsNone(match(self.rule,self.bundle,[dict(self.frame,ms=5200)]))
        self.assertIsNone(match(self.rule,self.bundle,[dict(self.frame,served_window=False)]))

    def test_overlap(self):
        self.assertIsNone(duration([self.clip,dict(self.clip,segment_start_ms=2500)]))

    def test_gap(self):
        self.assertEqual(duration([self.clip,dict(segment_start_ms=6000,segment_end_ms=6100)]),4100)

    def test_destination(self):
        rule="provider and model"
        f=dict(card=1,ocr="By provider and model")
        self.assertIsNone(match(rule,self.bundle,[f]))
        self.bundle["ad"]["cta"]="Request a demo"
        self.assertIsNotNone(match(rule,self.bundle,[f]))

    def test_unreadable(self):
        self.assertIsNone(match("general engineering pdf",self.bundle,[dict(card=1,ocr=None)]))

    def test_conflicting_signoff(self):
        data=dict(scopes=[dict(scope_id="s",eligible=True)],limits=[
            dict(scope_id="s",ad_id="a",limit_id="a",reason=self.rule),
            dict(scope_id="s",ad_id="b",limit_id="b",reason="other")],
            deliveries=[self.bundle,dict(self.bundle,delivery=dict(scope_id="s",ad_id="b",delivery_id="e"))])
        self.assertFalse(approvals(data,{"d":[self.frame]}))

    def test_review_deadline(self):
        req=SimpleNamespace(question="Review is on May 5. Can we read out by that review?",as_of=date(2026,5,1))
        text=("Start May 2 and allow three days after delivery. "
              "Basic costs $20 total, needs 3 per arm, has 4 available per arm and delivers 4 per arm per day.")
        fields,_,_=schedule(req,[dict(reason=text)],20)
        self.assertFalse(fields["fits_deadline"])
        self.assertEqual(fields["result_date"],"2026-05-06")

    def test_checkpoint_integrity(self):
        plan=dict(case_id="test",allocations_json=[],decision_metrics_json=[],comparisons_json=[],
                  creative_recommendations_json=[],evidence_refs_json=[],unallocated_budget_usd=5,rationale="hold")
        event=dict(run_id="rev",case_id="test",step="evaluation",data=dict(plan=plan,verdict="REVIEW",issues=[]))
        result=dict(trace=json.dumps(event),row=encode(plan),issues=[],verdict="REVIEW",calls=0,input_tokens=0,output_tokens=0)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"checkpoint"
            checkpoint(path,result)
            self.assertEqual(restore(path,"test","rev"),result)
            self.assertIsNone(restore(path,"test","other"))
            path.write_text(path.read_text().replace("hold","changed"))
            self.assertIsNone(restore(path,"test","rev"))

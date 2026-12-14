import io
import unittest
from types import SimpleNamespace as Obj

from api import Trace
from experiment import creative, schedule, zero_gate
from placement import match
from production import correct
from review import inspect_test, block_review


class TargetedTests(unittest.TestCase):
    def setUp(self):
        self.req=Obj(question="Propose a follow-up A/B test. Keep the approved cue.",
                     objective="max_confirmed_outcomes",secondary_limit_pct=3,
                     secondary_operator="<=",secondary_metric="loss_rate",success_event="sale",budget_usd=20)
        self.b=dict(ad=dict(ad_id="a",ad_copy="Check fit. Choose a size.",cta="Go",media_path=None),
                    delivery=dict(delivery_id="d",scope_id="s"),video_segment_metrics=[])
        self.x=Obj(metrics=[],evidence=dict(request=self.req,limits=[],deliveries=[self.b],peers=[],
                   scopes=[dict(scope_id="s",eligible=True,max_spend_usd=20)]))
        self.plan=dict(case_id="synthetic",allocations_json=[],unallocated_budget_usd=20,
                       creative_recommendations_json=[],comparisons_json=[],evidence_refs_json=[])

    def test_conditional(self):
        changes,tests,_,flags,_=creative(self.x,{}, {},20)
        self.assertEqual(changes,[])
        self.assertTrue(flags)
        self.assertEqual(len(tests),1)
        self.plan["comparisons_json"]=tests
        inspect_test(self.x,self.plan)
        self.assertNotIn("fits_budget",tests[0])

    def test_independent_rejection(self):
        tests=creative(self.x,{}, {},20)[1]
        tests[0]["held_fixed"].remove("CTA")
        with self.assertRaisesRegex(ValueError,"test controls"):
            inspect_test(self.x,dict(self.plan,comparisons_json=tests))

    def test_repair(self):
        trace=Trace(io.StringIO(),"unit")
        correct(self.plan,self.x,Obj(plan=None),trace,lambda:inspect_test(self.x,self.plan))
        self.assertEqual(trace.stream.getvalue().count("targeted_retry"),1)
        self.assertEqual(self.plan["allocations_json"],[])

    def test_confirmed_gate(self):
        self.req.question="Recommend a test for ad_1 only if there is a settled count of zero."
        self.x.metrics=[Obj(ad_id="ad_1",scope_id="s",delivery_id="d",outcomes=None,outcome_report=Obj(status="pending"))]
        self.assertFalse(zero_gate(self.x)[0])
        self.assertFalse(creative(self.x,{}, {},20)[1])
        self.x.metrics[0].outcomes=0
        self.x.metrics[0].outcome_report.status="confirmed"
        self.assertTrue(zero_gate(self.x)[0])

    def test_booking_fee(self):
        self.assertEqual(schedule(self.req,[dict(reason="Block, not a per-arm test fee.")],20),({},"",[]))

    def test_signed_choice(self):
        self.req.question="No partial blocks."
        self.x.evidence["limits"]=[dict(scope_id="s",ad_id="a",max_spend_usd=10,remaining_capacity=None,
            reason="Indivisible booking $10 total, not a per-arm test fee.")]
        self.x.metrics=[Obj(scope_id="s",ad_id="a",outcomes=3,spend=5,meets_limit=True,outcome_report=Obj(status="confirmed"))]
        self.plan.update(allocations_json=[dict(scope=dict(scope_id="s"),ad_variant_id="a",allocation_usd=10)],
                         unallocated_budget_usd=10)
        self.assertTrue(block_review(self.x,self.plan))
        self.plan["allocations_json"][0]["allocation_usd"]=9
        self.assertFalse(block_review(self.x,self.plan))

    def test_unsupported_sequence_rule_stays_open(self):
        self.b["video_segment_metrics"]=[dict(segment_start_ms=100,segment_end_ms=2100)]
        frames=[dict(ms=200,served_window=True,ocr="Explore the sample"),
                dict(ms=1400,served_window=True,ocr="View the complete guide")]
        self.assertIsNone(match("show the welcome before the guide",self.b,frames))
        frames[1]["ms"]=101
        self.assertIsNone(match("show the welcome before the guide",self.b,frames))

    def test_unsupported_multi_frame_rule_stays_open(self):
        self.b["video_segment_metrics"]=[dict(segment_start_ms=0,segment_end_ms=4000)]
        frames=[dict(ms=200,served_window=True,ocr="Basic plan"),dict(ms=900,served_window=True,ocr="See terms")]
        self.assertIsNone(match("show the complete plan terms across the sequence",self.b,frames))
        frames[1]["ocr"]="Read all terms"
        self.assertIsNone(match("show the complete plan terms across the sequence",self.b,frames))

    def test_review_is_not_proposal(self):
        self.req.question="Review the proposed creative edit."
        self.assertFalse(creative(self.x,{}, {},20)[1])

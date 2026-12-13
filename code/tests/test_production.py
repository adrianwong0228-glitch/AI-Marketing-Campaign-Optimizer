import io
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock
from api import Trace
from audit import audit_bounds
from experiment import schedule
from media import sample_windows
from production import correct
from reasoning import clearance


class LocalTests(unittest.TestCase):
    def test_two_repairs(self):
        trace=Trace(io.StringIO(),"mock")
        check=Mock(side_effect=ValueError("budget reconciliation"))
        booking=SimpleNamespace(plan=SimpleNamespace(remaining=500))
        with self.assertRaises(ValueError):
            correct({"case_id":"test"},None,booking,trace,check)
        self.assertEqual(check.call_count,3)
        self.assertEqual(trace.stream.getvalue().count("targeted_retry"),2)

    def test_unrepairable(self):
        check=Mock(side_effect=ValueError("unknown source"))
        with self.assertRaises(ValueError):
            correct({},None,None,None,check)
        check.assert_called_once()

    def test_cost(self):
        r=SimpleNamespace(question="$17 of media per arm plus a one-time $3 setup fee")
        fields,_,_=schedule(r,[],36)
        self.assertEqual(fields["estimated_cost_usd"],37)
        self.assertFalse(fields["fits_budget"])

    def test_slot(self):
        r=SimpleNamespace(question="Report by March 17",as_of=date(2026,3,12))
        text=("Start March 14 and allow two more days after delivery. "
              "Large costs $30 total, needs 12 per arm, has 18 available per arm and delivers 9 per arm per day. "
              "Small costs $22 total, needs 8 per arm, has 12 available per arm and delivers 9 per arm per day.")
        fields,_,_=schedule(r,[dict(reason=text)],31)
        self.assertEqual(fields["sample_size_per_arm"],8)
        self.assertTrue(fields["fits_deadline"])

    def test_discontinuous_clip(self):
        times,_=sample_windows([dict(segment_start_ms=i,segment_end_ms=i+700) for i in (500,4500)],6000)
        self.assertTrue(times)
        self.assertTrue(all(500<=t<1200 or 4500<=t<5200 for t in times))

    def test_audit(self):
        req=SimpleNamespace(question=("Fixed 50-checkout cohort: 47 have been adjudicated. "
            "Each unresolved checkout can add at most one misroute. Denominator stays 50. "
            "Records 1 misroutes among the 47 adjudicated. Worst-case."),
            secondary_operator="<=",secondary_limit_pct=6)
        self.assertEqual(audit_bounds(req),(1,4,50,2))
        req.question=req.question.replace("stays 50","may change")
        self.assertIsNone(audit_bounds(req))

    def test_clearance(self):
        r=SimpleNamespace(question="Placement approval requires the shipped creative to use blue text proof with no price.")
        d=dict(scopes=[dict(scope_id="local",eligible=True)],deliveries=[
            dict(ad=dict(ad_id=word,ad_copy=word,media_path=None),delivery=dict(scope_id="local",delivery_id=word))
            for word in ["blue","blue price"]])
        self.assertEqual(list(clearance(r,d,{})),["blue"])

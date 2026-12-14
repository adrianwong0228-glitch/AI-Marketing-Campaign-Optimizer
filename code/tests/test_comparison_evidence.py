"""Synthetic regression tests; never call an AI provider or read scored answers."""
import csv
import io
import unittest
from dataclasses import replace
from fractions import Fraction

from api import Analysis
from batch import serialize_csv
from comparison_evidence import enrich_comparisons, verify_comparison_details, pooling_supported
from contract import HEADER, decode
from experiment import creative
from metrics import calculate
from production import encode
from reasoning import comparisons
from review import inspect_test
from test_foundation import REQ, bundle, quality, report


def example(*, conflict=False, context_change=False, pending=False, two_creative_changes=False):
    req = replace(REQ, question="Compare the completed test and recommend next spend.")
    scopes, bundles = [], []
    for i, count in enumerate((5, 10)):
        did, scope, ad = f"demo-delivery-{i}", f"demo-scope-{i}", f"demo-ad-{i}"
        scopes.append(dict(scope_id=scope, case_id=req.case_id, eligible=True, max_spend_usd=100,
                           country="US", region="West", audience="adults", platform="web", channel="feed",
                           device="phone", os="web", language="en", age_band="adult"))
        if context_change and i:
            scopes[-1]["audience"] = "different cohort"
        b = bundle(ad=dict(ad_id=ad, campaign_id=req.campaign_id, ad_source="campaign",
                           ad_copy=("Try the product today." if i==0 else "Free trial. Try the product today."),
                           cta="Join" if not (two_creative_changes and i) else "Buy", media_path=None),
                   delivery=dict(delivery_id=did, ad_id=ad, scope_id=scope, spend_usd=20,
                                 delivery_date="2026-01-03"),
                   outcome_reports=[report(delivery_id=did, report_id=f"out-{i}",
                                           count=None if pending and i else count,
                                           settles_on="2026-01-12" if pending and i else None)],
                   secondary_reports=[quality(delivery_id=did, report_id=f"quality-{i}",
                                               numerator=i+1, denominator=20)],
                   ab_tests=[dict(comparison_id="test", arm_id=f"arm-{i}", delivery_id=did,
                                  assignment_method="Not randomized; overlapping subjects" if conflict and i else
                                  "Subjects were randomized into mutually exclusive arms.",
                                  changed_element="Opening copy", held_fixed="Audience, offer and placement",
                                  reported_on="2026-01-10")], video_segment_metrics=[])
        bundles.append(b)
    return Analysis(dict(request=req, scopes=scopes, deliveries=bundles, peers=[], limits=[]),
                    [calculate(req, b) for b in bundles])


def result(x, frames=None):
    _, cs, _ = comparisons(x)
    return enrich_comparisons(x, cs, {("demo-scope-1", "demo-ad-1"): 5000}, frames)[0]


class ComparisonEvidenceTests(unittest.TestCase):
    def test_numeric_and_copy_contrast(self):
        x = example()
        c = result(x)
        self.assertIn("loss 5 percentage points", c["finding"])
        self.assertIn("cost_per_outcome -2", c["finding"])
        self.assertIn("Free trial.", c["finding"])
        self.assertIn("demo-ad-1/demo-scope-1 USD 50", c["finding"])
        self.assertTrue(verify_comparison_details(x, c, {("demo-scope-1", "demo-ad-1"): 5000}))

    def test_wrong_numbers_rejected(self):
        x = example()
        c = result(x)
        c["finding"] = c["finding"].replace("Arm check arm-1: spend USD 20, sale 10", "Arm check arm-1: spend USD 20, sale 99")
        with self.assertRaisesRegex(ValueError, "numeric mismatch"):
            verify_comparison_details(x, c, {("demo-scope-1", "demo-ad-1"): 5000})

    def test_wrong_control_rejected(self):
        x = example()
        c = result(x)
        c["held_fixed"] = ["different controls"]
        with self.assertRaisesRegex(ValueError, "controls mismatch"):
            verify_comparison_details(x, c, {("demo-scope-1", "demo-ad-1"): 5000})

    def test_confounded_or_mismatched_context(self):
        for x in (example(conflict=True), example(context_change=True)):
            c = result(x)
            self.assertIn("Descriptive contrast only", c["finding"])
            self.assertFalse(verify_comparison_details(x, c, {("demo-scope-1", "demo-ad-1"): 5000}))

    def test_multifactor_creative_not_isolated(self):
        x = example(two_creative_changes=True)
        c = result(x)
        self.assertIn("Observed creative differences: ad_copy, cta", c["finding"])
        self.assertIn("Descriptive contrast only", c["finding"])

    def test_pending_never_claimed_as_confirmed(self):
        x = example(pending=True)
        c = result(x)
        self.assertIn("Arm check arm-1: no verified aggregate", c["finding"])
        self.assertFalse(verify_comparison_details(x, c, {("demo-scope-1", "demo-ad-1"): 5000}))

    def test_negative_dedup_never_pools(self):
        self.assertTrue(pooling_supported([dict(assignment_method="Roster passed deduplication. Disjoint subjects.")]))
        self.assertFalse(pooling_supported([dict(assignment_method="Not disjoint subjects.")]))
        self.assertFalse(pooling_supported([dict(assignment_method="Disjoint subjects."),
                                           dict(assignment_method="Repeat shoppers.")]))
        self.assertFalse(pooling_supported([dict(assignment_method="Not randomized; disjoint subjects.")]))

    def test_false_visual_evidence_rejected(self):
        x = example()
        x.evidence["deliveries"][0]["video_segment_metrics"] = [dict(segment_start_ms=1000, segment_end_ms=2000)]
        frames = {"demo-delivery-0": [dict(ms=1500, served_window=True, ocr="Join today"),
                                     dict(ms=4000, served_window=True, ocr="Not delivered")]}
        c = result(x, frames)
        self.assertIn("1500 ms of original asset: 'Join today'", c["finding"])
        self.assertNotIn("Not delivered", c["finding"])
        c["finding"] = c["finding"].replace("'Join today'", "'Invented caption'")
        with self.assertRaisesRegex(ValueError, "creative evidence mismatch"):
            verify_comparison_details(x, c, {("demo-scope-1", "demo-ad-1"): 5000}, frames)

    def test_no_ineligible_test_base(self):
        x = example()
        x.evidence["request"] = replace(x.evidence["request"], question="Propose a follow-up test.")
        for scope in x.evidence["scopes"]:
            scope["eligible"] = False
        changes, tests, _, issues, _ = creative(x, {}, {}, 100)
        self.assertFalse(changes)
        self.assertEqual(len(tests),1)
        self.assertIn("No spend or launch",tests[0]["decision_rule"])
        inspect_test(x,dict(comparisons_json=tests,allocations_json=[],creative_recommendations_json=[]))
        self.assertIn("no eligible creative base", issues)

    def test_no_unsupported_video_move(self):
        x = example()
        x.evidence["request"] = replace(x.evidence["request"], question="Propose a test of the video opening using the cue 'View examples'.")
        b = x.evidence["deliveries"][0]
        b["video_segment_metrics"] = [dict(segment_start_ms=0, segment_end_ms=1000, playbacks_at_start=10, cta_clicks=1, segment_report_id="first"),
                                     dict(segment_start_ms=1000, segment_end_ms=2000, playbacks_at_start=8, cta_clicks=2, segment_report_id="second")]
        f = dict(ms=1300, served_window=True, ocr="unrelated", card=1, width=100, height=100)
        changes, tests, _, issues, _ = creative(x, {"demo-delivery-0":[f]}, {}, 100)
        self.assertIn("opening cue not established by sampled frames", issues)
        self.assertNotIn("Move this later shot", str(changes))
        f["ocr"] = "View examples"
        changes, tests, _, issues, _ = creative(x, {"demo-delivery-0":[f]}, {}, 100)
        self.assertIn("Move this later shot", str(changes))

    def test_lf_output(self):
        plan = dict(case_id="demo", allocations_json=[], unallocated_budget_usd=5,
                    decision_metrics_json=[], creative_recommendations_json=[], comparisons_json=[],
                    evidence_refs_json=[], rationale="hold funds")
        text = serialize_csv([encode(plan)])
        self.assertNotIn("\r", text)
        reader = csv.DictReader(io.StringIO(text))
        self.assertEqual(tuple(reader.fieldnames), HEADER)
        self.assertEqual(decode(next(reader)), plan)


if __name__ == "__main__":
    unittest.main()

import unittest
from dataclasses import replace
from fractions import Fraction

from api import Analysis, Archive, EvidenceAPI
from eligibility import screen
from metrics import calculate
from test_foundation import REQ, bundle, quality


def example(cap=None, limit=None, **changes):
    scope = dict(scope_id="s", case_id=REQ.case_id, eligible=1, max_spend_usd=cap)
    data = dict(request=REQ, scopes=[scope], limits=[limit] if limit else [])
    return Analysis(data, [calculate(REQ, bundle(**changes))])


class ScreeningTests(unittest.TestCase):
    def test_null_cap_and_threshold_equality(self):
        check, = screen(example())
        self.assertIsNone(check.scope_cap)
        self.assertEqual(check.upper_bound, REQ.budget_usd)
        self.assertFalse(check.blockers)

    def test_closed_scope_and_ad(self):
        limit = dict(scope_id="s", ad_id="a", max_spend_usd=0, limit_id="closed",
                     remaining_capacity=0, reason="Closed")
        check, = screen(example(0, limit))
        self.assertEqual(check.upper_bound, 0)
        self.assertIn("scope_closed", check.blockers)
        self.assertIn("ad_closed", check.blockers)
        self.assertIn("no_capacity", check.blockers)
        self.assertIn("closed", check.sources)

    def test_repeated_placement(self):
        analysis = example(20.15)
        analysis.metrics.append(replace(analysis.metrics[0], delivery_id="another"))
        for check in screen(analysis):
            self.assertIn("reconcile_deliveries", check.review)
            self.assertEqual(check.upper_bound, Fraction("20.15"))

    def test_pending_and_failed_quality(self):
        for row, reason in [(quality(numerator=2), "secondary_failed"),
                            (quality(numerator=None, settles_on="2026-01-12"), "secondary_pending")]:
            check, = screen(example(50, secondary_reports=[row]))
            self.assertIn(reason, check.blockers)

    def test_all_requests(self):
        api = EvidenceAPI(Archive())
        for key, req in api.archive.requests.items():
            analysis = api.analyze(key)
            checks = screen(analysis)
            self.assertEqual(len(checks), len(analysis.metrics))
            for check in checks:
                self.assertLessEqual(check.upper_bound, req.budget_usd)
                self.assertIn(check.placement[0], check.sources)
                if check.ad_cap is not None:
                    self.assertLessEqual(check.upper_bound, check.ad_cap)

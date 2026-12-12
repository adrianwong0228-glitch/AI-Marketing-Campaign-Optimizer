import json
import unittest
from dataclasses import replace
from fractions import Fraction
from unittest.mock import patch

from api import EvidenceAPI
from archive import Archive, Request, current_limits
from contract import HEADER, decision_metric, decode
from metrics import calculate, rate_scenario, resolve
from test_foundation import REQ, bundle, quality, report
from verify import verify_all


class ProvenanceTests(unittest.TestCase):
    def test_signed_and_unsigned_order(self):
        rows = [report(report_id="draft", measurement_definition="Unsigned provisional count"),
                report(report_id="final", measurement_definition="Signed reconciliation"),
                report(report_id="future", reported_on="2026-01-11")]
        for history in (rows, rows[::-1]):
            obs = resolve(REQ, history, "d")
            self.assertEqual(obs.row["report_id"], "final")
            self.assertEqual([key for key, _ in obs.excluded], ["draft"])

    def test_superseded_conflicts_do_not_block_current_limit(self):
        old = dict(scope_id="s", ad_id="a", effective_on="2026-01-02", reported_on="2026-01-02")
        latest = dict(old, reported_on="2026-01-09")
        for rows in ([old, old, latest], [latest, old, old]):
            self.assertEqual(current_limits(rows, REQ.as_of), [latest])
        with self.assertRaises(ValueError):
            current_limits([latest, latest], REQ.as_of)

    def test_schema_rejects_invalid_objective(self):
        row = dict(vars(REQ), objective="clicks", as_of="2026-01-10", decision_deadline="2026-01-12")
        with self.assertRaises(ValueError):
            Request.parse(row)

    def test_pending_wire_record(self):
        result = calculate(REQ, bundle(secondary_reports=[quality(settles_on="2026-01-12")]))
        entry = decision_metric(REQ, result)
        self.assertIsNone(entry["secondary"]["numerator"])
        self.assertIsNone(entry["secondary"]["meets_limit"])
        row = dict.fromkeys(HEADER, "[]")
        row.update(case_id=REQ.case_id, decision_metrics_json=json.dumps([entry]),
                   unallocated_budget_usd="100", rationale="Await review.")
        self.assertEqual(decode(row)["decision_metrics_json"], [entry])
        with self.assertRaises(ValueError):
            decision_metric(replace(REQ, case_id="another"), result)

    def test_sensitivity_preserves_measured_pass(self):
        for operator, delta in [("<=", 1), (">=", -1)]:
            req = replace(REQ, secondary_operator=operator)
            result = calculate(req, bundle())
            scenario = rate_scenario(req, result, delta)
            self.assertFalse(scenario.hypothetical_pass)
            self.assertEqual(scenario.observed_headroom_pp, 0)
            self.assertEqual(scenario.hypothetical_rate, 10 + 10 * delta)
            self.assertTrue(result.meets_limit)
            self.assertEqual(result.secondary, Fraction(10))

    def test_invalid_scenario(self):
        with self.assertRaises(ValueError):
            rate_scenario(REQ, calculate(REQ, bundle()), -2)
        with self.assertRaises(ValueError):
            rate_scenario(REQ, calculate(REQ, bundle(secondary_reports=[])), 1)


class IndependentVerificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = EvidenceAPI(Archive())

    def test_sql_replay(self):
        self.assertEqual(verify_all(self.api), len(self.api.archive.requests))

    def test_detects_corrupted_history(self):
        analysis = self.api.analyze(next(iter(self.api.archive.requests)))
        analysis.evidence["deliveries"][0]["outcome_reports"].clear()
        with patch.object(self.api, "analyze", return_value=analysis):
            with self.assertRaisesRegex(ValueError, "history mismatch"):
                verify_all(self.api)

    def test_detects_corrupted_rate(self):
        analysis = self.api.analyze(next(iter(self.api.archive.requests)))
        analysis.metrics[0] = replace(analysis.metrics[0], secondary=Fraction(-1))
        with patch.object(self.api, "analyze", return_value=analysis):
            with self.assertRaisesRegex(ValueError, "secondary mismatch"):
                verify_all(self.api)

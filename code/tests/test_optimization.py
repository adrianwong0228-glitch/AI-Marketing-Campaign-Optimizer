import io
import itertools
import json
import random
import unittest
from dataclasses import replace
from fractions import Fraction

from allocation_check import verify_allocation, verify_source_limits
from api import Analysis, EvidenceAPI, Trace
from archive import Archive
from budget import build, optimize, shared_terms, what_if_budget
from diagnostics import compare_samples
from metrics import calculate
from optimization import Cap, Option, Plan, Problem, cents, solve
from test_foundation import REQ, bundle, quality, report

A, B, C = (("market", name) for name in "abc")


def synthetic(req=REQ, *, price=None, capacity=None, reason="", rows=None, count=3):
    source = bundle(secondary_reports=rows or [quality()], outcome_reports=[report(count=count)], ab_tests=[])
    limit = dict(scope_id="s", ad_id="a", limit_id="approval", max_spend_usd=price,
                 reported_on="2026-01-09", effective_on="2026-01-09",
                 remaining_capacity=capacity, reason=reason)
    limits = [limit] if reason or capacity is not None or price is not None else []
    data = dict(request=req, limits=limits, limit_history=limits, deliveries=[source], peers=[],
                scopes=[dict(scope_id="s", case_id=req.case_id, eligible=1, max_spend_usd=80)])
    return Analysis(data, [calculate(req, source, limits)])


class SolverTests(unittest.TestCase):
    def checked(self, p, method):
        plan = solve(p)
        self.assertEqual(plan.algorithm, method)
        verify_allocation(p, plan)
        return plan

    def test_greedy_exact_ties(self):
        p = Problem(101, (Option(B, 55, 2), Option(A, 61, 2), Option(C, 10, -1)))
        self.assertEqual(self.checked(p, "greedy").amounts, {A: 61, B: 40})

    def test_overlapping_caps_defeat_greedy(self):
        # Greedy spends ten on A for 100. B+C each earn 60 and fit together.
        p = Problem(20, (Option(A, 10, 10), Option(B, 10, 6), Option(C, 10, 6)),
                    (Cap("first", (A, B), 10), Cap("second", (A, C), 10)))
        self.assertEqual(self.checked(p, "lp").amounts, {B: 10, C: 10})
        with self.assertRaisesRegex(ValueError, "Better"):
            verify_allocation(p, Plan("greedy", "optimal", {A: 10}, 10, Fraction(100)))

    def test_fractional_cent_fallback(self):
        p = Problem(3, tuple(Option(k, 1, 1) for k in (C, B, A)),
                    tuple(Cap(str(i), pair, 1) for i, pair in enumerate(itertools.combinations((A,B,C), 2))))
        self.assertEqual(self.checked(p, "milp").amounts, {A: 1})

    def test_lp_ties_are_stable(self):
        for order in [(A, B), (B, A)]:
            p = Problem(30, tuple(Option(k, 20, 1) for k in order), (Cap("shared", order, 21),))
            self.assertEqual(self.checked(p, "lp").amounts, {A: 20, B: 1})

    def test_fixed_blocks(self):
        p = Problem(100, (Option(A, 100, 10, 60), Option(B, 100, 9, 50), Option(C, 100, 9, 50)))
        self.assertEqual(self.checked(p, "milp").amounts, {B: 50, C: 50})

    def test_exclusive_options_and_unaffordable_block(self):
        p = Problem(100, (Option(A, 100, 2, 55, "one"), Option(B, 100, 3, 40, "one"),
                          Option(C, 100, 99, 101)))
        plan = self.checked(p, "milp")
        self.assertEqual(plan.amounts, {B: 40})
        self.assertEqual(plan.remaining, 60)
        with self.assertRaisesRegex(ValueError, "exclusive"):
            verify_allocation(p, replace(plan, amounts={A: 55, B: 40}, remaining=5))

    def test_missing_gain_preserves_money(self):
        p = Problem(100, (Option(A, 50, -1), Option(B, 30, 0)))
        self.assertEqual(self.checked(p, "hold").remaining, 100)

    def test_exact_money(self):
        self.assertEqual(cents("15.07"), 1507)
        with self.assertRaises(ValueError):
            cents("1.002")
        p = Problem(110, (Option(A, 80, 1),))
        with self.assertRaisesRegex(ValueError, "reconciliation"):
            verify_allocation(p, replace(solve(p), remaining=29))

    def test_exhaustive_oracle(self):
        rng = random.Random(17)
        for iteration in range(60):
            opts = tuple(Option(k, rng.randint(1, 6), Fraction(rng.randint(1, 9), rng.randint(1, 5)),
                                rng.choice([None, None, 2, 4]) if iteration % 2 else None,
                                "one" if iteration % 3 == 0 and k != B else None) for k in (A, B, C))
            caps = (Cap("left", (A,B), rng.randint(2,8)), Cap("right", (B,C), rng.randint(2,8)))
            p = Problem(rng.randint(3, 12), opts, caps)
            feasible = []
            for amounts in itertools.product(*(range(o.cap + 1) for o in opts)):
                x, y, z = amounts
                if x+y > caps[0].amount or y+z > caps[1].amount or sum(amounts) > p.budget:
                    continue
                if iteration % 3 == 0 and x and z:
                    continue
                if any(o.price and n not in (0, o.price) for o,n in zip(opts, amounts)):
                    continue
                feasible.append((sum(n*o.gain for o,n in zip(opts, amounts)), amounts))
            plan = solve(p)
            verify_allocation(p, plan)
            self.assertEqual((plan.value, tuple(plan.amounts.get(o.key,0) for o in opts)), max(feasible))


class BookingTests(unittest.TestCase):
    def test_source_detects_missing_limit(self):
        analysis = synthetic(price=30)
        analysis.evidence["limits"] = []
        plan = solve(build(analysis).problem)
        with self.assertRaisesRegex(ValueError, "Ad spending"):
            verify_source_limits(analysis, plan)

    def test_source_rejects_changed_secondary(self):
        analysis = synthetic()
        plan = solve(build(analysis).problem)
        analysis.metrics[0].secondary_report.row["numerator"] = 2
        with self.assertRaisesRegex(ValueError, "Protected metric"):
            verify_source_limits(analysis, plan)

    def test_shared_terms_cutoff(self):
        req = replace(REQ, question="Shared cap covers ad_1 and ad_2 together. "
                      "Shared cap published and effective on 2026-01-11 is $9. "
                      "Shared cap published and effective on 2026-01-10 was $8.25.")
        self.assertEqual(shared_terms(req)[1], 825)
        with self.assertRaises(ValueError):
            shared_terms(replace(req, question="Shared cap applies."))

    def test_capacity_and_reduced_budget(self):
        booking = build(synthetic(capacity=2, price=45))
        self.assertEqual(solve(booking.problem).amounts, {("s", "a"): 670})
        self.assertEqual(what_if_budget(booking, "5.10").amounts, {("s", "a"): 510})
        self.assertEqual(booking.problem.budget, 10000)
        self.assertFalse(booking.sensitivity["d"].hypothetical_pass)

    def test_pending_and_zero(self):
        for analysis in (synthetic(rows=[quality(numerator=None, settles_on="2026-01-12")]),
                         synthetic(count=0), synthetic(capacity=0, price=50)):
            self.assertEqual(solve(build(analysis).problem).remaining, 10000)

    def test_minimum_evidence(self):
        req = replace(REQ, question="Require at least 4 confirmed outcomes before funding an unproven option.")
        self.assertFalse(build(synthetic(req)).problem.options)

    def test_missing_clearance(self):
        self.assertTrue(build(synthetic(reason="Verify an unknown business condition", price=80)).unresolved)

    def test_secondary_safety_gate(self):
        req = replace(REQ, question="Require zero live-mode misroutes.")
        other = quality(metric="live_mode_misrouting_rate", numerator=1, report_id="extra")
        booking = build(synthetic(req, rows=[quality(), other]))
        self.assertIn("extra", booking.checks[0].sources)
        self.assertFalse(booking.problem.options)

    def test_net_and_count_projection(self):
        req = replace(REQ, objective="net_value", incentive_cost_usd=Fraction("0.50"),
                      question="Full-budget alternatives.", budget_usd=Fraction(20))
        booking = build(synthetic(req, price=20, reason="Signed account finance terms for this full $20 booking. "
                                  "Contribution is $8.50 per qualifying order. This reservation only."))
        self.assertEqual(solve(booking.problem).value, 20)
        req = replace(REQ, objective="max_confirmed_outcomes", question="No partial blocks.")
        booking = build(synthetic(req, price=20, reason="Signed indivisible booking for the next flight: $20 total."))
        self.assertEqual(solve(booking.problem).value, 5)

    def test_sample_agreement(self):
        report = compare_samples()
        self.assertEqual(report["total"], 37)
        self.assertFalse(report["mismatches"])

    def test_trace(self):
        stream = io.StringIO()
        api = EvidenceAPI(Archive(sample=True), Trace(stream, "synthetic-run"))
        optimize(api, next(iter(api.archive.requests)))
        event = json.loads(stream.getvalue().splitlines()[-1])
        self.assertEqual(event["step"], "budget")
        for key in ("algorithm", "constraints", "status", "objective_value", "evidence", "sensitivity"):
            self.assertIn(key, event["data"])

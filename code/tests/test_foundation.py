import csv
import io
import json
import sqlite3
import unittest
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import date
from fractions import Fraction

from api import EvidenceAPI, Trace
from archive import DATA, Archive, Request, connect, current_limits
from contract import HEADER, decode
from metrics import calculate, pool_observations, primary_value, reservation_value, resolve

REQ = Request("request", "campaign", "", date(2026, 1, 10), date(2026, 1, 12),
              Fraction(100), "cost_per_outcome", "sale", None, None, "loss", "<=", Fraction(10))


def report(**fields):
    return dict(dict(delivery_id="d", report_id="r", event="sale", stage="outcome", count=3,
                     reported_on="2026-01-10", settles_on=None, measurement_definition=None), **fields)


def quality(**fields):
    return report(**dict(dict(metric="loss", numerator=1, denominator=10, window_days=7), **fields))


def bundle(**fields):
    return dict(dict(ad=dict(ad_id="a", campaign_id="campaign", ad_source="campaign"),
                     delivery=dict(ad_id="a", delivery_id="d", scope_id="s", spend_usd=10.05,
                                   delivery_date="2026-01-03"),
                     outcome_reports=[report()], secondary_reports=[quality()]), **fields)


class TemporalTests(unittest.TestCase):
    def test_future_publication(self):
        result = resolve(REQ, [report(reported_on="2026-01-11")], "d")
        self.assertEqual(result.status, "unavailable")
        self.assertIsNone(result.row)

    def test_signed_replacement_and_dashboard(self):
        old = report(reported_on="2026-01-05", count=15)
        correction = report(count=7, reported_on="2026-01-08",
                            measurement_definition="Signed review replacing the cumulative snapshot. Exclusions include an incomplete sample row.")
        dashboard = report(count=22, measurement_definition="Operational dashboard export. Rolling submissions.")
        result = resolve(REQ, [dashboard, old, correction], "d")
        self.assertEqual((result.status, result.row["count"]), ("confirmed", 7))
        self.assertEqual(resolve(replace(REQ, as_of=date(2026, 1, 7)),
                                 [old, correction], "d").row["count"], 15)

    def test_latest_cumulative_not_sum(self):
        rows = [report(count=7), report(count=5, reported_on="2026-01-09")]
        self.assertEqual(resolve(REQ, rows, "d").row["count"], 7)

    def test_independent_observations(self):
        rows = [report(), report(delivery_id="other", count=9)]
        self.assertEqual([resolve(REQ, rows, k).row["count"] for k in ("d", "other")], [3, 9])

    def test_ambiguous(self):
        self.assertEqual(resolve(REQ, [report(), report(count=1)], "d").status, "unavailable")

    def test_pending_and_deadline(self):
        for day, expected in [(12, True), (13, False)]:
            pending = report(settles_on=f"2026-01-{day}", count=None)
            later = report(reported_on=f"2026-01-{day}", count=0)
            result = resolve(REQ, [later, pending], "d")
            self.assertEqual((result.status, result.review_by_deadline), ("pending", expected))
            self.assertIsNone(result.row["count"])
            settled = resolve(replace(REQ, as_of=date(2026, 1, day)), [later, pending], "d")
            self.assertEqual((settled.status, settled.row["count"]), ("confirmed", 0))

    def test_later_pending_secondary_supersedes_old(self):
        rows = [quality(reported_on="2026-01-08"), quality(numerator=None, settles_on="2026-01-11")]
        result = calculate(REQ, bundle(secondary_reports=rows))
        self.assertIsNone(result.meets_limit)
        self.assertEqual(result.secondary_report.status, "pending")

    def test_effective_and_published(self):
        base = dict(scope_id="s", ad_id="a", effective_on="2026-01-08", reported_on="2026-01-08")
        revised = dict(base, effective_on="2026-01-10", reported_on="2026-01-10", max_spend_usd=0)
        rows = [revised, base, dict(base, reported_on="2026-01-11"), dict(base, effective_on="2026-01-11")]
        self.assertEqual(current_limits(rows, REQ.as_of), [revised])

    def test_attribution_filter(self):
        rows = [report(event="other"), report(stage="funnel"), report(delivery_id="foreign")]
        res = calculate(REQ, bundle(outcome_reports=rows, secondary_reports=[quality(metric="other")]))
        self.assertIsNone(res.primary)
        self.assertIsNone(res.meets_limit)
        self.assertNotIn("r", res.sources)

    def test_reject_invalid_delivery(self):
        for key, value in [("ad_id", "other"), ("delivery_date", "2026-01-11")]:
            data = bundle()
            data["delivery"][key] = value
            with self.assertRaises(ValueError):
                calculate(REQ, data)


class MetricTests(unittest.TestCase):
    def test_disjoint_totals(self):
        first = calculate(REQ, bundle())
        second = bundle(outcome_reports=[report(delivery_id="new", count=7)],
                        secondary_reports=[quality(delivery_id="new", numerator=1, denominator=30)])
        second["delivery"]["delivery_id"] = "new"
        other = calculate(REQ, second)
        result = pool_observations(REQ, [first, other], independent=True)
        self.assertEqual(result["primary"], Fraction("2.01"))
        self.assertEqual(result["secondary"], 5)
        with self.assertRaises(ValueError):
            pool_observations(REQ, [first, first], independent=True)
        with self.assertRaises(ValueError):
            pool_observations(REQ, [first, other])

    def test_dated_contribution(self):
        data = bundle()
        data["ad"]["ad_id"] = data["delivery"]["ad_id"] = "ad_10000"
        req = replace(REQ, objective="net_value", question=(
            "Contribution terms published and effective on 2026-01-08 are $4.50 for ad_10000. "
            "Contribution terms published and effective on 2026-01-11 are $77 for ad_10000."))
        self.assertEqual(calculate(req, data).primary, Fraction("3.45"))

    def test_exact_ratio_and_equality(self):
        result = calculate(REQ, bundle())
        self.assertEqual(result.primary, Fraction(335, 100))
        self.assertEqual(result.secondary, 10)
        self.assertTrue(result.meets_limit)
        self.assertTrue(calculate(replace(REQ, secondary_operator=">="), bundle()).meets_limit)

    def test_no_rounded_pass(self):
        self.assertFalse(calculate(REQ, bundle(secondary_reports=[
            quality(numerator=10001, denominator=100000)])).meets_limit)

    def test_missing_zero_and_undefined(self):
        for row in (quality(denominator=0), quality(numerator=None)):
            result = calculate(REQ, bundle(secondary_reports=[row]))
            self.assertIsNone(result.meets_limit)
            self.assertEqual(result.secondary_report.status, "unavailable")
        result = calculate(REQ, bundle(outcome_reports=[report(count=0)],
                                       secondary_reports=[quality(numerator=0)]))
        self.assertEqual((result.outcomes, result.secondary), (0, 0))
        self.assertIsNone(result.primary)
        self.assertTrue(result.meets_limit)

    def test_partial_window(self):
        req = replace(REQ, secondary_metric="seven_day_loss")
        result = calculate(req, bundle(secondary_reports=[quality(metric=req.secondary_metric, window_days=3)]))
        self.assertEqual(result.secondary_report.status, "partial_window")
        self.assertIsNone(result.meets_limit)

    def test_objectives(self):
        self.assertEqual(primary_value("max_confirmed_outcomes", 50, 0), 0)
        req = replace(REQ, objective="net_value", outcome_value_usd=Fraction(8),
                      incentive_cost_usd=Fraction("0.25"))
        self.assertEqual(calculate(req, bundle()).primary, Fraction("13.20"))

    def test_reservation_only(self):
        req = replace(REQ, objective="net_value", incentive_cost_usd=Fraction("0.5"))
        limit = dict(scope_id="s", ad_id="a", effective_on="2026-01-08", reported_on="2026-01-08",
                     limit_id="quote", reason="Contribution is $8.50 per qualifying order. This reservation only.")
        result = calculate(req, bundle(), [limit])
        self.assertIsNone(result.primary)
        self.assertIn("quote", result.sources)
        self.assertEqual(reservation_value(20, result, req.objective), (5, 20))


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = Archive()
        cls.samples = Archive(sample=True)

    def test_read_only(self):
        with closing(connect(DATA / "ads.sqlite")) as db:
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("CREATE TABLE forbidden(x)")

    def test_peer_boundaries(self):
        api = self.archive
        key, peer = next((key, p) for key in api.requests for p in api.retrieve(key)["peers"])
        self.assertEqual(peer["ad"]["ad_source"], "peer")
        wrong = next(k for k, req in api.requests.items() if req.campaign_id != peer["ad"]["campaign_id"])
        with self.assertRaises(ValueError):
            api.peer(wrong, peer["delivery"]["delivery_id"])
        with self.assertRaises(ValueError):
            api.peer(key, api.retrieve(key)["deliveries"][0]["delivery"]["delivery_id"])

    def test_all_scored_evidence(self):
        self.assertEqual(len(self.archive.requests), 500)
        for key, req in self.archive.requests.items():
            case = EvidenceAPI(self.archive).analyze(key)
            data = case.evidence
            self.assertIn(req.campaign_id, data["brief"])
            self.assertTrue(case.metrics)
            scopes = {s["scope_id"]: s for s in data["scopes"]}
            for result in case.metrics:
                self.assertEqual(scopes[result.scope_id]["case_id"], key)
                if scopes[result.scope_id]["eligible"] and req.objective == "net_value":
                    self.assertIsNotNone(result.unit_contribution)
            for b in data["deliveries"] + data["peers"]:
                d = b["delivery"]
                self.assertEqual(d["ad_id"], b["ad"]["ad_id"])
                self.assertLessEqual(d["delivery_date"], req.as_of.isoformat())
                for table in ("outcome_reports", "secondary_reports", "ab_tests", "video_segment_metrics"):
                    for row in b[table]:
                        self.assertLessEqual(row["reported_on"], req.as_of.isoformat())
                        self.assertEqual(row["delivery_id"], d["delivery_id"])
            for limit in data["limits"]:
                self.assertLessEqual(max(limit["effective_on"], limit["reported_on"]), req.as_of.isoformat())

    def test_samples(self):
        api = EvidenceAPI(self.samples)
        with (DATA / "output.csv").open(encoding="utf-8-sig", newline="") as f:
            self.assertEqual(tuple(next(csv.reader(f))), HEADER)
        cases = Counter()
        with (DATA / "sample_output.csv").open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                plan = decode(row)
                key = plan["case_id"]
                cases[key] += 1
                results = {(r.ad_id, r.scope_id): r for r in api.analyze(key).metrics}
                for item in plan["decision_metrics_json"]:
                    r = results[item["ad_variant_id"], item["scope"]["scope_id"]]
                    for field, value, status in [("primary", r.primary, r.primary_status),
                                                 ("secondary", r.secondary, r.secondary_report.status)]:
                        self.assertEqual(item[field]["status"], status)
                        expected = item[field]["value"]
                        if expected is None:
                            self.assertIsNone(value)
                        else:
                            self.assertLessEqual(abs(value - Fraction(str(expected))), Fraction(1, 200))
                    self.assertEqual(r.meets_limit, item["secondary"]["meets_limit"])
        self.assertEqual(cases, Counter(self.samples.requests.keys()))

    def test_trace(self):
        stream = io.StringIO()
        analysis = EvidenceAPI(self.archive, Trace(stream, "test")).analyze(next(iter(self.archive.requests)))
        events = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertEqual(len(events), 1 + len(analysis.metrics))
        self.assertEqual(events[0]["step"], "retrieve")
        for e, m in zip(events[1:], analysis.metrics):
            self.assertIn(m.delivery_id, e["data"]["sources"])

    def test_invalid_wire_types(self):
        with (DATA / "sample_output.csv").open(encoding="utf-8-sig", newline="") as f:
            row = next(csv.DictReader(f))
        for field, bad in [("allocations_json", "{}"), ("evidence_refs_json", "[true]"),
                           ("unallocated_budget_usd", "NaN"), ("comparisons_json", "[{}]")]:
            with self.assertRaises(ValueError):
                decode(dict(row, **{field: bad}))

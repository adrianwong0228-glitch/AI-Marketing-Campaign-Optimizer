"""Independent SQL checks for retrieval and historical metrics. No allocation verdicts."""
import sqlite3
from collections import Counter
from contextlib import closing
from fractions import Fraction

from api import Analysis


def _require(condition, key, detail):
    if not condition:
        raise ValueError(f"{key}: {detail}")


def verify(analysis: Analysis, db: sqlite3.Connection):
    """Rebuild the visible client records directly from SQLite, bypassing Archive indexes."""
    data = analysis.evidence
    req = data["request"]
    key, cutoff = req.case_id, req.as_of.isoformat()
    scopes = [dict(r) for r in db.execute("SELECT * FROM case_scopes WHERE case_id=?", (key,))]
    _require(sorted(scopes, key=lambda s: s["scope_id"]) ==
             sorted(data["scopes"], key=lambda s: s["scope_id"]), key, "scope mismatch")
    rows = db.execute("""
        SELECT d.* FROM delivery_report d JOIN case_scopes s USING(scope_id)
        JOIN ads a USING(ad_id) WHERE s.case_id=? AND a.campaign_id=?
        AND a.ad_source='campaign' AND d.delivery_date<=?
    """, (key, req.campaign_id, cutoff))
    deliveries = {r["delivery_id"]: dict(r) for r in rows}
    bundles = {b["delivery"]["delivery_id"]: b for b in data["deliveries"]}
    metrics = {m.delivery_id: m for m in analysis.metrics}
    _require(deliveries.keys() == bundles.keys() == metrics.keys()
             and len(deliveries) == len(data["deliveries"]) == len(analysis.metrics),
             key, "delivery coverage mismatch")
    limits = db.execute("""
        SELECT * FROM (
          SELECT l.*, rank() OVER (PARTITION BY scope_id, ad_id
                  ORDER BY effective_on DESC, reported_on DESC) AS priority
          FROM ad_limits l JOIN case_scopes USING(scope_id)
          WHERE case_id=? AND reported_on<=? AND effective_on<=?
        ) WHERE priority=1
    """, (key, cutoff, cutoff))
    actual = {r["limit_id"]: r for r in data["limits"]}
    expected = {r["limit_id"]: {k: r[k] for k in r.keys() if k != "priority"} for r in limits}
    _require(actual == expected, key, "current limit mismatch")
    for did, delivery in deliveries.items():
        bundle, result = bundles[did], metrics[did]
        _require(delivery == bundle["delivery"] and result.ad_id == delivery["ad_id"]
                 and result.scope_id == delivery["scope_id"], did, "attribution mismatch")
        ad = db.execute("SELECT * FROM ads WHERE ad_id=?", (result.ad_id,)).fetchone()
        _require(dict(ad) == bundle["ad"], did, "creative mismatch")
        for table in ("ab_tests", "video_segment_metrics"):
            published = [dict(r) for r in db.execute(
                f"SELECT * FROM {table} WHERE delivery_id=? AND reported_on<=?", (did, cutoff))]
            # Preserve multiplicity: an accidental duplicate assignment is not a new cohort.
            identity = lambda rows: Counter(tuple(sorted(r.items())) for r in rows)
            _require(identity(published) == identity(bundle[table]), did, f"{table} history mismatch")
        required = {key, req.campaign_id, did, result.ad_id, result.scope_id}
        for table, obs in (("outcome_reports", result.outcome_report),
                           ("secondary_reports", result.secondary_report)):
            rows = db.execute(f"SELECT * FROM {table} WHERE delivery_id=? AND reported_on<=?",
                              (did, cutoff))
            published = {r["report_id"]: dict(r) for r in rows}
            _require(published == {r["report_id"]: r for r in bundle[table]},
                     did, f"{table} history mismatch")
            excluded = {rid for rid, _ in obs.excluded}
            chosen = obs.row
            _require(chosen is not None or obs.status == "unavailable", did, "missing observation")
            if chosen:
                rid = chosen["report_id"]
                required.add(rid)
                _require(chosen == published.get(rid) and rid not in excluded, did, "invalid citation")
                if table == "outcome_reports":
                    _require(chosen["stage"] == "outcome" and chosen["event"] == req.success_event,
                             did, "wrong qualifying event")
                else:
                    _require(chosen["metric"] == req.secondary_metric, did, "wrong secondary metric")
                if obs.status == "confirmed":
                    _require(not chosen["settles_on"] or chosen["settles_on"] <= cutoff,
                             did, "premature settlement")
                    _require(chosen["count" if table == "outcome_reports" else "numerator"] is not None,
                             did, "confirmed missing count")
                for newer in published.values():
                    if newer["reported_on"] <= chosen["reported_on"]:
                        continue
                    if table == "secondary_reports":
                        _require(newer["metric"] != req.secondary_metric, did, "stale secondary report")
                    elif newer["stage"] == "outcome" and newer["event"] == req.success_event:
                        note = (newer["measurement_definition"] or "").lower()
                        _require("dashboard" in note or "planning attribution" in note
                                 or "includes repeated" in note, did, "stale qualifying report")
                excluded.add(rid)
            _require(excluded == published.keys(), did, "unexplained report selection")
        _require(required <= set(result.sources), did, "missing source")
        spend = Fraction(str(delivery["spend_usd"]))
        outcome = result.outcome_report
        count = outcome.row["count"] if outcome.status in ("confirmed", "partial_window") else None
        _require((spend, count) == (result.spend, result.outcomes), did, "primary inputs mismatch")
        value = None
        if count is not None:
            if req.objective == "cost_per_outcome" and count:
                value = spend / count
            elif req.objective == "max_confirmed_outcomes":
                value = Fraction(count)
            elif req.objective == "net_value" and not result.reservation_only:
                unit = result.unit_contribution
                if req.outcome_value_usd is not None:
                    unit = req.outcome_value_usd - (req.incentive_cost_usd or 0)
                if unit is not None:
                    value = unit * count - spend
        _require(result.primary == value, did, "primary arithmetic mismatch")
        rate = passed = None
        quality = result.secondary_report
        if quality.status in ("confirmed", "partial_window"):
            numerator, denominator = quality.row["numerator"], quality.row["denominator"]
            rate = Fraction(numerator, denominator) * 100
            if quality.status == "confirmed":
                margin = 100 * numerator - req.secondary_limit_pct * denominator
                passed = margin >= 0 if req.secondary_operator == ">=" else margin <= 0
        _require((rate, passed) == (result.secondary, result.meets_limit), did, "secondary mismatch")


from contextlib import contextmanager


@contextmanager
def source_db(api):
    tables = ("case_scopes", "delivery_report", "ads", "ad_limits", "outcome_reports", "secondary_reports",
              "ab_tests", "video_segment_metrics")
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        db.row_factory = sqlite3.Row
        for i, name in enumerate(tables):
            path = api.archive.root / (name + ".sqlite")
            db.execute(f"ATTACH DATABASE ? AS input{i}", (path.resolve().as_uri() + "?mode=ro",))
        db.execute("PRAGMA query_only=ON")
        yield db


def verify_all(api):
    with source_db(api) as db:
        count = 0
        for key in api.archive.requests:
            verify(api.analyze(key), db)
            count += 1
        return count

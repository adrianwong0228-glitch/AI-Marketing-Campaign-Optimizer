"""Resolve historical observations and calculate exact delivery-level metrics."""
import re
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from archive import Request, current_limits, visible
from contract import Status


@dataclass(frozen=True)
class Observation:
    status: Status
    row: dict | None
    reason: str
    review_by_deadline: bool | None = None
    excluded: tuple[tuple[str, str], ...] = ()


def resolve(req: Request, rows, delivery_id, *, secondary=False, required_days=None):
    """Resolve snapshots of ONE event per delivery. Never pool independent deliveries."""
    candidates = []
    excluded = []
    for row in visible(rows, req.as_of):
        if row["delivery_id"] != delivery_id:
            continue
        if secondary:
            if row["metric"] != req.secondary_metric:
                excluded.append((row["report_id"], "different protected metric"))
                continue
        elif row["stage"] != "outcome" or row["event"] != req.success_event:
            excluded.append((row["report_id"], "different event or funnel stage"))
            continue
        definition = (row.get("measurement_definition") or "").lower()
        if any(x in definition for x in ("dashboard placeholder", "operational dashboard export",
                                          "planning attribution", "includes repeated")):
            excluded.append((row["report_id"], "incompatible measurement definition"))
            continue
        candidates.append(row)
    if not candidates:
        return Observation("unavailable", None, "no matching published observation", excluded=tuple(excluded))
    latest = max(r["reported_on"] for r in candidates)
    newest = [r for r in candidates if r["reported_on"] == latest]
    signed = [r for r in newest if re.search(r"\b(?:replacing|replaces|signed|reconciled|final attributed)\b",
                                            r.get("measurement_definition") or "", re.I)]
    excluded.extend((r["report_id"], "superseded snapshot") for r in candidates
                    if r["reported_on"] < latest)
    if len(signed or newest) != 1:
        excluded.extend((r["report_id"], "unresolved tie") for r in newest)
        return Observation("unavailable", None, "ambiguous simultaneous observations", excluded=tuple(excluded))
    row = (signed or newest)[0]
    excluded.extend((r["report_id"], "same-day reconciliation takes precedence")
                    for r in newest if r is not row)

    def selected(status, reason, review_by_deadline=None):
        return Observation(status, row, reason, review_by_deadline, tuple(excluded))

    due = date.fromisoformat(row["settles_on"]) if row["settles_on"] else None
    value = row["numerator" if secondary else "count"]
    definition = (row.get("measurement_definition") or "").lower()
    if due and due > req.as_of:
        return selected("pending", "settlement outstanding", due <= req.decision_deadline)
    if "review still open" in definition or "reconciliation pending" in definition:
        return selected("pending", "review remains open")
    if value is None:
        if due or "pending" in definition or "still open" in definition:
            return selected("pending", "awaiting published count")
        return selected("unavailable", "missing count")
    if secondary and (row["denominator"] is None or row["denominator"] <= 0):
        return selected("unavailable", "no usable denominator")
    if secondary and required_days and row["window_days"] is None:
        return selected("unavailable", "missing window length")
    if (re.search(r"partial (?:window|export|observation)|incomplete (?:window|reporting)|final day is incomplete", definition)
            or (secondary and required_days and row["window_days"] < required_days)):
        return selected("partial_window", "incomplete observation window")
    reason = "latest published snapshot" if len(candidates) > 1 else "published observation"
    if signed:
        reason = "signed or reconciled observation"
    return selected("confirmed", reason)


@dataclass(frozen=True)
class Result:
    delivery_id: str
    ad_id: str
    scope_id: str
    spend: Fraction
    outcomes: int | None
    primary: Fraction | None
    primary_status: Status
    secondary: Fraction | None
    meets_limit: bool | None
    outcome_report: Observation
    secondary_report: Observation
    sources: tuple[str, ...]
    unit_contribution: Fraction | None = None
    reservation_only: bool = False


@dataclass(frozen=True)
class RateScenario:
    source_id: str
    delta: int
    hypothetical_rate: Fraction
    hypothetical_pass: bool
    observed_headroom_pp: Fraction


def rate_scenario(req: Request, result: Result, delta: int) -> RateScenario:
    """Change the reviewed numerator within a fixed cohort, without altering the decision."""
    observation = result.secondary_report
    if result.sources[0] != req.case_id or observation.status != "confirmed":
        raise ValueError("A confirmed rate from this request is required")
    row = observation.row
    if type(delta) is not int or not 0 <= row["numerator"] + delta <= row["denominator"]:
        raise ValueError("Scenario outside the reviewed cohort")
    rate = Fraction(100 * (row["numerator"] + delta), row["denominator"])
    direction = 1 if req.secondary_operator == "<=" else -1
    return RateScenario(row["report_id"], delta, rate, direction * (req.secondary_limit_pct - rate) >= 0,
                        direction * (req.secondary_limit_pct - result.secondary))


def contribution(req, delivery, limits):
    """Recognize explicit financial terms only. Reservation quotes cannot price historical spend."""
    if req.objective != "net_value":
        return None, None, False
    for limit in current_limits(limits, req.as_of):
        if (limit["scope_id"], limit["ad_id"]) != (delivery["scope_id"], delivery["ad_id"]):
            continue
        match = re.search(r"contribution is \$([\d.]+) per qualifying", limit["reason"] or "", re.I)
        if match:
            value = Fraction(match[1]) - (req.incentive_cost_usd or 0)
            return value, limit["limit_id"], "reservation only" in limit["reason"].lower()
    terms = {}
    for when, clause in re.findall(r"contribution terms published and effective on (\d{4}-\d{2}-\d{2}) (.*?)(?:\.(?=\s|$)|$)", req.question, re.I):
        if date.fromisoformat(when) <= req.as_of:
            for amount, ad in re.findall(r"\$([\d.]+)(?: per qualifying unit)? for (ad_\d+)", clause):
                if ad == delivery["ad_id"]:
                    terms[when] = Fraction(amount)
    if terms:
        return terms[max(terms)], req.case_id, False
    if req.outcome_value_usd is not None:
        return req.outcome_value_usd - (req.incentive_cost_usd or 0), req.case_id, False
    return None, None, False


def primary_value(objective, spend, count, unit=None):
    spend = Fraction(str(spend))
    if count is None:
        return None
    if objective == "cost_per_outcome":
        return spend / count if count else None
    if objective == "max_confirmed_outcomes":
        return Fraction(count)
    if objective == "net_value":
        return count * Fraction(str(unit)) - spend if unit is not None else None
    raise ValueError(objective)


def reservation_value(price, result: Result, objective):
    """For requests explicitly requiring floor-rounded whole-outcome forecasts."""
    if result.outcome_report.status != "confirmed" or result.spend <= 0:
        return None, None
    price = Fraction(str(price))
    projected = price * result.outcomes // result.spend
    return projected, primary_value(objective, price, projected, result.unit_contribution)


def pool_observations(req, results, *, independent=False):
    """Combine only verified disjoint cohorts with comparable measurement windows."""
    rows = list(results)
    if not independent or not rows or len({r.delivery_id for r in rows}) != len(rows):
        raise ValueError("Require distinct deliveries and verified independent cohorts")
    if any(req.case_id != r.sources[0] or r.outcome_report.status != "confirmed"
           or r.secondary_report.status != "confirmed" or r.reservation_only for r in rows):
        raise ValueError("Cannot pool unsettled, unrelated or reservation-only results")
    if len({r.secondary_report.row["window_days"] for r in rows}) != 1:
        raise ValueError("Incompatible measurement windows")
    spend = sum(r.spend for r in rows)
    outcomes = sum(r.outcomes for r in rows)
    numerator = sum(r.secondary_report.row["numerator"] for r in rows)
    denominator = sum(r.secondary_report.row["denominator"] for r in rows)
    if req.objective == "net_value":
        primary = None if any(r.primary is None for r in rows) else sum(r.primary for r in rows)
    else:
        primary = primary_value(req.objective, spend, outcomes)
    return dict(spend=spend, outcomes=outcomes, primary=primary, numerator=numerator,
                denominator=denominator, secondary=Fraction(100 * numerator, denominator),
                sources=tuple(dict.fromkeys(source for r in rows for source in r.sources)))


def calculate(req: Request, bundle, limits=()):
    d, ad = bundle["delivery"], bundle["ad"]
    if (ad["ad_source"] != "campaign" or ad["campaign_id"] != req.campaign_id
            or ad["ad_id"] != d["ad_id"] or date.fromisoformat(d["delivery_date"]) > req.as_of):
        raise ValueError("Invalid delivery attribution")
    key = d["delivery_id"]
    outcome = resolve(req, bundle["outcome_reports"], key)
    quality = resolve(req, bundle["secondary_reports"], key, secondary=True,
                      required_days=7 if req.secondary_metric.startswith("seven_day_") else None)
    spend = Fraction(str(d["spend_usd"]))
    sources = [req.case_id, req.campaign_id, d["scope_id"], ad["ad_id"], key]
    sources.extend(o.row["report_id"] for o in (outcome, quality) if o.row)
    count = outcome.row["count"] if outcome.status in ("confirmed", "partial_window") else None
    unit, source, reserved = contribution(req, d, limits)
    if source and source not in sources:
        sources.append(source)
    primary = primary_value(req.objective, spend, count, None if reserved else unit)
    status = "unavailable" if primary is None and outcome.status == "confirmed" else outcome.status
    rate = passed = None
    if quality.status in ("confirmed", "partial_window"):
        rate = Fraction(100 * quality.row["numerator"], quality.row["denominator"])
        if quality.status == "confirmed":
            passed = rate <= req.secondary_limit_pct if req.secondary_operator == "<=" else rate >= req.secondary_limit_pct
    return Result(key, ad["ad_id"], d["scope_id"], spend, count, primary, status,
                  rate, passed, outcome, quality, tuple(sources), unit, reserved)

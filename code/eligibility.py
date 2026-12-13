"""Filter structured evidence and resolve explicitly specified additional audit gates."""
from collections import Counter
from dataclasses import dataclass, replace
from fractions import Fraction

from api import Analysis
from audit import bounded_report
from metrics import resolve


@dataclass(frozen=True)
class Screening:
    delivery_id: str
    placement: tuple[str, str]
    scope_cap: Fraction | None
    ad_cap: Fraction | None
    upper_bound: Fraction
    blockers: tuple[str, ...]
    review: tuple[str, ...]
    sources: tuple[str, ...]


def _money(value):
    return None if value is None else Fraction(str(value))


def screen(analysis: Analysis, *, allow_bounds=False) -> list[Screening]:
    """Keep each delivery separate. Upper bounds on shared money must never be added."""
    data = analysis.evidence
    req = data["request"]
    scopes = {s["scope_id"]: s for s in data["scopes"]}
    limits = {(l["scope_id"], l["ad_id"]): l for l in data["limits"]}
    counts = Counter((m.scope_id, m.ad_id) for m in analysis.metrics)
    checks = []
    bundles = {b["delivery"]["delivery_id"]: b for b in data.get("deliveries", [])}
    for m in analysis.metrics:
        key = m.scope_id, m.ad_id
        scope, limit = scopes[m.scope_id], limits.get(key)
        if scope["case_id"] != req.case_id or m.sources[0] != req.case_id:
            raise ValueError("Evidence belongs to another request")
        scope_cap = _money(scope["max_spend_usd"])
        ad_cap = _money(limit["max_spend_usd"]) if limit else None
        ceiling = min(v for v in (req.budget_usd, scope_cap, ad_cap) if v is not None)
        blockers, review = [], []
        sources = list(m.sources)
        if not scope["eligible"]:
            blockers.append("ineligible_scope")
        if req.budget_usd == 0:
            blockers.append("no_budget")
        if scope_cap == 0:
            blockers.append("scope_closed")
        if limit:
            if limit["limit_id"] not in sources:
                sources.append(limit["limit_id"])
            if ad_cap == 0:
                blockers.append("ad_closed")
            if limit["remaining_capacity"] == 0:
                blockers.append("no_capacity")
            if limit["reason"] or limit["remaining_capacity"] is not None:
                review.append("check_signed_terms")
        if m.outcome_report.status != "confirmed":
            blockers.append("outcome_" + m.outcome_report.status)
        elif m.reservation_only:
            review.append("project_reservation")
        elif m.primary is None:
            blockers.append("primary_undefined")
        if m.meets_limit is False:
            blockers.append("secondary_failed")
        elif m.meets_limit is None:
            bounds=bounded_report(data,m) if allow_bounds else None
            if bounds and 100*bounds[1]<=bounds[2]*req.secondary_limit_pct:
                review.append("explicit_worst_case_authorization")
            else:
                blockers.append("secondary_" + m.secondary_report.status)
        if "require zero live-mode misroutes" in req.question.lower():
            audit = resolve(replace(req, secondary_metric="live_mode_misrouting_rate"),
                            bundles[m.delivery_id]["secondary_reports"], m.delivery_id, secondary=True)
            if audit.row:
                sources.append(audit.row["report_id"])
            if audit.status != "confirmed" or audit.row["numerator"] != 0:
                blockers.append("additional_audit_failed_or_unconfirmed")
        if counts[key] > 1:
            review.append("reconcile_deliveries")
        checks.append(Screening(m.delivery_id, key, scope_cap, ad_cap, ceiling,
                                tuple(blockers), tuple(review), tuple(sources)))
    return checks

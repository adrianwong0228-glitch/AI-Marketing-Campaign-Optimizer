"""Translate supported booking terms into an allocation problem. Defer ambiguous decisions."""
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, replace
from fractions import Fraction

from allocation_check import verify_allocation, verify_source_limits
from api import EvidenceAPI
from eligibility import screen
from metrics import rate_scenario, reservation_value
from optimization import Cap, Option, Plan, Problem, cents, solve


@dataclass
class Booking:
    problem: Problem
    checks: list
    unresolved: tuple[str, ...]
    follow_up: tuple[str, ...]
    sensitivity: dict
    plan: Plan | None = None
    semantic_evidence: list[dict] = field(default_factory=list)


def shared_terms(req):
    text = req.question.lower()
    if "shared cap" not in text:
        return None
    groups = re.findall(r"shared cap covers (ad_\d+) and (ad_\d+) together", text)
    terms = re.findall(r"shared cap published and effective on (\d{4}-\d{2}-\d{2}) (?:was|is) \$(\d+(?:\.\d+)?)", text)
    valid = [(day, cents(value)) for day, value in terms if day <= req.as_of.isoformat()]
    if len(groups) != 1 or not valid or text.count("shared cap") != len(terms) + 1:
        raise ValueError("unresolved_shared_cap")
    latest = max(day for day, _ in valid)
    amounts = {n for day, n in valid if day == latest}
    if len(amounts) != 1:
        raise ValueError("conflicting_shared_caps")
    return groups[0], amounts.pop(), latest


def build(analysis, *, allow_bounds=False):
    data = analysis.evidence
    req = data["request"]
    text = req.question.lower()
    budget = cents(req.budget_usd)
    limits = {(r["scope_id"], r["ad_id"]): r for r in data["limits"]}
    flags, follow, sensitivity = set(), set(), {}
    options, checks, caps = [], [], []
    scopes = defaultdict(list)
    scope_limits = {}
    minimum = re.search(r"require at least (\d+) confirmed outcomes", text)
    full = "full-budget alternatives" in text
    blocks = "no partial blocks" in text
    single = re.search(r"one more \$(\d+(?:\.\d+)?) block", text)
    if single:
        flags.add("confirm_block_projection_and_rounding")
    if "worst-case" in text or "unresolved checkout" in text:
        flags.add("bounded_audit")
    if re.search(r"placement approval requires|before authorizing spend|only cleared render", text):
        flags.add("creative_clearance")
    if "unproven option" in text and minimum is None:
        flags.add("interpret_minimum_evidence")
    if "at most one" in text and not (blocks or full or "worst-case" in text):
        flags.add("interpret_exclusivity")
    if re.search(r"\b(?:shared (?:budget|ceiling|limit)|mutually exclusive bookings|minimum spend)\b", text):
        flags.add("interpret_booking_terms")
    if "block" in text and not (blocks or single) and re.search(r"\$\d+ block|indivisible", text):
        flags.add("interpret_booking_terms")
    if re.search(r"creative|image|video|caption|copy|opening|gallery|peer", text):
        follow.add("creative_or_copy_review")
    if re.search(r"test|experiment|a/b|comparison", text):
        follow.add("comparison_or_test_review")
    assignments = [r for b in data["deliveries"] for r in b["ab_tests"]]
    if assignments:
        follow.add("experiment_validity")
    if any(n > 1 for n in Counter((r["comparison_id"], r["arm_id"]) for r in assignments).values()):
        flags.add("multi_delivery_arm")
    if data["peers"] or "reference extract" in text:
        follow.add("benchmark_comparability")
    try:
        shared = shared_terms(req)
    except ValueError as exc:
        flags.add(str(exc))
        shared = None

    for check, m in zip(screen(analysis,allow_bounds=allow_bounds), analysis.metrics, strict=True):
        key = check.placement
        limit = limits.get(key)
        reason = (limit["reason"] or "").lower() if limit else ""
        blockers = list(check.blockers)
        if m.secondary_report.status == "confirmed":
            row = m.secondary_report.row
            delta = 1 if req.secondary_operator == "<=" else -1
            if 0 <= row["numerator"] + delta <= row["denominator"]:
                sensitivity[m.delivery_id] = rate_scenario(req, m, delta)
        bound = cents(check.upper_bound)
        price = None
        if not blockers:
            if "reconcile_deliveries" in check.review:
                flags.add("reconcile_deliveries")
            if minimum and m.outcomes < int(minimum[1]):
                blockers.append("minimum_evidence")
            if m.spend <= 0:
                flags.add("missing_spend_basis")
            if blocks or full:
                match = re.search(r"(?:booking for the next flight:|terms for this full)\s*\$(\d+(?:\.\d+)?)", reason)
                if not match or not limit:
                    flags.add("unpriced_reservation")
                else:
                    price = cents(match[1])
                    if not price or price != cents(check.ad_cap) or (full and price != budget):
                        flags.add("conflicting_reservation")
                    if price > bound:
                        blockers.append("unaffordable_block")
            elif m.reservation_only or "indivisible" in reason:
                flags.add("interpret_reservation")
            elif reason and not re.search(
                r"^(current approved ceiling|placement approval for this variant and segment|"
                r"approved local backup capacity|updated operations approval for|current signed spend clearance|"
                r"signed placement clearance for the current rollout|both slots attach|"
                r"the available stock supports only|the dealer can support|"
                r".+ operations cleared up to|signed .+ rollout clearance for)", reason):
                flags.add("creative_clearance" if re.search(
                    r"creative|caption|placement|artwork|video|image|render|trafficking|frame|cut|card|graphic", reason)
                    else "interpret_signed_terms")
            if limit and limit["remaining_capacity"] is not None and m.outcomes and m.spend > 0:
                # For a quoted reservation compare its whole forecast against capacity.
                capacity = limit["remaining_capacity"]
                if price:
                    if reservation_value(Fraction(price, 100), m, req.objective)[0] > capacity:
                        blockers.append("capacity_exceeded")
                else:
                    bound = min(bound, int(capacity * m.spend * 100 / m.outcomes))
                    if not bound:
                        blockers.append("no_capacity")
            if not blockers and m.spend > 0:
                if price:
                    _, value = reservation_value(Fraction(price, 100), m, req.objective)
                    gain = value / price if value is not None else None
                elif req.objective == "net_value":
                    gain = m.primary / (100 * m.spend) if m.primary is not None else None
                else:
                    gain = m.outcomes / (100 * m.spend)
                if gain is None:
                    flags.add("missing_economics")
                elif gain <= 0:
                    blockers.append("nonpositive_gain")
                else:
                    options.append(Option(key, bound, gain, price, "reservation" if price else None,
                                          check.sources))
                    scopes[m.scope_id].append(key)
                    if check.scope_cap is not None:
                        scope_limits[m.scope_id] = cents(check.scope_cap)
        checks.append(replace(check, blockers=tuple(blockers)))
    if any(n > 1 for n in Counter(o.key for o in options).values()):
        flags.add("reconcile_deliveries")
        options, scopes = [], {}
    for scope, members in scopes.items():
        if scope in scope_limits:
            caps.append(Cap(scope, tuple(members), scope_limits[scope], (scope,)))
    if shared:
        ads, amount, day = shared
        if not set(ads) <= {m.ad_id for m in analysis.metrics}:
            flags.add("unknown_shared_cap_member")
        caps.append(Cap("shared_" + day, tuple(o.key for o in options if o.key[1] in ads),
                        amount, (req.case_id,)))
    return Booking(Problem(budget, tuple(options), tuple(caps), req.objective), checks,
                   tuple(sorted(flags)), tuple(sorted(follow)), sensitivity)


def optimize(api: EvidenceAPI, case_id: str) -> Booking:
    analysis = api.analyze(case_id)
    return finalize(api, analysis, build(analysis))


def finalize(api, analysis, booking):
    """Run the same solver and independent checks after any reviewed eligibility changes."""
    case_id = analysis.evidence["request"].case_id
    nodes = 0
    if not booking.unresolved:
        booking.plan = solve(booking.problem)
        nodes = verify_allocation(booking.problem, booking.plan)
        verify_source_limits(analysis, booking.plan)
    if api.trace:
        plan = booking.plan
        api.trace.record(case_id, "budget", algorithm=plan.algorithm if plan else "deferred",
                         status=plan.status if plan else "needs_review",
                         solver="HiGHS" if plan and plan.algorithm in ("milp", "lp") else None,
                         constraint_unit="cents", gain_basis="objective units per cent",
                         objective_value=plan.value if plan else None,
                         value_unit="USD" if booking.problem.objective == "net_value" else "outcome_equivalents",
                         constraints=asdict(booking.problem), evidence=[asdict(x) for x in booking.checks],
                         sensitivity={k: asdict(v) for k, v in booking.sensitivity.items()},
                         unresolved=booking.unresolved, follow_up=booking.follow_up,
                         semantic_evidence=booking.semantic_evidence,
                         verification_nodes=nodes, source_limits_checked=plan is not None,
                         remaining_cents=plan.remaining if plan else None,
                         allocations=[(*key, amount) for key, amount in plan.amounts.items()] if plan else [])
    return booking


def what_if_budget(booking: Booking, new_budget_usd):
    """Hold evidence and all placement constraints fixed. Do not extrapolate beyond the request."""
    amount = cents(new_budget_usd)
    if booking.unresolved or amount > booking.problem.budget:
        raise ValueError("Requires reviewed evidence and a budget within the original envelope")
    problem = replace(booking.problem, budget=amount)
    scenario = solve(problem)
    verify_allocation(problem, scenario)
    return scenario

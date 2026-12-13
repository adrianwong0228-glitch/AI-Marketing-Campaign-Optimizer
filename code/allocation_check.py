"""Integer feasibility and exact optimality checks independent of the HiGHS model."""
from fractions import Fraction
from optimization import Plan, Problem
from audit import bounded_report


def verify_source_limits(analysis, plan: Plan):
    """Recheck purchases against raw visible histories without using solver constraints."""
    data = analysis.evidence
    req = data["request"]
    if sum(plan.amounts.values()) + plan.remaining != req.budget_usd * 100:
        raise ValueError("Request budget mismatch")
    scopes = {s["scope_id"]: s for s in data["scopes"]}
    for scope_id, scope in scopes.items():
        spend = sum(x for (s, _), x in plan.amounts.items() if s == scope_id)
        if spend and (scope["case_id"] != req.case_id or not scope["eligible"]):
            raise ValueError("Ineligible scope")
        ceiling = scope["max_spend_usd"]
        if ceiling is not None and spend > Fraction(str(ceiling)) * 100:
            raise ValueError("Scope spending limit exceeded")
    for (scope, ad), amount in plan.amounts.items():
        records = [m for m in analysis.metrics if (m.scope_id, m.ad_id) == (scope, ad)]
        if scope not in scopes or len(records) != 1:
            raise ValueError("Unresolved placement evidence")
        m = records[0]
        bounds=bounded_report(data,m) if m.secondary_report.status!="confirmed" else None
        if m.outcome_report.status != "confirmed" or (m.secondary_report.status != "confirmed" and not bounds):
            raise ValueError("Unsettled evidence")
        quality = m.secondary_report.row
        numerator=bounds[1] if bounds else quality["numerator"]
        difference = 100 * numerator - quality["denominator"] * req.secondary_limit_pct
        if (difference if req.secondary_operator == "<=" else -difference) > 0:
            raise ValueError("Protected metric violation")
        versions = [r for r in data["limit_history"] if (r["scope_id"], r["ad_id"]) == (scope, ad)
                    and max(r["effective_on"], r["reported_on"]) <= req.as_of.isoformat()]
        if not versions:
            continue
        limit = max(versions, key=lambda r: (r["effective_on"], r["reported_on"]))
        maximum = limit["max_spend_usd"]
        if maximum is not None and amount > 100 * Fraction(str(maximum)):
            raise ValueError("Ad spending limit exceeded")
        capacity = limit["remaining_capacity"]
        if capacity is not None:
            demand = amount * m.outcomes / (100 * m.spend)
            if m.reservation_only or "indivisible" in (limit["reason"] or "").lower():
                demand = int(demand)
            if demand > capacity or capacity == 0:
                raise ValueError("Fulfillment capacity exceeded")


def verify_allocation(problem: Problem, plan: Plan):
    amounts = plan.amounts
    keys = {o.key for o in problem.options}
    if not amounts.keys() <= keys or any(type(x) is not int or x <= 0 for x in amounts.values()):
        raise ValueError("Invalid placement or amount")
    if type(plan.remaining) is not int or plan.remaining < 0 or sum(amounts.values()) + plan.remaining != problem.budget:
        raise ValueError("Budget reconciliation failed")
    used = set()
    total = Fraction(0)
    for o in problem.options:
        x = amounts.get(o.key, 0)
        if x > o.cap or (x and o.price and x != o.price) or (x and o.gain <= 0):
            raise ValueError("Unsupported placement or invalid booking")
        if x and o.exclusive:
            if o.exclusive in used:
                raise ValueError("Mutually exclusive purchases")
            used.add(o.exclusive)
        total += x * o.gain
    if total != plan.value:
        raise ValueError("Incorrect objective")
    for c in problem.caps:
        if sum(amounts.get(k, 0) for k in c.members) > c.amount:
            raise ValueError(f"Exceeded {c.name}")

    # Search for a strictly better feasible integer plan. Bound each box by relaxing
    # all but one spending constraint at a time, using rational arithmetic.
    opts = sorted((o for o in problem.options if o.gain > 0), key=lambda o: -o.gain)
    groups = [(list(range(len(opts))), problem.budget)]
    groups.extend(([i for i, o in enumerate(opts) if o.key in cap.members], cap.amount)
                  for cap in problem.caps)
    high = [o.cap if not o.price else (o.price if o.price <= o.cap else 0) for o in opts]
    stack = [([0] * len(opts), high)]
    nodes = 0
    while stack:
        nodes += 1
        if nodes > 50000:
            raise ArithmeticError("Independent verification search limit")
        lo, hi = stack.pop()
        taken = [o.exclusive for i, o in enumerate(opts) if lo[i] and o.exclusive]
        if len(taken) != len(set(taken)):
            continue
        for i, o in enumerate(opts):
            if not lo[i] and o.exclusive in taken:
                hi[i] = 0
        if any(sum(lo[i] for i in indices) > cap for indices, cap in groups):
            continue
        if sum(o.gain * x for x, o in zip(lo, opts)) > total:
            raise ValueError("Better feasible allocation exists")
        for indices, cap in groups:
            slack = cap - sum(lo[i] for i in indices)
            for i in indices:
                hi[i] = min(hi[i], lo[i] + slack)
                if opts[i].price and hi[i] < opts[i].price:
                    hi[i] = 0
        upper = sum(o.gain * x for o, x in zip(opts, hi))
        for indices, cap in groups:
            excess = sum(hi[i] for i in indices) - cap
            bound = upper
            for i in reversed(indices):
                if excess <= 0:
                    break
                cut = min(excess, hi[i] - lo[i])
                bound -= cut * opts[i].gain
                excess -= cut
            if bound <= total:
                break
        else:
            i = max(range(len(opts)), key=lambda j: (hi[j] - lo[j]) * opts[j].gain)
            middle = (lo[i] + hi[i]) // 2
            left, right = hi.copy(), lo.copy()
            left[i] = 0 if opts[i].price else middle
            right[i] = opts[i].price or middle + 1
            stack.extend([(lo, left), (right, hi)])
    return nodes

"""Budget optimization. All amounts are integer cents, all gains are exact per cent."""
from dataclasses import dataclass
from fractions import Fraction
from math import isfinite

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp

Key = tuple[str, str]  # scope, ad


def cents(value):
    amount = Fraction(str(value)) * 100
    if amount < 0 or amount.denominator != 1:
        raise ValueError("Expected nonnegative whole cents")
    return int(amount)


@dataclass(frozen=True)
class Option:
    key: Key
    cap: int
    gain: Fraction
    price: int | None = None
    exclusive: str | None = None
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class Cap:
    name: str
    members: tuple[Key, ...]
    amount: int
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class Problem:
    budget: int
    options: tuple[Option, ...]
    caps: tuple[Cap, ...] = ()
    objective: str = "cost_per_outcome"

    def __post_init__(self):
        keys = {o.key for o in self.options}
        if len(keys) != len(self.options):
            raise ValueError("Duplicate placement")
        amounts = [self.budget, *(o.cap for o in self.options), *(c.amount for c in self.caps)]
        if any(type(n) is not int or n < 0 for n in amounts):
            raise ValueError("Invalid cent amount")
        for o in self.options:
            if o.price is not None and (type(o.price) is not int or o.price <= 0):
                raise ValueError("Invalid fixed price")
            if not isinstance(o.gain, (int, Fraction)):
                raise ValueError("Use exact gain coefficients")
        for cap in self.caps:
            if not set(cap.members) <= keys or len(set(cap.members)) != len(cap.members):
                raise ValueError("Invalid cap membership")


@dataclass(frozen=True)
class Plan:
    algorithm: str
    status: str
    amounts: dict[Key, int]
    remaining: int
    value: Fraction  # net USD or supported outcome equivalents


def _highs(problem, options, integer):
    # Spend variables are in cents. Binary selectors link purchases to option groups.
    n = len(options)
    selectors = {i: n + j for j, i in enumerate(
        i for i, o in enumerate(options) if o.price or o.exclusive)}
    size = n + len(selectors)
    upper = [min(o.cap, problem.budget) for o in options] + [1] * len(selectors)
    rows, rhs = [], []

    def add(coeff, bound):
        rows.append([coeff.get(i, 0) for i in range(size)])
        rhs.append(bound)

    add(dict.fromkeys(range(n), 1), problem.budget)
    for cap in problem.caps:
        add({i: 1 for i, o in enumerate(options) if o.key in cap.members}, cap.amount)
    for i, j in selectors.items():
        price = options[i].price
        add({i: 1, j: -(price or upper[i])}, 0)
        add({i: -1, j: price or 1}, 0)
    for group in sorted({o.exclusive for o in options if o.exclusive}):
        add({j: 1 for i, j in selectors.items() if options[i].exclusive == group}, 1)
    gains = [float(o.gain * 100) for o in options] + [0] * len(selectors)

    def run(cost):
        if integer:
            result = milp(cost, integrality=np.ones(size), bounds=Bounds(0, upper),
                          constraints=LinearConstraint(rows, -np.inf, rhs),
                          options={"mip_rel_gap": 0.0})
        else:
            result = linprog(cost, A_ub=rows, b_ub=rhs, bounds=[(0, u) for u in upper],
                             method="highs")
        if not result.success or not all(map(isfinite, result.x)):
            raise RuntimeError(f"HiGHS {result.status}: {result.message}")
        return result.x[:n]

    best = run([-g for g in gains])
    if any(abs(x - round(x)) > 1e-6 for x in best):
        if integer:
            raise ArithmeticError("Nonintegral MILP result")
        return _highs(problem, options, True)
    best = [round(x) for x in best]
    target = sum(o.gain * x for o, x in zip(options, best))
    # Lexicographic tie-break by placement ID, never perturb the primary objective.
    add({i: -v for i, v in enumerate(gains)}, -float(target * 100))
    for i in range(n - 1):
        cost = [0] * size
        cost[i] = -1
        trial = run(cost)
        candidate = [round(x) for x in trial]
        if any(abs(x - y) > 1e-6 for x, y in zip(trial, candidate)):
            if not integer:
                return _highs(problem, options, True)
            raise ArithmeticError("Nonintegral tie-break")
        if sum(o.gain * x for o, x in zip(options, candidate)) == target:
            best = candidate
        add({i: -1}, -best[i])
        add({i: 1}, best[i])
    return ("milp" if integer else "lp"), best


def solve(problem: Problem) -> Plan:
    options = sorted((o for o in problem.options if o.gain > 0 and o.cap > 0), key=lambda o: o.key)
    keys = {o.key for o in options}
    coupled = any(len(keys.intersection(c.members)) > 1 for c in problem.caps)
    discrete = any(o.price or o.exclusive for o in options)
    if not options or not problem.budget:
        return Plan("hold", "no_supported_spend", {}, problem.budget, Fraction(0))
    if discrete or coupled:
        algorithm, amounts = _highs(problem, options, discrete)
    else:
        algorithm = "greedy"
        left = problem.budget
        amounts = [0] * len(options)
        for i in sorted(range(len(options)), key=lambda i: (-options[i].gain, options[i].key)):
            o = options[i]
            amounts[i] = min([left, o.cap] + [c.amount for c in problem.caps if o.key in c.members])
            left -= amounts[i]
    spent = {o.key: x for o, x in zip(options, amounts) if x}
    value = sum((o.gain * x for o, x in zip(options, amounts)), Fraction(0))
    return Plan(algorithm, "optimal", spent, problem.budget - sum(amounts), value)

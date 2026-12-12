"""Wire types for the five JSON arrays and the decoded CSV record."""
import json
import math
from types import UnionType
from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict, get_args, get_origin, is_typeddict

if TYPE_CHECKING:
    from archive import Request
    from metrics import Result

Number = int | float
Status = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]


class Scope(TypedDict):
    scope_id: str


class Placement(TypedDict):
    ad_variant_id: str
    scope: Scope


class Allocation(Placement):
    allocation_usd: Number


class Metric(TypedDict):
    name: str
    value: Number | None
    unit: str
    status: Status
    lower_bound: NotRequired[Number]
    upper_bound: NotRequired[Number]


class Secondary(Metric):
    numerator: NotRequired[int | None]
    denominator: NotRequired[int | None]
    operator: Literal["<=", ">="]
    limit: Number
    meets_limit: bool | None


class Decision(Placement):
    primary: Metric
    secondary: Secondary
    spend_usd: NotRequired[Number]
    qualifying_outcomes: NotRequired[int | None]


class Creative(TypedDict):
    ad_variant_id: str | None
    element: str
    proposed_change: str
    reference: NotRequired[str]
    reason: NotRequired[str]
    source_id: NotRequired[str]


class Comparison(TypedDict):
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]


class Analyzed(Comparison):
    status: Literal["analyzed"]
    comparison_id: str
    finding: str


class Proposed(Comparison):
    status: Literal["proposed"]
    comparison_id: None
    decision_rule: str
    estimated_cost_usd: NotRequired[Number]
    available_for_test_usd: NotRequired[Number]
    fits_budget: NotRequired[bool]
    fits_deadline: NotRequired[bool]
    sample_size_per_arm: NotRequired[int]
    delivery_days: NotRequired[int]
    reporting_days: NotRequired[int]
    result_date: NotRequired[str]


class EvidenceRef(TypedDict):
    source_id: str
    detail: str


class Plan(TypedDict):
    case_id: str
    allocations_json: list[Allocation]
    unallocated_budget_usd: Number
    decision_metrics_json: list[Decision]
    creative_recommendations_json: list[Creative]
    comparisons_json: list[Analyzed | Proposed]
    evidence_refs_json: list[EvidenceRef]
    rationale: str


HEADER = tuple(Plan.__annotations__)


def decision_metric(req: "Request", result: "Result") -> Decision:
    """Construct a historical metric entry, retaining exact numbers until presentation."""
    if result.sources[0] != req.case_id:
        raise ValueError("Metric belongs to another request")
    count_objective = req.objective == "max_confirmed_outcomes"
    primary: Metric = dict(name=req.objective, value=None, unit="count" if count_objective else "USD",
                           status=result.primary_status)
    if result.primary is not None:
        primary["value"] = int(result.primary) if count_objective else float(result.primary)
    quality = result.secondary_report
    secondary: Secondary = dict(name=req.secondary_metric, unit="percent", status=quality.status,
                                value=None if result.secondary is None else float(result.secondary),
                                operator=req.secondary_operator, limit=float(req.secondary_limit_pct),
                                meets_limit=result.meets_limit)
    if quality.row:
        secondary["numerator"] = quality.row["numerator"] if result.secondary is not None else None
        secondary["denominator"] = quality.row["denominator"]
    return Decision(ad_variant_id=result.ad_id, scope=Scope(scope_id=result.scope_id),
                    spend_usd=float(result.spend), qualifying_outcomes=result.outcomes,
                    primary=primary, secondary=secondary)


def _matches(value, schema):
    origin, args = get_origin(schema), get_args(schema)
    if origin is NotRequired:
        return _matches(value, args[0])
    if origin is UnionType:
        return any(_matches(value, item) for item in args)
    if origin is Literal:
        return value in args
    if origin is list:
        return isinstance(value, list) and all(_matches(v, args[0]) for v in value)
    if is_typeddict(schema):
        fields = schema.__annotations__
        return (isinstance(value, dict) and schema.__required_keys__ <= value.keys()
                and all(k in fields and _matches(v, fields[k]) for k, v in value.items()))
    if schema is None:
        return value is None
    return type(value) is schema and (schema is not float or math.isfinite(value))


def decode(row: dict[str, str]) -> Plan:
    if tuple(row) != HEADER:
        raise ValueError("Unexpected output columns or order")
    plan = {k: json.loads(v) if k.endswith("_json") else v for k, v in row.items()}
    plan["unallocated_budget_usd"] = float(row["unallocated_budget_usd"])
    if not _matches(plan, Plan):
        raise ValueError(f"Invalid output types for {row['case_id']}")
    if plan["unallocated_budget_usd"] < 0 or any(
            a["allocation_usd"] <= 0 for a in plan["allocations_json"]):
        raise ValueError("Invalid amounts")
    for decision in plan["decision_metrics_json"]:
        for metric in (decision["primary"], decision["secondary"]):
            if metric["status"] in ("pending", "unavailable") and metric["value"] is not None:
                raise ValueError("Unknown metric must be null")
            if metric["status"] == "confirmed" and metric["value"] is None:
                raise ValueError("Confirmed metric requires a value")
        secondary = decision["secondary"]
        if secondary["value"] is None and secondary["meets_limit"] is not None:
            raise ValueError("Unknown limit check")
    for comparison in plan["comparisons_json"]:
        if len(comparison["arms"]) != 2:
            raise ValueError("Expected two comparison arms")
        pricing = {"estimated_cost_usd", "available_for_test_usd", "fits_budget"}
        if pricing.intersection(comparison) and not pricing <= comparison.keys():
            raise ValueError("Incomplete test pricing")
    return plan

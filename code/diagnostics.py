"""Local diagnostics. The sample answer file is only read after allocation."""
import csv
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

from api import EvidenceAPI, Trace
from archive import Archive
from budget import optimize
from contract import decode
from optimization import cents


def compare_samples():
    archive = Archive(sample=True)
    api = EvidenceAPI(archive)
    plans = {key: optimize(api, key).plan for key in archive.requests}
    disagreements = []
    seen = set()
    with (archive.root / "sample_output.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            sample = decode(row)
            key = sample["case_id"]
            if key in seen:
                raise ValueError("Duplicate sample")
            seen.add(key)
            plan = plans[key]
            expected = Counter()
            for a in sample["allocations_json"]:
                expected[a["scope"]["scope_id"], a["ad_variant_id"]] += cents(a["allocation_usd"])
            if (not plan or plan.amounts != expected
                    or plan.remaining != cents(sample["unallocated_budget_usd"])):
                disagreements.append(key)
    if seen != plans.keys():
        raise ValueError("Missing sample")
    return dict(total=len(plans), matched=len(plans)-len(disagreements),
                mismatches=disagreements,
                algorithms=Counter(p.algorithm if p else "deferred" for p in plans.values()))


def diagnostic_run(trace_path=None):
    algorithms, blocked, follow = Counter(), {}, Counter()
    context = nullcontext()
    if trace_path:
        path = Path(trace_path)
        path.parent.mkdir(exist_ok=True, parents=True)
        context = path.open("x", encoding="utf-8", newline="\n")
    with context as stream:
        api = EvidenceAPI(Archive(), Trace(stream, path.stem) if stream else None)
        for key in api.archive.requests:
            booking = optimize(api, key)
            algorithms[booking.plan.algorithm if booking.plan else "deferred"] += 1
            if booking.unresolved:
                blocked[key] = booking.unresolved
            follow.update(booking.follow_up)
    return dict(samples=compare_samples(), scored_algorithms=algorithms,
                review_reasons=Counter(r for reasons in blocked.values() for r in reasons),
                follow_up=follow, deferred_cases=blocked)

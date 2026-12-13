"""Three-case provider smoke test. Only derived features and a synthetic diagram leave locally."""
import argparse
import csv
import json
import re
import struct
import time
import zlib
from pathlib import Path

from api import EvidenceAPI
from archive import Archive, DATA
from codex_runtime import run_batch
from contract import decode

CACHE = Path(__file__).parent / "cache" / "codex-pilot"
FIELDS = dict(amounts={"type": "array", "items": {"type": "integer"}},
              balance={"type": "integer"}, insight={"type": "string"},
              test_shortfall={"type": "integer"}, isolated={"type": "boolean"})


def obj(fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


SCHEMA = obj(dict(plans={"type": "array", "items": obj(FIELDS)},
                  left_count={"type": "integer"}, right_count={"type": "integer"},
                  color_changed={"type": "boolean"}))


def diagram():
    """Local image-input fixture with no campaign media."""
    def chunk(tag, content):
        return struct.pack(">I", len(content)) + tag + content + struct.pack(">I", zlib.crc32(tag + content))
    pixels = bytearray()
    for y in range(160):
        pixels.append(0)
        for x in range(480):
            centers = [120] if x < 240 else [310, 410]
            color = (0, 110, 200) if x < 240 else (220, 80, 0)
            inside = any((x-c)**2 + (y-80)**2 < 38**2 for c in centers)
            pixels.extend(color if inside else ((80,80,80) if x == 240 else (255,255,255)))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", 480,160,8,2,0,0,0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def prepare():
    # Select representative tasks by features. No worked answers in prompt or cache.
    archive = Archive(sample=True)
    api = EvidenceAPI(archive)
    rows = [api.analyze(key) for key in archive.requests]
    def arms(row):
        return sum(bool(b["ab_tests"]) for b in row.evidence["deliveries"])
    multi = next(r for r in rows if arms(r) and len(r.evidence["scopes"]) > 1)
    visual = next(r for r in rows if arms(r) == len(r.metrics) == 2 and
                  all(b["ad"]["media_path"].endswith(".jpg") for b in r.evidence["deliveries"]))
    pricing = next(r for r in rows if re.search(r"\$\d+-per-arm", r.evidence["request"].question))
    cases = []
    for i, row in enumerate((multi, visual, pricing)):
        data = row.evidence
        req = data["request"]
        assert req.objective == "cost_per_outcome" and req.secondary_operator == "<="
        scale = (3, 7, 4)[i]
        groups = {s["scope_id"]: j for j,s in enumerate(data["scopes"])}
        limits = {(l["scope_id"], l["ad_id"]): l["max_spend_usd"] for l in data["limits"]}
        price = re.search(r"\$(\d+)-per-arm", req.question)
        options = []
        for m in row.metrics:
            cap = limits.get((m.scope_id, m.ad_id))
            options.append(dict(group=groups[m.scope_id],
                                cap=None if cap is None else int(cap * scale),
                                cost_index=round(float(m.primary)*13, 2),
                                risk_index=None if m.secondary is None else
                                round(float(100*m.secondary/req.secondary_limit_pct), 2)))
        packet = dict(budget=int(req.budget_usd*scale), options=options,
                      group_caps=[int(s["max_spend_usd"]*scale) for s in data["scopes"]],
                      price_per_arm=int(price[1])*scale if price else 0)
        cases.append((row, scale, packet))
    return cases


def validate(answer, cases):
    if set(answer) != set(SCHEMA["properties"]) or len(answer["plans"]) != len(cases):
        raise ValueError("Incomplete batch")
    for p, (row, _, _) in zip(answer["plans"], cases):
        if (set(p) != set(FIELDS) or len(p["amounts"]) != len(row.metrics)
                or any(type(n) is not int or n < 0 for n in [*p["amounts"], p["balance"], p["test_shortfall"]])
                or type(p["isolated"]) is not bool or not isinstance(p["insight"], str)):
            raise ValueError("Invalid decision shape")
    if (type(answer["left_count"]) is not int or type(answer["right_count"]) is not int
            or type(answer["color_changed"]) is not bool):
        raise ValueError("Invalid diagram readout")


def pilot(live=False):
    cases = prepare()
    prompt = """Solve three independent allocation exercises in order. No tools or files.
Return one amounts array per problem in option order, including zeros. Use whole tokens.
Spend as much supported budget as possible, lowest cost_index first. Only risk_index <=100
is eligible, null means pending and cannot be funded. Group indices are zero based.
Respect each group total and option cap (null cap is unlimited). Balance is budget minus rollout.
After rollout, test_shortfall is max(0, two arms' price minus balance), zero for unpriced tests.
Only the second problem has a visual comparison, represented by the supplied two-panel diagram.
Count colored disks on each side, report whether color changed, and judge if disk count alone
can be credited for the performance difference (isolated). For nonvisual cases set isolated false.
Give one short insight per exercise. Input follows.\n""" + json.dumps([p for _,_,p in cases])
    start = time.perf_counter()
    result = run_batch(prompt, SCHEMA, diagram(), CACHE, lambda a: validate(a, cases), live=live)
    result["adapter_seconds"] = round(time.perf_counter()-start, 3)
    answer = result["answer"]
    with (DATA / "sample_output.csv").open(encoding="utf8", newline="") as f:
        expected = {r["case_id"]: decode(r) for r in csv.DictReader(f)}
    scores = {}
    for p, (row, scale, packet) in zip(answer["plans"], cases):
        key = row.evidence["request"].case_id
        ref = expected[key]
        amounts = {(a["scope"]["scope_id"], a["ad_variant_id"]):a["allocation_usd"]
                   for a in ref["allocations_json"]}
        match = p["amounts"] == [scale*amounts.get((m.scope_id,m.ad_id),0) for m in row.metrics]
        scores[key] = dict(allocation=match, balance=p["balance"] == scale*ref["unallocated_budget_usd"])
        for test in ref["comparisons_json"]:
            if "estimated_cost_usd" in test:
                scores[key]["test_gap"] = p["test_shortfall"] == scale*max(
                    0, test["estimated_cost_usd"]-test["available_for_test_usd"])
            if test["status"] == "analyzed" and len(row.metrics) == 2:
                scores[key]["confounding"] = p["isolated"] == (len(test["varied"]) == 1)
    result["scores"] = scores
    result["diagram_correct"] = (answer["left_count"], answer["right_count"], answer["color_changed"]) == (1,2,True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Allow one quota-guarded CLI call on cache miss")
    print(json.dumps(pilot(parser.parse_args().live), indent=2))

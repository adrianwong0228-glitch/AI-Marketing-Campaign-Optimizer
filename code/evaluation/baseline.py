"""Audit the current offline scored export and freeze it under an unused local name."""
import argparse
import csv
import hashlib
import json
import re
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from api import EvidenceAPI
from archive import Archive
from batch import revision, atomic
from contract import decode, HEADER
from optimization import cents
from production import evaluate
from reasoning import interpret
from verify import verify, source_db
from review import block_review


def require(condition,message):
    if not condition:
        raise ValueError(message)


def render_report(rows,rev):
    lines=[f"# Independent evaluator (scored, {rev})", "Local SQL replay, allocation and output checks. Unresolved is not a pass. AI suggestions are not independent proof of correctness.",
           f"Cases: {len(rows)}; verdicts: {dict(Counter(r['verdict'] for r in rows))}."]
    for row in rows:
        reason="; ".join(row["errors"]+row["issues"]) or "Source, reasoning and decision checks passed."
        lines.append(f"{row['case_id']} - {row['verdict']} - evidence={row['evidence']}; reasoning={row['reasoning']}; decision={row['decision']}; {reason}. Relevant trace steps: retrieve, resolve_and_measure, budget, evaluation.")
    return "\n\n".join(lines)+"\n"


def audit(target,ai_max_calls=0):
    archive=Archive()
    api=EvidenceAPI(archive)
    rev=revision(archive,"scored",ai_max_calls)
    run=ROOT/"cache"/"runs"/"scored"/rev
    require((run/"failures.json").is_file(),"No matching completed scored run. Run batch.py scored with the same AI settings first.")
    require(not json.loads((run/"failures.json").read_text(encoding="utf8")),"failed run")
    target.mkdir(parents=True,exist_ok=False)
    for path in (ROOT.parent/"output.csv",ROOT/"traces"/"decisions.jsonl",
                 ROOT/"evaluation"/"evaluation.md",ROOT/"evaluation"/"usage_report.md",run/"failures.json"):
        shutil.copy2(path,target/path.name)
    with (target/"output.csv").open(encoding="utf8",newline="") as stream:
        reader=csv.DictReader(stream)
        require(tuple(reader.fieldnames)==HEADER,"header")
        plans=[decode(row) for row in reader]
    require([p["case_id"] for p in plans]==list(archive.requests),"coverage or duplicate")
    events={}
    with (target/"decisions.jsonl").open(encoding="utf8") as stream:
        for line in stream:
            e=json.loads(line)
            require(e["run_id"]==rev,"trace revision")
            events.setdefault(e["case_id"],[]).append(e)
    require(set(events)==set(archive.requests),"trace coverage")
    priority_path=ROOT/"traces"/"v02-review.json"
    priority=json.loads(priority_path.read_text(encoding="utf8")) if priority_path.is_file() else []
    rows=[]
    with source_db(api) as db:
        for p in plans:
            key=p["case_id"]
            steps=events[key]
            by_step={e["step"]:e["data"] for e in steps}
            final=by_step["evaluation"]
            require(final["plan"]==p and sum(e["step"]=="evaluation" for e in steps)==1,"trace mismatch")
            x=api.analyze(key)
            data=x.evidence
            r=data["request"]
            flags=set(final["issues"])
            errors=[]
            budget=by_step["budget"]
            deferred=bool(budget["unresolved"])
            try:
                verify(x,db)
                require(r.campaign_id in data["brief"],"brief mismatch")
                sources={ref["source_id"] for ref in p["evidence_refs_json"]}
                require(all(set(m.sources)<=sources for m in x.metrics),"uncited source")
                evidence="pass"
            except ValueError as err:
                errors.append(str(err))
                evidence="fail"
            funded=p["allocations_json"]
            try:
                require(cents(p["unallocated_budget_usd"])+sum(cents(i["allocation_usd"]) for i in funded)
                        ==cents(r.budget_usd),"budget")
                eligible={s["scope_id"] for s in data["scopes"] if s["eligible"]}
                require(all(i["scope"]["scope_id"] in eligible for i in funded),"eligibility")
                frames=by_step["local_media"]["frames"]
                view,b,_,issues,_=interpret(api,x,frames)
                require(bool(b.unresolved)==deferred,"inconsistent deferral")
                flags.update(evaluate(p,x,view,b,db,issues,frames))
                if any(e["step"]=="creative_ai_applied" for e in steps):
                    from hybrid_creative import verify_applied
                    verify_applied(x,p,frames,archive.root,steps)
                decision="unresolved" if deferred or any(
                    "placement match" in f or "assignment and settlement" in f for f in flags) else "pass"
            except (ValueError,ArithmeticError) as err:
                errors.append(str(err))
                decision="fail"
            proposed=[c for c in p["comparisons_json"] if c["status"]=="proposed"]
            terms=r.question+" "+" ".join(l["reason"] or "" for l in data["limits"])
            if re.search(r"not a per-arm test fee",terms,re.I):
                if not block_review(x,p):
                    flags.add("review false test-fee trigger on booking")
                terms=re.sub("not a per-arm test fee","",terms,flags=re.I)
            if re.search(r"per arm|each arm|per-arm",terms,re.I):
                if not any("fits_budget" in c for c in proposed):
                    flags.add("missing test price")
                else:
                    flags.add("verify priced test design")
            if proposed and not any("test design" in f for f in flags):
                flags.add("verify proposed treatment")
            if not p["rationale"].strip():
                errors.append("empty rationale")
            if deferred:
                flags.update(budget["unresolved"])
            if final["verdict"]!="PASS_LOCAL" and not flags:
                flags.add("unresolved local verdict")
            if not proposed and re.search(r"\bpropose\b[^.?!]{0,100}\btest\b",r.question,re.I):
                errors.append("explicit test proposal omitted")
            reasoning="fail" if "explicit test proposal omitted" in errors else "unresolved" if flags else "pass"
            verdict="fail" if errors else "unresolved" if flags else "pass"
            rows.append(dict(case_id=key,verdict=verdict,evidence=evidence,reasoning=reasoning,
                             decision=decision,original=final["verdict"],priority=key in priority,
                             deferred=deferred,algorithm=budget["algorithm"],funded=bool(funded),
                             retries=sum(e["step"]=="targeted_retry" for e in steps),
                             issues=sorted(flags),errors=errors))
    with (target/"audit.csv").open("w",encoding="utf8",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=rows[0])
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(row,issues=" | ".join(row["issues"]),errors=" | ".join(row["errors"])))
    stats={field:Counter(row[field] for row in rows) for field in
           ("verdict","original","evidence","reasoning","decision","algorithm","funded","retries")}
    stats.update(revision=rev,queries=len(rows),issues=Counter(i for row in rows for i in row["issues"]),
                 errors=Counter(i for row in rows for i in row["errors"]),
                 priority=Counter(row["verdict"] for row in rows if row["priority"]),
                 priority_reference_present=priority_path.is_file(),
                 priority_deferred=sum(row["priority"] and row["deferred"] for row in rows),
                 trace_events=sum(map(len,events.values())),
                 first_event=next(iter(events.values()))[0]["timestamp"],last_event=steps[-1]["timestamp"])
    (target/"summary.json").write_text(json.dumps(stats,indent=2),encoding="utf8")
    print(json.dumps(stats,indent=2))
    # Publish independent verdicts as the official report, preserving the original local report in the snapshot.
    report=render_report(rows,rev)
    atomic(target/"independent_evaluation.md",report)
    atomic(ROOT/"evaluation"/"evaluation.md",report)
    manifest={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in target.iterdir()}
    (target/"sha256.json").write_text(json.dumps(manifest,indent=2),encoding="utf8")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--ai-max-calls",type=int,default=0)
    args=parser.parse_args()
    audit(ROOT/"cache"/"baselines"/datetime.now().strftime("%Y%m%d-%H%M%S-%f"),args.ai_max_calls)

"""Explicit run selection. Store only verified API results in resumable checkpoints."""
import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path
from api import EvidenceAPI
from archive import Archive
from budget import build
from contract import HEADER, decode
from media import HERE, fingerprint
from production import DecisionAPI, semantic_needs


def atomic(path,text):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+".tmp")
    tmp.write_text(text,encoding="utf8",newline="")
    tmp.replace(path)


def revision(archive,mode,ai_max_calls=0):
    files=list(HERE.glob("*.py"))+[HERE/"ocr.ps1",HERE/"requirements.txt"]
    files.extend(p for p in archive.root.rglob("*") if p.is_file() and
                 p.name not in {"output.csv","sample_output.csv"})
    key=hashlib.sha256((mode+f":ai={ai_max_calls}").encode())
    for p in sorted(files):
        key.update((p.name+fingerprint(p)).encode())
    return key.hexdigest()[:20]


def allocation(row):
    p=decode(row)
    return sorted((a["scope"]["scope_id"],a["ad_variant_id"],a["allocation_usd"]) for a in p["allocations_json"]),p["unallocated_budget_usd"]


def restore(path,key,rev):
    """Corrupt or stale checkpoints are misses. A valid CSV alone is insufficient."""
    try:
        envelope=json.loads(path.read_text(encoding="utf8"))
        payload=envelope["payload"]
        if hashlib.sha256(payload.encode()).hexdigest()!=envelope["sha256"]:
            return None
        result=json.loads(payload)
        plan=decode(result["row"])
        events=[json.loads(line) for line in result["trace"].splitlines()]
        if not events or any(e["run_id"]!=rev or e["case_id"]!=key for e in events):
            return None
        final=events[-1]
        if (final["step"]!="evaluation" or final["data"]["plan"]!=plan or plan["case_id"]!=key
                or final["data"]["verdict"]!=result["verdict"] or final["data"]["issues"]!=result["issues"]
                or any(result.get(k,0)!=0 for k in ("calls","input_tokens","output_tokens","unknown_usage","cached_calls"))):
            return None
        return result
    except (OSError,TypeError,ValueError,KeyError,AttributeError):
        return None


def checkpoint(path,result):
    payload=json.dumps(result,allow_nan=False)
    atomic(path,json.dumps(dict(payload=payload,sha256=hashlib.sha256(payload.encode()).hexdigest())))


def serialize_csv(rows):
    """Official UTF-8/LF output; the producer, not a post-processor, owns serialization."""
    out=io.StringIO(newline="")
    writer=csv.DictWriter(out,fieldnames=HEADER,lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def run(mode,resume=True,ai_max_calls=0,external_data_permitted=False):
    archive=Archive(sample=mode=="samples")
    session=None
    if ai_max_calls:
        from hybrid_creative import CreativeSession
        session=CreativeSession(ai_max_calls,HERE/"cache"/"creative-v08",permission_confirmed=external_data_permitted)
        resume=False  # regenerate via API; provider response cache handles replay
    api=DecisionAPI(archive,session)
    raw=EvidenceAPI(archive)
    ids=[]
    if mode=="deferred":
        topics=Counter()
        for k in archive.requests:
            x=raw.analyze(k)
            if build(x).unresolved:
                ids.append(k)
            else:
                topics.update(semantic_needs(x) or ["no trigger"])
        print("Other requests, overlapping semantic topics",topics)
    else:
        ids=list(archive.requests)
    rev=revision(archive,mode,ai_max_calls)
    folder=HERE/"cache"/"runs"/mode/rev
    results=[]
    failures={}
    hits=0
    for key in ids:
        path=folder/(hashlib.sha256(key.encode()).hexdigest()+".json")
        try:
            result=restore(path,key,rev) if resume and path.is_file() else None
            if result is not None:
                hits+=1
            else:
                result=api.decide(key,rev)
                checkpoint(path,result)
            if decode(result["row"])["case_id"]!=key:
                raise ValueError("wrong checkpoint")
            results.append(result)
        except Exception as exc:
            failures[key]=f"{type(exc).__name__} {exc}"
    atomic(folder/"failures.json",json.dumps(failures))
    print(mode,folder,Counter(r["verdict"] for r in results),"reused",hits,"failures",failures)
    if failures or not results:
        raise RuntimeError("Incomplete run. No export.")
    output=serialize_csv(r["row"] for r in results)
    rows=list(csv.DictReader(io.StringIO(output,newline="")))
    if [decode(row)["case_id"] for row in rows]!=ids:
        raise ValueError("CSV coverage")
    if mode=="samples":
        with (archive.root/"sample_output.csv").open(encoding="utf-8-sig",newline="") as f:
            expected={row["case_id"]:allocation(row) for row in csv.DictReader(f)}
        print("Allocation differences",[row["case_id"] for row in rows if allocation(row)!=expected[row["case_id"]]])
    target=HERE if mode=="scored" else folder
    verdicts=[f"# Local evaluator ({mode}, {rev})",
              "Each decision checks resolve_and_measure against SQLite, solver feasibility and optimality when solved, and output integrity. PASS_LOCAL excludes AI judgment. Optional model-refined suggestions do not clear review flags."]
    for r in results:
        verdicts.append(" - ".join([r["row"]["case_id"],r["verdict"],", ".join(r["issues"]) or "Source, allocation and contract checks passed."]))
    atomic(target/"evaluation"/"evaluation.md","\n\n".join(verdicts)+"\n")
    usage={k:sum(r.get(k,0) for r in results) for k in ("calls","input_tokens","output_tokens","unknown_usage","cached_calls")}
    total=usage['input_tokens']+usage['output_tokens']
    if ai_max_calls:
        from semantic import MODEL
        text=(f"# Hybrid run {rev}\n\n{len(ids)} requests. Configured provider: OpenAI ChatGPT subscription; model: {MODEL}. "
              f"Live calls recorded: {usage['calls']}; cached responses reused: {usage['cached_calls']}; "
              f"calls with unknown usage: {usage['unknown_usage']}. Known input tokens: {usage['input_tokens']}; "
              f"known output tokens: {usage['output_tokens']}; known total: {total}; known tokens/request: {total/len(ids):.2f}. "
              "Estimated additional subscription expenditure USD 0 total and per request (no API-key or purchased-credit fallback). "
              "Unknown usage is not counted as zero tokens. Cached responses consume no new metered tokens. "
              "Development assistant excluded. Local OpenCV and Windows OCR have no metered tokens.\n")
    else:
        if any(usage.values()): raise ValueError("Offline runner received inference")
        text=(f"# Local run {rev}\n\n{len(ids)} requests. No model provider or generative model. "
              "0 calls, 0 input, 0 output, 0 total tokens, 0 tokens/request. USD 0 total and per request. "
              "Local OpenCV and Windows OCR have no metered tokens. Development assistant excluded.\n")
    atomic(target/"evaluation"/"usage_report.md",text)
    atomic(target/"traces"/"decisions.jsonl","".join(r["trace"] for r in results))
    atomic((HERE.parent if mode=="scored" else folder)/"output.csv",output)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["samples","deferred","scored"])
    parser.add_argument("--fresh",action="store_true")
    parser.add_argument("--ai-max-calls",type=int,default=0)
    parser.add_argument("--external-data-permitted",action="store_true",help="Confirm organizer permission for actual campaign data and media transfer")
    args=parser.parse_args()
    if args.ai_max_calls and not args.external_data_permitted:
        parser.error("Live inference disabled without confirmed competition data permission")
    run(args.mode,not args.fresh,args.ai_max_calls,args.external_data_permitted)

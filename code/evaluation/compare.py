"""Compare two immutable local audit snapshots without invoking the agent."""
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
import sys


def read(folder):
    folder=Path(folder)
    manifest=json.loads((folder/"sha256.json").read_text(encoding="utf8"))
    for name in ("audit.csv","output.csv","summary.json","evaluation.md","usage_report.md","decisions.jsonl","failures.json"):
        if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=manifest[name]:
            raise ValueError("Snapshot hash mismatch "+name)
    def index(name):
        with (folder/name).open(encoding="utf8",newline="") as stream:
            rows=list(csv.DictReader(stream))
        result={row["case_id"]:row for row in rows}
        if not result or len(result)!=len(rows):
            raise ValueError("Empty or duplicate cases")
        return result
    audit,plans=index("audit.csv"),index("output.csv")
    if audit.keys()!=plans.keys():
        raise ValueError("Audit and plan coverage differ")
    return audit,plans


def compare(before,after):
    a,p=read(before)
    b,q=read(after)
    if a.keys()!=b.keys():
        raise ValueError("Run coverage differs")
    for field in ("verdict","evidence","reasoning","decision","deferred"):
        print(field,dict(Counter((a[k][field],b[k][field]) for k in a)))
    for field in ("allocations_json","decision_metrics_json"):
        print(field,"changed",sum(json.loads(p[k][field])!=json.loads(q[k][field]) for k in a))
    def tests(row):
        return any(c["status"]=="proposed" for c in json.loads(row["comparisons_json"]))
    print("Proposal presence",dict(Counter((tests(p[k]),tests(q[k])) for k in a)))
    print("Prior omitted tests still missing",sum("proposal omitted" in a[k]["errors"] and not tests(q[k]) for k in a))
    print("Regressions",[k for k in a if (a[k]["verdict"]=="pass" and b[k]["verdict"]!="pass")
                         or (a[k]["verdict"]!="fail" and b[k]["verdict"]=="fail")])


if __name__=="__main__":
    compare(*sys.argv[1:])

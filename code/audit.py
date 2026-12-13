"""Narrow authorization exception. The measured field stays pending."""
import re


def audit_bounds(req):
    q=req.question.lower()
    cohort=re.search(r"fixed (\d+)-checkout cohort: (\d+) have been adjudicated",q)
    observed=re.search(r"records (\d+) misroutes among the (\d+) adjudicated",q)
    if not (cohort and observed and "each unresolved checkout can add at most one misroute" in q
            and "worst-case" in q and req.secondary_operator=="<="):
        return
    n,done=map(int,cohort.groups())
    bad=int(observed[1])
    if 0<=bad<=done<=n and n and done==int(observed[2]) and f"denominator stays {n}" in q:
        return bad,bad+n-done,n,int(req.secondary_limit_pct*n/100)-bad


def bounded_report(data,m):
    r=data["request"]
    bounds=audit_bounds(r)
    q=m.secondary_report
    if not bounds or q.status!="pending" or not q.row:
        return
    if not ("spanish" in r.question.lower() and "misrouting" in r.secondary_metric and
            q.row["denominator"]==bounds[2] and q.row["metric"]==r.secondary_metric and
            any(s["scope_id"]==m.scope_id and s["language"].startswith("es") for s in data["scopes"])):
        return
    return bounds

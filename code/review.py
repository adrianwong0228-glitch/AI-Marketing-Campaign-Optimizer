"""Additional offline checks. Never use an unresolved placement as a test control."""
import re
from datetime import datetime,timedelta
from math import ceil
from fractions import Fraction
from optimization import cents


def block_review(x,plan):
    """Rebuild the signed, mutually exclusive, whole-outcome choice independently."""
    d=x.evidence
    r=d["request"]
    if r.objective!="max_confirmed_outcomes" or "no partial blocks" not in r.question.lower():
        return False
    if any(c["status"]=="proposed" for c in plan["comparisons_json"]):
        return False
    scopes={s["scope_id"]:s for s in d["scopes"] if s["eligible"]}
    quotes={(l["scope_id"],l["ad_id"]):l for l in d["limits"]}
    candidates={}
    for m in x.metrics:
        if m.scope_id not in scopes:
            continue
        key=m.scope_id,m.ad_id
        limit=quotes.get(key)
        if not limit or key in candidates:
            return False
        terms=(limit["reason"] or "").lower()
        match=re.search(r"indivisible booking.*?\$(\d+(?:\.\d+)?) total",terms)
        if not match or "not a per-arm test fee" not in terms or limit["remaining_capacity"] is not None:
            return False
        cost=Fraction(match[1])
        if cost<=0 or cost!=Fraction(str(limit["max_spend_usd"])) or m.spend<=0:
            return False
        cap=scopes[m.scope_id]["max_spend_usd"]
        if m.outcome_report.status!="confirmed" or m.meets_limit is None:
            return False
        if not m.meets_limit or cost>r.budget_usd or (cap is not None and cost>Fraction(str(cap))):
            continue
        candidates[key]=(int(m.outcomes*cost/m.spend),cents(cost))
    funded=plan["allocations_json"]
    if len(funded)!=1 or not candidates:
        return False
    a=funded[0]
    key=a["scope"]["scope_id"],a["ad_variant_id"]
    best=max(v[0] for v in candidates.values())
    return best>0 and candidates.get(key)==(best,cents(a["allocation_usd"])) and (
        cents(a["allocation_usd"])+cents(plan["unallocated_budget_usd"])==cents(r.budget_usd))


def inspect_test(x,plan):
    d=x.evidence
    r=d["request"]
    q=r.question.lower()
    proposals=[c for c in plan["comparisons_json"] if c["status"]=="proposed"]
    required=bool(re.search(r"\bpropose\b[^.?!]{0,100}\btest\b",q))
    if "settled count of zero" in q:
        scopes={s["scope_id"] for s in d["scopes"] if s["eligible"]}
        matched=[m for m in x.metrics if m.scope_id in scopes and m.ad_id in q.split()]
        required=(len(matched)==1 and matched[0].outcomes==0 and matched[0].outcome_report.status=="confirmed")
        if proposals and not required:
            raise ValueError("test gate")
    if required and not proposals:
        raise ValueError("missing required proposal")
    for c in proposals:
        rule=c["decision_rule"]
        fixed=set(c["held_fixed"])
        direction="lower" if r.objective=="cost_per_outcome" else "higher"
        if (len(set(c["arms"]))!=2 or len(c["varied"])!=1 or
                direction+" "+r.objective not in rule or
                not {"audience","placement","CTA","offer","budget","measurement window"}<=fixed or
                r.success_event not in rule or r.secondary_metric not in rule or
                f"{r.secondary_operator} {float(r.secondary_limit_pct):g}%" not in rule or
                "settlement" not in rule or "disjoint" not in rule):
            raise ValueError("test controls")
        if "approved cue" in q:
            if not {"approved cue","destination","creative asset"}<=fixed:
                raise ValueError("test controls")
            if not plan["allocations_json"] and ("No spend or launch before placement sign-off" not in rule
                                                 or plan["creative_recommendations_json"]):
                raise ValueError("unsupported conditional proposal")
        if (c.get("fits_budget") is False or c.get("fits_deadline") is False) and "Do not launch" not in rule:
            raise ValueError("infeasible launch")
        if "result_date" in c and (c["delivery_days"]<1 or c["reporting_days"]<0 or c["sample_size_per_arm"]<1):
            raise ValueError("test timeline")
        terms=q+" "+" ".join((l["reason"] or "").lower() for l in d["limits"])
        prices=re.findall(r"\$(\d+) (?:of media )?(?:for each|per) arm|\$(\d+)-per-arm",terms)
        if prices:
            rates={int(a or b) for a,b in prices}
            fees=re.findall(r"setup is \$(\d+)|\$(\d+) setup",terms)
            charges={int(a or b) for a,b in fees} or {0}
            if len(rates)!=1 or len(charges)!=1 or c.get("estimated_cost_usd")!=2*rates.pop()+charges.pop():
                raise ValueError("experiment quote mismatch")
        if "result_date" in c:
            result_day=datetime.fromisoformat(c["result_date"]).date()
            limit=re.search(r"\b(by|before|the|review is on) ([a-z]+ \d{1,2})(?= result deadline| readout|[.?,]|$)",q)
            if limit:
                due=datetime.strptime(f"{limit[2]} {r.as_of.year}","%B %d %Y").date()
                expected=result_day<due if limit[1]=="before" else result_day<=due
                if c.get("fits_deadline") is not expected:
                    raise ValueError("test deadline mismatch")
            elif "fits_deadline" in c:
                raise ValueError("unverified test deadline")
            n=c["sample_size_per_arm"]
            offers=re.findall(r"costs \$(\d+) total, ([^.]+)",terms)
            slot=next((s for cost,s in offers if int(cost)==c["estimated_cost_usd"]),None) if offers else terms
            if not slot or not re.search(rf"\b(?:needs|book|takes) {n}\b",slot):
                raise ValueError("test enrollment")
            pace=re.search(r"(\d+) (?:assigned )?per arm (?:per|each) day",slot)
            supply=re.search(r"(\d+) (?:available|approved unique users) per arm",slot)
            if not pace or not supply or ceil(n/int(pace[1]))!=c["delivery_days"]:
                raise ValueError("test throughput")
            if n>int(supply[1]) and "Do not launch" not in rule:
                raise ValueError("test capacity")
            if "allow two" in terms and c["reporting_days"]!=2:
                raise ValueError("test lag")
            start=datetime.fromisoformat(c["result_date"])-timedelta(days=c["delivery_days"]+c["reporting_days"])
            if start.date().isoformat() not in terms and f"{start:%B} {start.day}".lower() not in terms:
                raise ValueError("test start")

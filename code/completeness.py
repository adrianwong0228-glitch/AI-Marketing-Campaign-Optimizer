"""Independent checks on serialized claims and the supported divisible-spend subproblem."""
import re
from fractions import Fraction
from optimization import cents
from packages import verify_menu


def verify_ranking(x,p):
    d=x.evidence
    r=d["request"]
    scopes={s["scope_id"]:s for s in d["scopes"]}
    limits={(l["scope_id"],l["ad_id"]):l for l in d["limits"]}
    if any(l["remaining_capacity"] is not None or not (l["reason"] or "").lower().startswith(
            "placement approval for this variant and segment") for l in limits.values()):
        return False
    if d["peers"] or any(b["ab_tests"] for b in d["deliveries"]):
        return False
    if re.search(r"test design|indivisible|shared cap|placement approval requires|before authorizing|minimum|worst-case|at least \d+ confirmed",r.question,re.I):
        return False
    text=p["rationale"]
    purchases={(i["scope"]["scope_id"],i["ad_variant_id"]):cents(i["allocation_usd"]) for i in p["allocations_json"]}
    scores={}
    available={}
    for m in x.metrics:
        s=scopes[m.scope_id]
        if not s["eligible"] or s["max_spend_usd"]==0:
            continue
        if m.reservation_only or m.outcome_report.status!="confirmed" or m.secondary_report.status!="confirmed" or m.spend<=0:
            return False
        key=m.scope_id,m.ad_id
        if key in scores:
            return False
        raw=m.secondary_report.row
        margin=100*raw["numerator"]-r.secondary_limit_pct*raw["denominator"]
        ok=margin<=0 if r.secondary_operator=="<=" else margin>=0
        amount=m.outcomes if r.objective!="net_value" else m.primary
        if amount is None:
            return False
        score=amount/m.spend
        pattern=re.escape(m.delivery_id+" "+m.ad_id)+r" has ([\d.e+-]+) on USD ([\d.e+-]+), yield ([\d.e+-]+) per USD, "+re.escape(r.secondary_metric)+r" ([\d.e+-]+)% \((passes|fails)\)"
        match=re.search(pattern,text)
        if not match or (match[5]=="passes")!=ok or s["region"] not in text or s["channel"] not in text:
            raise ValueError("incomplete ranking")
        for reported,expected in zip(match.groups()[:4],(amount,m.spend,score,m.secondary)):
            if abs(float(reported)-float(expected))>max(1e-10,abs(float(expected))*0.000051):
                raise ValueError("ranking numeric mismatch")
        cap=limits.get(key,{}).get("max_spend_usd")
        available[key]=cents(r.budget_usd if cap is None else cap)
        scores[key]=score if ok and score>0 else 0
    if any(scores.get(k,0)<=0 for k in purchases):
        raise ValueError("unsupported purchase")
    # Independently prove there is no improving one-cent exchange with slack or another placement.
    for key,rate in scores.items():
        if not rate or purchases.get(key,0)>=available[key]:
            continue
        cap=scopes[key[0]]["max_spend_usd"]
        used=sum(v for k,v in purchases.items() if k[0]==key[0])
        room=cap is None or used<cents(cap)
        if room and cents(p["unallocated_budget_usd"]):
            raise ValueError("unused supported spend")
        if any((room or k[0]==key[0]) and scores[k]<rate for k in purchases):
            raise ValueError("inferior purchase")
    return bool(scores)


def completeness(x,p):
    d=x.evidence
    r=d["request"]
    q=r.question.lower()
    text=p["rationale"]
    cited={v["source_id"] for v in p["evidence_refs_json"]}
    clear=set()
    if "fixed booking options" in q:
        amounts={(i["scope"]["scope_id"],i["ad_variant_id"]):cents(i["allocation_usd"]) for i in p["allocations_json"]}
        verify_menu(d,amounts)
        if amounts and "Combined forecast" not in text:
            raise ValueError("missing forecast")
    if re.search("suggest one idea|worth borrowing",q):
        sources={b["ad"]["ad_id"]:b["ad"]["ad_copy"] or "" for b in d["peers"]}
        if not any(c.get("reference") and c["reference"] in sources.get(c.get("source_id"),"")
                   and c.get("source_id") in cited and c.get("reason") and c.get("proposed_change")
                   for c in p["creative_recommendations_json"]):
            return clear,["unverified peer inspiration"]
    ranking=bool(re.search("which creative earns|which version should we fund",q))
    breakdown="which breakdown" in q
    benchmark="usable benchmark" in q
    funnel="final result disagree" in q
    if not (ranking or breakdown or benchmark or funnel):
        return clear,[]
    if not verify_ranking(x,p):
        return clear,["ranking needs independent review"]
    if breakdown:
        for s in d["scopes"]:
            if any(str(s[part]) not in text for part in ("region","channel","audience","scope_id","device","os","language")):
                raise ValueError("incomplete breakdown")
            if not s["eligible"] and s["scope_id"] in {i["scope"]["scope_id"] for i in p["allocations_json"]}:
                raise ValueError("outside scope")
    if benchmark:
        refs=re.findall(r"\bdelivery_\d+\b",q)
        if not refs:
            return clear,["missing reference delivery"]
        for ref in refs:
            b=next((b for b in d["deliveries"] if b["delivery"]["delivery_id"]==ref),None)
            if not b or not b["outcome_reports"] or any(o["stage"]!="funnel" or o["event"]==r.success_event for o in b["outcome_reports"]):
                return clear,["unverified benchmark definition"]
            if ref not in text or "Reject as an outcome benchmark" not in text:
                raise ValueError("incomplete benchmark")
            for o in b["outcome_reports"]:
                if o["report_id"] not in cited or f"{o['event']} {o['count']} ({o['report_id']})" not in text:
                    raise ValueError("incomplete benchmark")
                if o["event"]=="outbound_click":
                    pairs=[(row["delivery"],event) for row in d["deliveries"] for event in row["outcome_reports"]
                           if event["event"]==o["event"] and row["delivery"]["delivery_id"]!=ref]
                    if len(pairs)!=1:
                        return clear,["unmatched benchmark"]
                    for delivery,event in [(b["delivery"],o),*pairs]:
                        n=delivery["impressions"]
                        if not n or event["count"] is None or event["report_id"] not in cited or (
                                f"{event['count']}/{n} = {100*event['count']/n:.4f}%" not in text):
                            return clear,["unverified benchmark rate"]
                elif not any(flag in text.lower() for flag in ("partial export","incomplete")):
                    return clear,["benchmark window"]
    if funnel:
        count=0
        for m,b in zip(x.metrics,d["deliveries"],strict=True):
            if not any(s["eligible"] and s["scope_id"]==m.scope_id for s in d["scopes"]):
                continue
            for e in b["outcome_reports"]:
                if e["stage"]=="funnel":
                    if e["count"] is None or (e["settles_on"] and e["settles_on"]>r.as_of.isoformat()):
                        return clear,["unsettled funnel"]
                    if e["report_id"] not in cited or f"{e['event']} {e['count']} is an earlier step. Only {m.outcomes} meet {r.success_event}" not in text:
                        raise ValueError("incomplete funnel")
                    count+=1
        if not count:
            return clear,["missing funnel"]
    if ranking and not re.search(r"\b(image|video|copy|caption|visual|asset|edit|test design|what to keep|explain)\b",q):
        clear.add("creative")
    if breakdown or benchmark or funnel:
        clear.add("additional analysis")
    return clear,[]

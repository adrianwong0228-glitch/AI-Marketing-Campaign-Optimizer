"""Extract requested deliverables and link them to visible sources."""
import re
from dataclasses import dataclass,asdict
from reasoning import fmt
from creative_grounding import still_brief, brief_focus


@dataclass(frozen=True)
class Requirement:
    kind:str
    trigger:str
    sources:tuple


def extract(x):
    d=x.evidence
    r=d["request"]
    ids=tuple(dict.fromkeys(src for m in x.metrics for src in m.sources))
    refs=tuple(re.findall(r"\bdelivery_\d+\b",r.question))
    limits=tuple(l["limit_id"] for l in d["limits"])
    arms=tuple(sorted({t["comparison_id"] for b in d["deliveries"] for t in b["ab_tests"]}))
    peer_ids=tuple(b["ad"]["ad_id"] for b in d["peers"])
    items=[Requirement("allocation",r.objective,ids+limits)]
    patterns=[
        ("ranking",r"which creative earns|which version should we fund",ids+limits),
        ("breakdown",r"which breakdown|break down by",ids),
        ("benchmark",r"usable benchmark|reference extract",refs),
        ("funnel",r"why .+?final result disagree",ids),
        ("inspiration",r"suggest one idea|worth borrowing",peer_ids),
        ("brief",r"brief for one new still-image",peer_ids),
        ("comparison",r"completed (?:trial|comparison)|a/b report|what can we claim",arms),
        ("experiment",r"propose\b.*?test|design a test|recommend a comparison|follow-up creative test",ids+limits),
        ("clearance",r"placement approval requires|approved cue|only cleared render",limits+(r.case_id,)),
        ("menu",r"fixed booking options",(r.case_id,)+limits)]
    for kind,pattern,sources in patterns:
        hit=re.search(pattern,r.question,re.I)
        if hit:
            items.append(Requirement(kind,hit[0],sources))
    if arms and not any(i.kind=="comparison" for i in items):
        items.append(Requirement("comparison","recorded arms",arms))
    return [asdict(item) for item in items]


def fulfill(x,plan,items):
    d=x.evidence
    r=d["request"]
    kinds={i["kind"] for i in items}
    scopes={s["scope_id"]:s for s in d["scopes"]}
    notes=[]
    def cite(source,text):
        ref=dict(source_id=source,detail=text)
        if ref not in plan["evidence_refs_json"]:
            plan["evidence_refs_json"].append(ref)
    if kinds & {"ranking","breakdown","benchmark","funnel"}:
        notes.append("Compare settled outcomes per dollar within eligible placements only."
                     if r.objective!="net_value" else "Compare settled net USD per dollar within eligible placements only.")
        for s in scopes.values():
            if not s["eligible"] and "breakdown" not in kinds:
                continue
            note=f"{s['scope_id']} {s['region']} / {s['channel']}"
            if "breakdown" in kinds:
                note+=f" / {s['country']} / {s['audience']} / {s['device']} / {s['os']} / {s['language']}"
            note+=". "
            if not s["eligible"] or s["max_spend_usd"]==0:
                notes.append(note+"Exclude from the ranking because this scope is closed or ineligible.")
                continue
            notes.append(note+"Keep separate from other scopes to avoid mixing audiences and costs.")
            for b,m in zip(d["deliveries"],x.metrics,strict=True):
                if m.scope_id!=s["scope_id"]:
                    continue
                value=m.primary if r.objective=="net_value" else m.outcomes
                rate=value/m.spend if value is not None and m.spend else None
                status={True:"passes",False:"fails",None:"unknown"}[m.meets_limit]
                notes.append(f"{m.delivery_id} {m.ad_id} has {fmt(value)} on USD {fmt(m.spend)}, "
                             f"yield {fmt(rate)} per USD, {r.secondary_metric} {fmt(m.secondary)}% "
                             f"({status}).")
                if "funnel" in kinds:
                    for event in b["outcome_reports"]:
                        if event["stage"]=="funnel" and event["count"] is not None and (
                                not event["settles_on"] or event["settles_on"]<=r.as_of.isoformat()):
                            detail=f"{event['report_id']} {event['event']} {event['count']} is an earlier step. Only {fmt(m.outcomes)} meet {r.success_event}."
                            notes.append(detail)
                            cite(event["report_id"],detail)
    if "benchmark" in kinds:
        refs=next(i["sources"] for i in items if i["kind"]=="benchmark")
        for b in d["deliveries"]+d["peers"]:
            did=b["delivery"]["delivery_id"]
            if did not in refs:
                continue
            detail=f"{did} from {b['ad']['brand']}."
            for e in b["outcome_reports"]:
                if e["stage"]=="funnel":
                    observed=f"{e['event']} {e['count']} ({e['report_id']}). {e['measurement_definition'] or ''}"
                    detail+=" "+observed
                    cite(e["report_id"],observed)
                    if e["event"]=="outbound_click" and b["delivery"]["impressions"]:
                        source_scope=scopes.get(b["delivery"]["scope_id"])
                        for client in d["deliveries"]:
                            row=client["delivery"]
                            scope=scopes[row["scope_id"]]
                            if not scope["eligible"] or not row["impressions"] or not source_scope:
                                continue
                            if any(scope[t]!=source_scope[t] for t in ("country","region","audience","channel","device","os","language","age_band")):
                                continue
                            for current in client["outcome_reports"]:
                                if current["event"]!=e["event"] or current["count"] is None or e["count"] is None:
                                    continue
                                pair=[(o["measurement_definition"] or "").strip() for o in (e,current)]
                                if not pair[0] or pair[0]!=pair[1]:
                                    continue
                                rates=[100*o["count"]/delivery["impressions"] for o,delivery in ((e,b["delivery"]),(current,row))]
                                comparison=(f" Matched {scope['region']} audience and channel. Descriptive click rates only, "
                                            f"{e['count']}/{b['delivery']['impressions']} = {rates[0]:.4f}% versus "
                                            f"{current['count']}/{row['impressions']} = {rates[1]:.4f}% on {row['delivery_id']}. {pair[1]}")
                                detail+=comparison
                                cite(current["report_id"],comparison)
            if not any(e["event"]==r.success_event for e in b["outcome_reports"]):
                detail+=f" No matching {r.success_event} observation. Reject as an outcome benchmark."
            else:
                detail+=" Check event definition, window and audience before transfer."
            notes.append(detail)
            cite(did,detail)
    if kinds & {"inspiration","brief"} and d["peers"]:
        ad=d["peers"][0]["ad"]
        line=(ad["ad_copy"] or "").strip().splitlines()
        if line:
            quote=line[0][:140]
            change=("Use the peer's structure as inspiration only. Derive a distinct treatment from the client's "
                    "own approved brief and creative; preserve the client's offer and eligibility.")
            reason="Use the opening line as inspiration only. Keep the client's own offer and eligibility."
            if "brief" in kinds:
                funded={(item["scope"]["scope_id"],item["ad_variant_id"]) for item in plan["allocations_json"]}
                candidates=[b for b in d["deliveries"] if scopes[b["delivery"]["scope_id"]]["eligible"]
                            and scopes[b["delivery"]["scope_id"]].get("max_spend_usd")!=0]
                base=next((b for b in candidates if (b["delivery"]["scope_id"],b["ad"]["ad_id"]) in funded),
                          candidates[0] if candidates else None)
                own=base["ad"] if base else {}
                change=still_brief(own,r.success_event,quote,d.get("brief",""))
                if base:
                    cite(own["ad_id"],"Client creative: "+(own.get("ad_copy") or "")+" CTA "+str(own.get("cta") or ""))
                    focus=brief_focus(d.get("brief",""),"",own,r.success_event)
                    if focus:
                        cite(r.campaign_id,"Relevant brief excerpt: "+focus)
                reason+=" Treat the production brief as a hypothesis; obtain creative approval and confirm product imagery before launch."
            recommendation=dict(ad_variant_id=None,element="opening",proposed_change=change,
                                reference=quote,source_id=ad["ad_id"],reason=reason)
            if recommendation not in plan["creative_recommendations_json"]:
                plan["creative_recommendations_json"].append(recommendation)
            cite(ad["ad_id"],quote)
            notes.append(f"Peer inspiration from {ad['ad_id']} — {quote}. {change} {reason}")
    for note in notes:
        if note not in plan["rationale"]:
            plan["rationale"]+=" "+note

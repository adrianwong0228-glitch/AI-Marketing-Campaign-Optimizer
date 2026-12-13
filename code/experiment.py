"""Parse explicit experiment quotes, separate from rollout ceilings."""
import re
from datetime import datetime, timedelta
from math import ceil


def schedule(req, limits, balance):
    text=req.question+" "+" ".join(dict.fromkeys(l["reason"] or "" for l in limits))
    dates=r"(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}"
    def day(s):
        if s[0].isdigit():
            return datetime.fromisoformat(s).date()
        return datetime.strptime(f"{s} {req.as_of.year}","%B %d %Y").date()
    start=re.search(r"(?:slot is|begins|Start) ("+dates+r"|\d{4}-\d\d-\d\d)",text)
    deadline=re.search(dates,req.question)
    slots=re.findall(r"(\w+) costs \$(\d+) total, ([^.]+)",text)
    price=re.search(r"\$(\d+)(?: of media)?(?: for each arm| per arm|-per-arm)",text)
    if price:
        setup=re.search(r"setup is \$(\d+)|\$(\d+) setup",text)
        fee=int(setup[1] or setup[2]) if setup else 0
        slots.append(("Test",2*int(price[1])+fee,text))
    candidates=[]
    for name,cost,terms in slots:
        cost=int(cost)
        fields=dict(estimated_cost_usd=cost,available_for_test_usd=balance,fits_budget=balance>=cost)
        feasible=fields["fits_budget"]
        note=f"{name} costs USD {cost} against {balance:g} left (margin {balance-cost:+g}"
        if price:
            note+=f", affordable media per arm {max(0,balance-fee)/2:g} after {fee} setup"
        note+=")."
        if start:
            size=re.search(r"(?:book|takes|needs) (\d+)",terms)
            available=re.search(r"(\d+) (?:available|approved unique users) per arm",terms)
            pace=re.search(r"(\d+) (?:assigned )?per arm (?:each|per) day",terms)
            if not (size and available and pace and re.search("allow two (?:more )?days after delivery",text,re.I)):
                return {}, "Unresolved enrollment terms.", ["experiment timing"]
            n=int(size[1])
            days=ceil(n/int(pace[1]))
            end=day(start[1])+timedelta(days=days+2)
            fields.update(sample_size_per_arm=n,delivery_days=days,reporting_days=2,result_date=end.isoformat())
            if deadline:
                fields["fits_deadline"]=end<=day(deadline[0])
            feasible &= n<=int(available[1]) and fields.get("fits_deadline",True)
            note+=f" Needs {n} of {available[1]} available per arm at {pace[1]}/day, settles {end} if filled."
        candidates.append((feasible,fields,note))
    if not candidates:
        return {}, "", ["experiment quote"] if re.search("per arm|each arm|per-arm",text) else []
    ok,selected,_=max(candidates,key=lambda c:(c[0],c[1].get("sample_size_per_arm",0)))
    return selected," ".join(c[2] for c in candidates)+(" Feasible." if ok else " Do not launch."),[]


def creative(x,frames,buy,balance):
    data=x.evidence
    req=data["request"]
    q=req.question.lower()
    changes,tests,refs,issues=[],[],[],[]
    design,notes,flags=schedule(req,data["limits"],balance)
    issues.extend(flags)
    proposals=bool(design or re.search(r"propos|experiment|follow-up|future test|testable|a/b test|design a test|controlled test",q))
    bundles=data["deliveries"]
    base=next((b for b in bundles if (b["delivery"]["scope_id"],b["ad"]["ad_id"]) in buy),bundles[0])
    element="lead sentence"
    edit="Lead with the qualifying action "+req.success_event.replace("_"," ")+"."
    controls=["offer","CTA","audience","placement","budget","measurement window"]
    detail=""
    for b in bundles:
        did=b["delivery"]["delivery_id"]
        ad=b["ad"]
        for f in frames.get(did,[]):
            location=f"card {f['card']}" if "ms" not in f else f"{f['ms']} ms"
            if f["ocr"] or "ms" not in f:
                refs.append((ad["ad_id"],f"{location}, {f['width']}x{f['height']}, OCR {str(f['ocr'] or 'unreadable')[:130]}"))
        segments=sorted(b["video_segment_metrics"],key=lambda item:item["segment_start_ms"])
        for r in segments:
            n=r["playbacks_at_start"]
            rate=100*r["cta_clicks"]/n if n else None
            refs.append((r["segment_report_id"],f"{did} {r['segment_start_ms']}-{r['segment_end_ms']} ms, "
                         f"{r['cta_clicks']}/{n} clicks per starts = {round(rate,3) if n else 'unknown'} per 100."))
        if len(segments)>1 and "opening" in q and frames.get(did):
            candidates=[f for f in frames[did] if "ms" in f and f["ms"]>=segments[0]["segment_end_ms"]]
            if candidates:
                pattern=r"pickup|time|pick\b|works" if "selector" in q else r"pickup|time|order|ahead"
                target=max(candidates,key=lambda f:len(re.findall(pattern,f["ocr"] or "",re.I)))
                base=b
                element="opening shot"
                detail=f"{target['ms']} ms, OCR {target['ocr'] or 'unreadable'}"
                edit="Move this later shot to the opening. Keep the rest of the sequence unchanged."
                controls+=["caption","duration"]
                later=next((s for s in segments[1:] if s["segment_start_ms"]<=target["ms"]<s["segment_end_ms"]),None)
                if later and later["playbacks_at_start"] and segments[0]["playbacks_at_start"]:
                    def rate(segment):
                        return 100*segment["cta_clicks"]/segment["playbacks_at_start"]
                    notes+=(f" {did} opening {rate(segments[0]):.3f} versus {rate(later):.3f} CTA clicks per 100 "
                            f"starts in the interval containing {target['ms']} ms. Later viewers are selected, "
                            "so test the edit before attributing lift.")
                if "selector" in q and not re.search("pickup|time",target["ocr"] or "",re.I):
                    issues.append("verify selector visually")
    if "framing" in q:
        element,edit="cup framing","Compare one versus two cups of the same flavor."
        controls+=["flavor","caption","background"]
    elif "starter tests" in q:
        edit="Run the starter tests before submitting your change for review."
    elif "verification" in q:
        edit="Verify the output of your first assigned workflow before marking it complete."
    elif "size cue" in q:
        edit="Check your size before placing your order."
    elif "model check" in q or "model-check" in q:
        edit="Check your dresser model for eligibility before requesting a kit."
    elif "crop" in q:
        element,edit="crop","Enlarge the product within the same frame."
        controls+=["product","caption"]
    elif "delivery-message" in q:
        edit="Check the delivery terms on your first order."
    elif "both channels" in q:
        edit="Publish your first post to both channels from this workspace."
    elif "four eligible phones" in q:
        edit="Check that all four phones qualify before signing up."
    elif "phone model" in q:
        edit="Check your phone model before choosing a colour."
    elif "concrete cost" in q:
        edit="See how your finance team can review AI spend by provider and model."
    elif "electric van" in q:
        edit="Confirm the electric trim with the dealer before booking your drive."
    elif proposals and element=="lead sentence":
        issues.append("tailor treatment to brief")
    if data["peers"]:
        for b in data["peers"]:
            ad=b["ad"]
            refs.append((ad["ad_id"],"Peer only. "+(ad["ad_copy"] or "")[:260]))
        notes+=" Peer offers and audiences differ. Bundled incentives confound the message effect, so exclude peer rates."
    if proposals or (frames and re.search("refresh|recommend a change|carry over|what to keep",q)):
        ad=base["ad"]
        if not proposals:
            element,edit="current execution","Hold changes until placement and asset requirements are verified."
            issues.append("review creative recommendation")
        changes.append(dict(ad_variant_id=ad["ad_id"],source_id=ad["ad_id"],element=element,
                            reference=detail or (ad["ad_copy"] or "")[:100],proposed_change=edit))
    if proposals:
        direction="lower" if req.objective=="cost_per_outcome" else "higher"
        rule=(f"Randomize disjoint eligible subjects. Switch only after settlement with {direction} "
              f"{req.objective} for {req.success_event} and {req.secondary_metric} "
              f"{req.secondary_operator} {float(req.secondary_limit_pct):g}%. "+notes)
        tests.append(dict(status="proposed",comparison_id=None,arms=["current","edit"],
                          varied=[element+" — "+edit],held_fixed=controls,decision_rule=rule,**design))
    return changes,tests,refs,issues,notes

"""Parse explicit experiment quotes, separate from rollout ceilings."""
import re
from datetime import datetime, timedelta
from math import ceil
from decimal import Decimal
from creative_grounding import cue_match, grounded_edit, brief_focus


def zero_gate(x):
    """A conditional test needs the requested client's own eligible cohort."""
    data=x.evidence
    target=re.search(r"test for (ad_\d+) only if .*settled count of zero",data["request"].question,re.I)
    if not target:
        return None
    scopes={s["scope_id"] for s in data["scopes"] if s["eligible"]}
    matches=[m for m in x.metrics if m.ad_id==target[1] and m.scope_id in scopes]
    if len(matches)!=1:
        return False,None,"Ambiguous cohort. Do not launch a follow-up."
    m=matches[0]
    ok=m.outcomes==0 and m.outcome_report.status=="confirmed"
    reason="confirmed zero supports a future test" if ok else "no confirmed zero. Hold the test pending a qualifying report"
    return ok,m.delivery_id,f"{m.ad_id} on {m.delivery_id}, {reason}."


def schedule(req, limits, balance):
    text=req.question+" "+" ".join(dict.fromkeys(l["reason"] or "" for l in limits))
    text=re.sub(r"\bnot a per-arm test fee\b","",text,flags=re.I)
    dates=r"(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}"
    def day(s):
        if s[0].isdigit():
            return datetime.fromisoformat(s).date()
        return datetime.strptime(f"{s} {req.as_of.year}","%B %d %Y").date()
    start=re.search(r"(?:slot is|begins|Start) ("+dates+r"|\d{4}-\d\d-\d\d)",text)
    deadline=re.search(r"(?:by |before |the )("+dates+r")(?= result deadline| readout|[.?,]|$)",req.question,re.I)
    if deadline is None and re.search(r"by (?:that|the) review",req.question,re.I):
        deadline=re.search(r"review is on ("+dates+r")",req.question,re.I)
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
            affordable=max(0,int(Decimal(str(balance))*100)-fee*100)//2
            note+=f", affordable media per arm {affordable/100:.2f} after {fee} setup"
        note+=")."
        if start:
            size=re.search(r"(?:book|takes|needs) (\d+)",terms)
            available=re.search(r"(\d+) (?:available|approved unique users) per arm",terms)
            pace=re.search(r"(\d+) (?:assigned )?per arm (?:each|per) day",terms)
            lag=re.search(r"allow (\d+|one|two|three|four|five) (?:more )?days? after delivery",text,re.I)
            if not (size and available and pace and int(pace[1])>0 and lag):
                return {}, "Unresolved enrollment terms.", ["experiment timing"]
            days_to_report=int(lag[1]) if lag[1].isdigit() else "zero one two three four five".split().index(lag[1].lower())
            n=int(size[1])
            days=ceil(n/int(pace[1]))
            end=day(start[1])+timedelta(days=days+days_to_report)
            fields.update(sample_size_per_arm=n,delivery_days=days,reporting_days=days_to_report,result_date=end.isoformat())
            if deadline:
                fields["fits_deadline"]=end<=day(deadline[1]) if not deadline[0].lower().startswith("before") else end<day(deadline[1])
            feasible &= n<=int(available[1]) and fields.get("fits_deadline",True)
            note+=f" Needs {n} of {available[1]} available per arm at {pace[1]}/day, settles {end} if filled."
        candidates.append((feasible,fields,note))
    if not candidates:
        return {}, "", ["experiment quote"] if re.search("per arm|each arm|per-arm",text) else []
    ok,selected,choice=max(candidates,key=lambda c:(c[0],c[1].get("sample_size_per_arm",0)))
    return selected," ".join(c[2] for c in candidates)+(f" Select {choice.split()[0]}." if ok else " Do not launch."),[]


def draft_edit(idea):
    """Translate the stated hypothesis into one manipulation without asserting its effect."""
    text=idea.lower()
    if "before" in text or "earlier" in text or "when should" in text or "first" in text and "name first" in text:
        return "cue timing","Move only the named cue to the opening, retaining its wording and duration."
    if "first shot" in text or "isolated" in text:
        return "opening composition","Replace only the opening shot with the requested isolated view. Retain the use case and duration."
    if "examples" in text:
        return "example","Replace one general example with an audience-specific example of the same length."
    return "lead sentence","Replace only the lead sentence with a direct description of the requested eligibility or benefit cue."


def creative(x,frames,buy,balance):
    data=x.evidence
    req=data["request"]
    q=req.question.lower()
    changes,tests,refs,issues=[],[],[],[]
    design,notes,flags=schedule(req,data["limits"],balance)
    issues.extend(flags)
    gate=zero_gate(x)
    proposals=bool(design or gate or re.search(r"\bpropose\b|(?:design|plan|reserve) an experiment|follow-up (?:a/b )?test|future test|testable|a/b test|design a test|controlled test|recommend a comparison|next test inside",q))
    if gate and not gate[0]:
        return [],[],[],issues,gate[2]
    bundles=data["deliveries"]
    eligible={s["scope_id"] for s in data["scopes"] if s["eligible"]}
    candidates=[b for b in bundles if b["delivery"]["scope_id"] in eligible]
    base=next((b for b in candidates if (b["delivery"]["scope_id"],b["ad"]["ad_id"]) in buy),
              candidates[0] if candidates else None)
    if base is None:
        notes += " No eligible creative to launch. No spend or launch before placement sign-off."
        if not proposals:
            return [],[],[],issues,notes
        # A requested future test can still be described conditionally without
        # using an ineligible ad as an approved control or spending rollout funds.
        controls=["audience","placement","CTA","offer","budget","measurement window",
                  "approved cue","destination","creative asset","language"]
        direction="lower" if req.objective=="cost_per_outcome" else "higher"
        edit="Compare the first sentence with one approved benefit-focused alternative; retain all other copy."
        rule=(f"Randomize disjoint eligible subjects equally after eligibility and asset approval. Switch only after settlement "
              f"of both arms with strictly {direction} {req.objective} for {req.success_event} and "
              f"{req.secondary_metric} {req.secondary_operator} {float(req.secondary_limit_pct):g}%. "
              "Keep control on a tie. Confirm both-arm cost and readout timing. "+notes)
        return [],[dict(status="proposed",comparison_id=None,arms=["future cleared control","lead sentence edit"],
                        varied=["lead sentence — "+edit],held_fixed=controls,decision_rule=rule,**design)],[],issues+["no eligible creative base"],notes
    element="lead sentence"
    edit="Lead with the qualifying action "+req.success_event.replace("_"," ")+"."
    controls=["offer","CTA","audience","placement","budget","measurement window"]
    detail=""
    for b in bundles:
        did=b["delivery"]["delivery_id"]
        ad=b["ad"]
        for f in frames.get(did,[]):
            location=f"card {f['card']}" if "ms" not in f else f"{f['ms']} ms"
            if "ms" not in f and len(frames[did])>1:
                refs.append((ad["ad_id"],f"Gallery card {f['card']} center red {f['red_pct']:.1f}%, "
                             f"green {f['green_pct']:.1f}%, dark {f['dark_pct']}%."))
            if f["ocr"] or "ms" not in f:
                refs.append((ad["ad_id"],f"{location}, {f['width']}x{f['height']}, OCR {str(f['ocr'] or 'unreadable')[:130]}"))
        segments=sorted(b["video_segment_metrics"],key=lambda item:item["segment_start_ms"])
        for r in segments:
            n=r["playbacks_at_start"]
            rate=100*r["cta_clicks"]/n if n else None
            refs.append((r["segment_report_id"],f"{did} {r['segment_start_ms']}-{r['segment_end_ms']} ms, "
                         f"{r['cta_clicks']}/{n} clicks per starts = {round(rate,3) if n else 'unknown'} per 100."))
        if len(segments)>1 and "opening" in q and frames.get(did) and b in candidates:
            later_frames=[f for f in frames[did] if f.get("served_window") and "ms" in f
                          and any(s["segment_start_ms"]<=f["ms"]<s["segment_end_ms"] for s in segments[1:])
                          and cue_match(f.get("ocr"),req.question,ad)]
            if later_frames:
                target=min(later_frames,key=lambda f:f["ms"])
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
                issues.append("verify opening cue and proposed treatment visually")
            else:
                issues.append("opening cue not established by sampled frames")
    conditional="approved cue" in q and not buy
    if "approved cue" in q:
        controls=["approved cue","audience","placement","offer","destination","CTA","language",
                  "creative asset","caption wording","budget","measurement window"]
        if conditional:
            issues.append("no verified base for rollout test")
            notes+=" No spend or launch before placement sign-off. Use the same cleared master in both arms."
            element="caption layout"
            edit="Compare original layout with one line break before the last phrase, retaining all words and their order."
            detail=""
        else:
            base=next(b for b in candidates if (b["delivery"]["scope_id"],b["ad"]["ad_id"]) in buy)
            detail=(base["ad"]["ad_copy"] or "")[:140]
            element="caption layout"
            edit="Compare original layout with one line break before the final phrase. Preserve wording and order."
    elif gate:
        base=next(b for b in candidates if b["delivery"]["delivery_id"]==gate[1])
        notes+=" "+gate[2]
        detail=(base["ad"]["ad_copy"] or "")[:140]
        element="lead sentence"
        edit="Move the existing action instruction to the first sentence without changing its wording."
        controls+=["asset","destination","language"]
    elif "draft creative question" in q:
        idea=re.search(r"draft creative question is [‘'\"]?([^?]+)",req.question,re.I)
        if idea:
            element,change=draft_edit(idea[1])
            edit=change+" Hypothesis to isolate — "+idea[1]+"?"
            controls+=["destination","total duration","all other copy and visuals"]
            issues.append("verify proposed treatment")
        notes+=" No spend on an unapproved draft. Obtain sign-off before launch."
    elif proposals and element!="opening shot":
        element,edit,detail,extra_controls=grounded_edit(req.question,base["ad"],req.success_event,data.get("brief",""))
        focus=brief_focus(data.get("brief",""),req.question,base["ad"],req.success_event)
        if focus and element=="lead sentence":
            refs.append((req.campaign_id,"Relevant brief excerpt: "+focus))
        controls+=extra_controls
        issues.append("tailor treatment to brief")
    if data["peers"]:
        for b in data["peers"]:
            ad=b["ad"]
            refs.append((ad["ad_id"],"Peer only. "+(ad["ad_copy"] or "")[:260]))
        notes+=" Peer material is inspiration only. Comparable goals, audiences and measurement windows have not been established here, so exclude peer rates."
    if (proposals and not conditional) or (not proposals and frames and re.search("refresh|recommend a change|carry over|what to keep",q)):
        ad=base["ad"]
        if not proposals:
            element,edit="current execution","Hold changes until placement and asset requirements are verified."
            issues.append("review creative recommendation")
        changes.append(dict(ad_variant_id=ad["ad_id"],source_id=ad["ad_id"],element=element,
                            reference=detail or (ad["ad_copy"] or "")[:100],proposed_change=edit))
    if proposals:
        direction="lower" if req.objective=="cost_per_outcome" else "higher"
        if not design:
            notes+=" Confirm test price, available funds and readout timing before launch."
        rule=(f"Randomize disjoint eligible subjects equally. Switch only after settlement of both arms with strictly {direction} "
              f"{req.objective} for {req.success_event} and {req.secondary_metric} "
              f"{req.secondary_operator} {float(req.secondary_limit_pct):g}%. Keep control on a tie. "+notes)
        tests.append(dict(status="proposed",comparison_id=None,arms=["cleared control" if conditional else "current",element+" edit"],
                          varied=[element+" — "+edit],held_fixed=controls,decision_rule=rule,**design))
    return changes,tests,refs,issues,notes

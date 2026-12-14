"""Offline decision API with independent verification and bounded repair."""
import io
import json
import re
from api import EvidenceAPI, Trace
from allocation_check import verify_allocation, verify_source_limits
from budget import build, what_if_budget
from contract import HEADER, decode, decision_metric
from experiment import creative
from media import Media
from optimization import cents
from reasoning import fmt, interpret, summary, without_placement
from verify import verify, source_db
from review import inspect_test, block_review
from requirements_map import extract, fulfill
from completeness import completeness
from comparison_evidence import enrich_comparisons, verify_comparison_details


def semantic_needs(x):
    q=x.evidence["request"].question.lower()
    topics={
        "creative":r"visual|image|video|frame|crop|peer|caption|wording|creative|copy|opening|gallery|shot|artwork",
        "test design":r"propos|experiment|follow-up|future test|testable|a/b test|design a test",
        "additional analysis":r"explain|how many|stress|headroom|benchmark|contrast|sensitivity|reopen|what would|why|what if",
    }
    needs=[label for label,pattern in topics.items() if re.search(pattern,q)]
    if x.evidence["peers"]:
        needs.append("peer comparability")
    if any(b["ab_tests"] for b in x.evidence["deliveries"]):
        needs.append("assignment validity")
    return needs


def encode(plan):
    return {k:json.dumps(plan[k],ensure_ascii=False,allow_nan=False,separators=(",",":"))
            if k.endswith("_json") else str(plan[k]) for k in HEADER}


def evidence(x,booking):
    data=x.evidence
    r=data["request"]
    refs=[(r.case_id,f"As of {r.as_of}, USD {r.budget_usd}, {r.secondary_metric} {r.secondary_operator} {r.secondary_limit_pct}%."),
          (r.campaign_id,"Qualifying outcome "+r.success_event)]
    for s in data["scopes"]:
        refs.append((s["scope_id"],f"{s['region']} {s['channel']} {s['language']} eligible={bool(s['eligible'])}, cap {s['max_spend_usd']}"))
    for l in data["limits"]:
        refs.append((l["limit_id"],f"{l['ad_id']} cap {l['max_spend_usd']}, capacity {l['remaining_capacity']}. {l['reason']}"))
    for b,m in zip(data["deliveries"],x.metrics,strict=True):
        refs.extend([(m.delivery_id,summary(r,m)),(m.ad_id,(b["ad"]["ad_copy"] or "")+" CTA "+str(b["ad"]["cta"]))])
        refs.extend((row["comparison_id"],row["arm_id"]+" "+row["assignment_method"]) for row in b["ab_tests"])
        for obs in [m.outcome_report,m.secondary_report]:
            if obs.row:
                refs.append((obs.row["report_id"],summary(r,m)+f". {obs.reason}. Settlement {obs.row['settles_on']} vs decision {r.decision_deadline}."))
            refs.extend((rid,"Excluded. "+why) for rid,why in obs.excluded)
        scenario=booking.sensitivity.get(m.delivery_id)
        if scenario and scenario.source_id in m.sources:
            refs.append((scenario.source_id,f"Margin {fmt(scenario.observed_headroom_pp)} pp. Numerator "
                         f"{scenario.delta:+d} gives {fmt(scenario.hypothetical_rate)}%, pass={scenario.hypothetical_pass}."))
    return refs


def metrics_for_output(x):
    eligible={s["scope_id"] for s in x.evidence["scopes"] if s["eligible"]}
    return [decision_metric(x.evidence["request"],m) for m in x.metrics if m.scope_id in eligible]


def evaluate(plan,x,view,booking,db,issues,frames=None):
    verify(x,db)
    r=x.evidence["request"]
    checked=decode(encode(plan))
    if checked["case_id"]!=r.case_id or checked["decision_metrics_json"]!=metrics_for_output(x):
        raise ValueError("historical output mismatch")
    funded=checked["allocations_json"]
    amounts={(a["scope"]["scope_id"],a["ad_variant_id"]):cents(a["allocation_usd"]) for a in funded}
    if len(amounts)!=len(funded) or sum(amounts.values())+cents(checked["unallocated_budget_usd"])!=cents(r.budget_usd):
        raise ValueError("budget reconciliation")
    if booking.plan:
        verify_allocation(booking.problem,booking.plan)
        verify_source_limits(view,booking.plan)
    if amounts!=(booking.plan.amounts if booking.plan else {}):
        raise ValueError("decision mismatch")
    refs={a["source_id"] for a in checked["evidence_refs_json"]}
    required={s for m in x.metrics for s in m.sources}
    required.update(l["limit_id"] for l in x.evidence["limits"])
    known=set(required)
    for bundle in x.evidence["deliveries"]+x.evidence["peers"]:
        known.add(bundle["delivery"]["delivery_id"])
        known.add(bundle["ad"]["ad_id"])
        for table,field in (("outcome_reports","report_id"),("secondary_reports","report_id"),
                            ("ab_tests","comparison_id"),("video_segment_metrics","segment_report_id")):
            known.update(item[field] for item in bundle[table])
    known.update(s["scope_id"] for s in x.evidence["scopes"])
    if refs-known:
        raise ValueError("unknown evidence reference")
    authorized=set()
    for item in booking.semantic_evidence:
        if "placement" not in item:
            continue
        key=item["placement"]
        bundle=next(b for b in x.evidence["deliveries"] if b["delivery"]["delivery_id"]==item["delivery"])
        if key!=(bundle["delivery"]["scope_id"],bundle["ad"]["ad_id"]) or not any(
                l["limit_id"]==item["source"] and (l["scope_id"],l["ad_id"])==key
                and item["rule"] in l["reason"].lower() for l in x.evidence["limits"]):
            raise ValueError("placement attribution")
        if "Supporting frame " in item["observation"]:
            match=re.search(r"Supporting frame (\d+) ms shows (.+), OCR ",item["observation"])
            if not match or not any(f.get("ms")==int(match[1]) and
                    " ".join((f["ocr"] or "").lower().split())==match[2] and any(
                    seg["segment_start_ms"]<=f["ms"]<seg["segment_end_ms"]
                    for seg in bundle["video_segment_metrics"]) for f in (frames or {}).get(item["delivery"],[])):
                raise ValueError("unsupported secondary frame")
        if ", OCR " in item["observation"]:
            quote=item["observation"].split(", OCR ",1)[1]
            if not any(quote==" ".join((f["ocr"] or "").lower().split()) for f in (frames or {}).get(item["delivery"],[])):
                raise ValueError("unverified OCR quote")
        authorized.add(key)
    if authorized and not amounts.keys()<=authorized:
        raise ValueError("placement not authorized")
    if required-refs:
        raise ValueError("missing sources "+str(sorted(required-refs)))
    arms={}
    for b in x.evidence["deliveries"]:
        for item in b["ab_tests"]:
            arms.setdefault(item["comparison_id"],set()).add(item["arm_id"])
    observed={}
    assignment_checks=[]
    review=list(issues)
    inspect_test(x,checked)
    if any("not a per-arm test fee" in (l["reason"] or "").lower() for l in x.evidence["limits"]):
        if not block_review(x,checked):
            review.append("verify fixed reservation against signed terms")
    for change in checked["creative_recommendations_json"]:
        if change.get("source_id") and change["source_id"] not in refs:
            raise ValueError("unsupported creative source")
        if "approved cue" in r.question.lower() and change["ad_variant_id"] not in {ad for _,ad in amounts}:
            raise ValueError("unsupported test base")
    for c in checked["comparisons_json"]:
        if c["status"]=="analyzed":
            deliveries={a["delivery_id"] for b in x.evidence["deliveries"] for a in b["ab_tests"]
                        if a["comparison_id"]==c["comparison_id"]}
            if not deliveries or any(d not in c["finding"] for d in deliveries):
                raise ValueError("incomplete assignment evidence")
            if c["comparison_id"] in observed:
                raise ValueError("duplicate comparison")
            assignment_checks.append(verify_comparison_details(x,c,amounts,frames))
            observed[c["comparison_id"]]=set(c["arms"])
            if not c["varied"] or not c["held_fixed"]:
                review.append("comparison design missing")
        else:
            if "fits_budget" in c and (c["available_for_test_usd"]!=checked["unallocated_budget_usd"] or
                c["fits_budget"]!=(c["estimated_cost_usd"]<=c["available_for_test_usd"])):
                raise ValueError("experiment budget")
            if r.secondary_metric not in c["decision_rule"] or r.objective not in c["decision_rule"]:
                review.append("switch criteria")
    if arms!=observed:
        review.append("comparison coverage")
    q=r.question.lower()
    if re.search(r"\bpropose\b|design a test|testable|follow-up test|recommend a comparison",q) and not any(
            c["status"]=="proposed" for c in checked["comparisons_json"]):
        review.append("proposal missing")
    cleared,unmet=completeness(x,checked)
    review.extend(unmet)
    if arms and arms==observed and assignment_checks and all(assignment_checks):
        cleared.add("assignment validity")
    for topic in semantic_needs(x):
        if topic not in cleared:
            review.append("local checks only, verify "+topic)
    return sorted(set(review))


def correct(plan,x,booking,trace,check,frames=None):
    """Repair only defects with an authoritative local source. Never edit an exported CSV."""
    for attempt in range(3):
        try:
            return check()
        except ValueError as exc:
            if attempt==2:
                raise
            action=str(exc)
            if action in {"incomplete ranking","incomplete benchmark","incomplete breakdown","incomplete funnel"}:
                before=encode(plan)
                fulfill(x,plan,extract(x))
                if before==encode(plan):
                    raise
            elif action.startswith("missing sources"):
                cited={ref["source_id"] for ref in plan["evidence_refs_json"]}
                plan["evidence_refs_json"].extend(dict(source_id=k,detail=v) for k,v in evidence(x,booking)
                                                if k not in cited)
            elif action=="historical output mismatch":
                r=x.evidence["request"]
                plan["decision_metrics_json"]=metrics_for_output(x)
            elif action=="budget reconciliation" and booking.plan:
                plan["unallocated_budget_usd"]=booking.plan.remaining/100
            elif action in {"test gate","missing required proposal","test controls","experiment budget"}:
                amounts=booking.plan.amounts if booking.plan else {}
                changes,tests,refs,_,_=creative(x,frames or {},amounts,plan["unallocated_budget_usd"])
                old=plan["comparisons_json"]
                revised=[c for c in old if c["status"]=="analyzed"]+tests
                if revised==old and changes==plan["creative_recommendations_json"]:
                    raise
                plan["comparisons_json"]=revised
                plan["creative_recommendations_json"]=changes
                for k,v in refs:
                    item=dict(source_id=k,detail=v)
                    if item not in plan["evidence_refs_json"]:
                        plan["evidence_refs_json"].append(item)
            else:
                raise
            trace.record(plan["case_id"],"targeted_retry",attempt=attempt+1,reason=action)


class DecisionAPI:
    def __init__(self,archive,creative_session=None):
        self.archive=archive
        self.creative_session=creative_session
        self.media=Media(archive.root)

    def decide(self,key,run_id="local"):
        stream=io.StringIO()
        trace=Trace(stream,run_id)
        api=EvidenceAPI(self.archive,trace)
        x=api.analyze(key)
        r=x.evidence["request"]
        preliminary=build(x)
        requirements=extract(x)
        trace.record(key,"requirements",items=requirements)
        menu=any(i["kind"]=="menu" for i in requirements)
        trace.record(key,"adaptive_review",topics=semantic_needs(x),external_allowed=self.creative_session is not None)
        frames={}
        eligible={s["scope_id"] for s in x.evidence["scopes"] if s["eligible"]}
        explicit_media=("creative_clearance" in preliminary.unresolved or bool(re.search(
            "visual|image|video|frame|crop|opening|gallery|still|shot|artwork",r.question,re.I)))
        # Completed experiment arms are historical evidence even if their current
        # placement is ineligible. Inspect them without making them rollout candidates.
        media_bundles=[item for item in x.evidence["deliveries"] if item["ad"]["media_path"] and
                       (item["ab_tests"] or (explicit_media and item["delivery"]["scope_id"] in eligible))]
        if media_bundles:
            frames=self.media.inspect(media_bundles)
        trace.record(key,"local_media",frames=frames)
        view,b,ab,issues,notes=interpret(api,x,frames)
        amounts=b.plan.amounts if b.plan else {}
        balance=(b.plan.remaining if b.plan else b.problem.budget)/100
        ab=enrich_comparisons(x,ab,amounts,frames)
        changes,tests,refs,flags,extra=creative(x,frames,amounts,balance)
        refs+=evidence(x,b)
        if b.plan and b.problem.budget and not menu:
            reduced=b.problem.budget//2
            scenario=what_if_budget(b,str(reduced/100))
            trace.record(key,"reduced_budget",budget_cents=reduced,remaining=scenario.remaining,
                         amounts=[(*k,v) for k,v in scenario.amounts.items()])
        reasons=[f"Rank eligible placements by {r.objective} per comparable spend for {r.success_event}, "
                 f"requiring {r.secondary_metric} {r.secondary_operator} {r.secondary_limit_pct}%."]
        for check in b.checks:
            scope,ad=check.placement
            if "ineligible_scope" in check.blockers:
                continue
            reasons.append(f"{ad}/{scope} "+(", ".join(check.blockers) if check.blockers else
                f"USD {amounts.get(check.placement,0)/100:g} of ceiling {fmt(check.upper_bound)}")+".")
            if check.placement in amounts:
                metric=next(m for m in view.metrics if m.delivery_id==check.delivery_id)
                reasons.append(summary(r,metric)+".")
                if check.delivery_id in b.sensitivity and not menu:
                    risk=b.sensitivity[check.delivery_id]
                    if not risk.hypothetical_pass:
                        alt=without_placement(b.problem,check.placement)
                        verify_source_limits(view,alt)
                        trace.record(key,"hypothetical_limit_breach",source=risk.source_id,
                                     delta=risk.delta,excluded=check.placement,algorithm=alt.algorithm,
                                     objective=alt.value,remaining_cents=alt.remaining,
                                     amounts=[(*k,v) for k,v in alt.amounts.items()])
                        if re.search("stress|what if|sensitivity|headroom",r.question,re.I):
                            fallback=", ".join(f"{a}/{s} USD {v/100:g}" for (s,a),v in alt.amounts.items())
                            reasons.append(f"If {ad} loses eligibility, {fallback or 'hold all funds'}, "
                                           f"leaving USD {alt.remaining/100:g}.")
                    reasons.append(f"At fixed denominator, {risk.delta:+d} changes the rate to "
                                   f"{fmt(risk.hypothetical_rate)}% ({'pass' if risk.hypothetical_pass else 'fail'}).")
        for o in b.problem.options:
            if o.price:
                reasons.append(f"{o.key[1]} at USD {o.price/100:g} projects {fmt(o.gain*o.price)} "
                               +("net USD." if r.objective=="net_value" else "outcomes."))
        if balance:
            reasons.append(f"Keep USD {balance:g} unallocated pending clearance, settled evidence or new capacity.")
        if issues:
            reasons.append("Review "+", ".join(issues)+".")
        plan=dict(case_id=key,allocations_json=[dict(scope=dict(scope_id=s),ad_variant_id=a,allocation_usd=v/100)
                                              for (s,a),v in sorted(amounts.items())],
                  unallocated_budget_usd=balance,decision_metrics_json=metrics_for_output(x),
                  creative_recommendations_json=changes,comparisons_json=ab+tests,
                  evidence_refs_json=[dict(source_id=k,detail=v) for k,v in dict.fromkeys(refs)],
                  rationale=" ".join(reasons+notes+[extra]).strip())
        fulfill(x,plan,requirements)
        with source_db(api) as db:
            review=correct(plan,x,b,trace,lambda:evaluate(plan,x,view,b,db,issues+flags,frames),frames)
        usage=dict(calls=0,input_tokens=0,output_tokens=0,unknown_usage=0,cached_calls=0)
        if self.creative_session is not None and review:
            candidate,usage=self.creative_session.refine(x,plan,frames,self.archive.root,trace,issues=review)
            if candidate is not plan:
                try:
                    with source_db(api) as db:
                        updated=evaluate(candidate,x,view,b,db,issues+flags,frames)
                    # No model-based promotion: independent evaluator retains unresolved topics.
                    review=sorted(set(review)|set(updated))
                    note_only=all(candidate[k]==plan[k] for k in plan if k!='rationale')
                    plan=candidate
                    if note_only:
                        trace.record(key,"review_ai_applied",scope="unresolved review question only")
                    else:
                        trace.record(key,"creative_ai_applied",scope="future test edit only")
                except (ValueError,ArithmeticError):
                    trace.record(key,"creative_ai_rejected",reason="local verification")
        trace.record(key,"completeness",resolved_topics=sorted(completeness(x,plan)[0]),open_checks=review)
        verdict="REVIEW" if review else "PASS_LOCAL"
        trace.record(key,"evaluation",verdict=verdict,issues=review,semantic_model="experimental" if self.creative_session else "disabled",plan=plan)
        return dict(row=encode(plan),verdict=verdict,issues=review,trace=stream.getvalue(),**usage)

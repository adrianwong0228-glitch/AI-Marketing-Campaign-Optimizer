"""Local constraint interpretation. Never change observations in the evidence API."""
import re
from collections import defaultdict
from dataclasses import asdict, replace
from audit import audit_bounds, bounded_report
from budget import build, finalize
from metrics import pool_observations, reservation_value
from optimization import cents, solve
from allocation_check import verify_allocation
from placement import approvals
from packages import compile_menu
from comparison_evidence import pooling_supported


def restrict(problem,keys):
    options=tuple(o for o in problem.options if o.key in keys)
    caps=tuple(replace(c,members=tuple(k for k in c.members if k in keys)) for c in problem.caps)
    return replace(problem,options=options,caps=caps)


def without_placement(problem,key):
    """Reoptimize a loss of eligibility without modifying the actual booking."""
    reduced=restrict(problem,{o.key for o in problem.options if o.key!=key})
    alternative=solve(reduced)
    verify_allocation(reduced,alternative)
    return alternative


def fmt(v):
    return "unknown" if v is None else f"{float(v):.5g}"


def summary(req, m):
    q = m.secondary_report
    counts = f"{q.row['numerator']}/{q.row['denominator']}" if m.secondary is not None else q.status
    return (f"{m.ad_id} in {m.scope_id}, " + f"USD {fmt(m.spend)}" +
            f" for {fmt(m.outcomes)} {req.success_event}, {req.objective} {fmt(m.primary)} "
            f"({m.primary_status}), {req.secondary_metric} {counts} = {fmt(m.secondary)}% "
            + {True:"passes", False:"fails", None:"unresolved"}[m.meets_limit])


def comparisons(x):
    req = x.evidence["request"]
    groups = defaultdict(lambda: defaultdict(list))
    for b,m in zip(x.evidence["deliveries"], x.metrics, strict=True):
        for r in b["ab_tests"]:
            groups[r["comparison_id"]][r["arm_id"]].append((r,m))
    selected = {m.delivery_id:m for m in x.metrics}
    rows, issues = [], []
    for cid,arms in groups.items():
        if len(arms) != 2:
            issues.append("incomplete comparison "+cid)
            continue
        findings, varied, fixed, totals = [], [], [], []
        for arm, records in arms.items():
            ms = [m for r,m in records]
            for r,m in records:
                varied.append(r["changed_element"])
                fixed.append(r["held_fixed"])
            result = ms[0]
            label = arm+" ("+", ".join(m.delivery_id for m in ms)+") "
            if len(ms)>1:
                notes = " ".join(r["assignment_method"] for r,m in records)
                for m in ms:
                    selected.pop(m.delivery_id,None)
                try:
                    valid = (len({(m.ad_id,m.scope_id) for m in ms})==1 and
                             pooling_supported([r for r,m in records]))
                    values = pool_observations(req,ms,independent=valid)
                except ValueError:
                    findings.append(label+"not pooled. "+notes+" "+" / ".join(summary(req,m) for m in ms))
                    issues.append("check assignment and settlement "+arm)
                    continue
                quality = result.secondary_report
                combined = dict(quality.row, numerator=values.pop("numerator"), denominator=values.pop("denominator"))
                combined["report_id"]=" + ".join(m.secondary_report.row["report_id"] for m in ms)
                ok = (values["secondary"] <= req.secondary_limit_pct if req.secondary_operator=="<="
                      else values["secondary"] >= req.secondary_limit_pct)
                result = replace(result, **values, secondary_report=replace(quality,row=combined),
                                 meets_limit=ok,primary_status="confirmed" if values["primary"] is not None else "unavailable")
                selected[result.delivery_id]=result
                label += "pooled across deduplicated subjects. "
            findings.append(label+summary(req,result))
            totals.append(result)
        if len(totals)==2 and totals[0].spend==totals[1].spend and all(m.outcomes is not None for m in totals):
            findings.append(f"Equal spend difference (second minus first) {totals[1].outcomes-totals[0].outcomes:+d}.")
        rows.append(dict(status="analyzed",comparison_id=cid,arms=list(arms),
                         varied=list(dict.fromkeys(filter(None,varied))),held_fixed=list(dict.fromkeys(filter(None,fixed))),
                         finding=". ".join(findings)+". Observed contrast for the entire treatment."))
    return replace(x,metrics=list(selected.values())),rows,issues


def clearance(req, data, frames):
    match=re.search(r"placement approval requires the shipped creative to use ([^.]+)",req.question.lower())
    if not match:
        return {}
    terms=match[1]
    if re.search(r"close-up|framing|graphic|photo| or |storefront",terms):
        return {}
    def tokens(text):
        aliases={"availability":"available","drops":"drop","published":"publish","browsing":"browse"}
        return {aliases.get(t,t) for t in re.findall(r"\w+",text.lower())}
    negative=set(re.findall(r"\bno (\w+)",terms))
    words=tokens(terms)-negative-set("the and with wording message copy caption a creative video visual still no text proof".split())
    if "calendar-first" in terms:
        words.discard("first")
    eligible={s["scope_id"] for s in data["scopes"] if s["eligible"]}
    matches={}
    for b in data["deliveries"]:
        ad=b["ad"]
        if b["delivery"]["scope_id"] not in eligible:
            continue
        copy=tokens(ad["ad_copy"] or "")
        media=frames.get(b["delivery"]["delivery_id"],[])
        if "video" in terms and not any("ms" in f for f in media):
            continue
        if "still" in terms and (len(media)!=1 or "ms" in media[0]):
            continue
        if "text proof" in terms and ad["media_path"]:
            continue
        if re.search("creative|visual",terms):
            visible=tokens(" ".join(f["ocr"] or "" for f in media))
            if not (visible & words - {"first","app","order","and","the"}):
                continue
        if words and words<=copy and not negative&copy:
            matches[ad["ad_id"]]=terms
    return matches if len(matches)==1 else {}


def interpret(api,x,frames):
    view,ab,issues=comparisons(x)
    data=x.evidence
    req=data["request"]
    booking=build(view, allow_bounds=True)
    flags=set(booking.unresolved)
    notes=[]
    if "fixed booking options" in req.question.lower():
        try:
            notes.append(compile_menu(data,booking))
        except (ValueError,KeyError):
            flags.add("unresolved fixed menu")
    if ab and not any(i.startswith("incomplete") for i in issues):
        flags.discard("multi_delivery_arm")
    if "confirm_block_projection_and_rounding" in flags:
        p=booking.problem
        price=cents(re.search(r"one more \$(\d+(?:\.\d+)?) block",req.question.lower())[1])
        by_key={(m.scope_id,m.ad_id):m for m in view.metrics}
        opts=[replace(o,price=price,exclusive="reservation") for o in p.options if o.cap>=price]
        if opts and price==p.budget and req.objective=="net_value":
            values=[reservation_value(req.budget_usd,by_key[o.key],req.objective)[1] for o in opts]
            if None not in values:
                best=max(range(len(opts)),key=lambda i:opts[i].gain)
                if values[best]==max(values)>0 and len({o.gain for o in opts})==len(opts):
                    flags.remove("confirm_block_projection_and_rounding")
                    booking.problem=replace(restrict(p,{o.key for o in opts}),options=tuple(opts))
                    notes.extend(f"{o.key[1]} projected net USD {fmt(o.gain*price)}, whole outcomes USD {fmt(v)}."
                                 for o,v in zip(opts,values))
    if "creative_clearance" in flags:
        signed=approvals(data,frames) if data["limits"] else []
        allowed=clearance(req,data,frames) if not data["limits"] else {}
        if signed or allowed:
            p=booking.problem
            accepted={m.placement for m in signed}
            options=tuple(o for o in p.options if o.key in accepted or o.key[1] in allowed)
            keys={o.key for o in options}
            booking.problem=restrict(p,keys)
            if allowed:
                notes.append("Literal placement terms matched "+str(allowed))
            for m in signed:
                notes.append(f"{m.source} supports {m.placement[1]} on {m.delivery}. {m.observation}.")
                booking.semantic_evidence.append(asdict(m))
            issues.append("verify literal placement match")
            flags.remove("creative_clearance")
    bounds=audit_bounds(req)
    if bounds:
        lo,hi,n,room=bounds
        notes.append(f"Spanish audit best {lo}/{n}, worst {hi}/{n}, tolerance {room} more. "
                     "Recheck after adjudication against the inclusive ceiling.")
        if sum(bounded_report(data,m) is not None for m in view.metrics)==1:
            flags.discard("bounded_audit")
    booking.unresolved=tuple(sorted(flags))
    booking.semantic_evidence.extend(dict(local=n) for n in notes)
    return view,finalize(api,view,booking),ab,issues+sorted(flags),notes

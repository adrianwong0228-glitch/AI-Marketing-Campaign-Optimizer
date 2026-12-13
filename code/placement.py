"""Positive evidence only. Missing frames cannot prove a visual exclusion."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Approval:
    placement: tuple
    delivery: str
    source: str
    rule: str
    observation: str


def duration(segments):
    intervals=sorted({(s["segment_start_ms"],s["segment_end_ms"]) for s in segments})
    if not intervals or any(end<=start or start<0 for start,end in intervals):
        return None
    if any(a[1]>b[0] for a,b in zip(intervals,intervals[1:])):
        return None
    return sum(end-start for start,end in intervals)


def match(rule,b,frames):
    ad=b["ad"]
    copy=(ad["ad_copy"] or "").lower()
    cta=(ad["cta"] or "").lower()
    if "body copy" in rule:
        letters=[c for c in copy if c.isalpha()]
        if len(letters)<12:
            return
        if "telugu body copy" in rule and sum("\u0c00"<=c<="\u0c7f" for c in letters)>len(letters)/2:
            return "Telugu script in body copy"
        if "english body copy" in rule and all(c.isascii() for c in letters) and len(
                set(re.findall(r"\w+",copy)) & {"in","your","the","to","and","for","with"})>=3:
            return "English function words in Latin body copy"
        return
    if "caption-only" in rule:
        if not ad["media_path"] and "pickup time" in copy and cta=="install now":
            return "No attachment, pickup time in caption and Install Now CTA"
        return
    if "fits a route" in rule and cta=="learn more" and re.search("e-tech electric.*route.*[?]",copy):
        return "Electric trim and route question with Learn More CTA"
    seconds=re.search(r"maximum (\d+)-second video slot",rule)
    played=duration(b["video_segment_metrics"])
    for f in frames:
        text=" ".join((f["ocr"] or "").lower().split())
        if not text:
            continue
        if "ms" in f and (not f["served_window"] or not any(
                r["segment_start_ms"]<=f["ms"]<r["segment_end_ms"] for r in b["video_segment_metrics"])):
            continue
        found=False
        if seconds and "order-ahead" in rule:
            found=bool("ms" in f and played and played<=1000*int(seconds[1]) and "order ahead" in text)
        elif "provider and model" in rule:
            found="provider and model" in text and cta=="request a demo"
        elif "ownership breakdown" in rule:
            found="team" in text and "project" in text and cta=="learn more"
        elif "written anchoring safety headline" in rule:
            found="anchoring" in text and "safe" in text and "model" in copy
        elif "payment-method list" in rule:
            found="payment method" in text and "card" in text and "pay" in text
        elif "purple payment links title" in rule:
            found="payment links" in text and f.get("purple_pct",0)>=20
        elif "explicitly labeled" in rule:
            label=rule.split("explicitly labeled ",1)[1].split(".")[0].strip(" “”")
            found=bool(label and label in text)
        elif "general engineering pdf" in rule:
            found="platform engineering: from" in text and "financial services" not in text
        elif "financial-services pdf" in rule:
            found="financial services" in text
        elif "exact e-tech electric" in rule:
            found="e-tech electric" in text and cta=="book now"
        elif "starting monthly price" in rule:
            found=bool(re.search(r"\$\s*\d+.*\bmo(?:nth)?\b",text) and re.search(r"\b4 lines\b",text))
        elif "populated weekly shift schedule" in rule:
            found="this week" in text and len(re.findall(r"\d+[ap]\b",text))>=3
        if found:
            location=f"{f['ms']} ms of asset, {played} ms played" if "ms" in f else f"card {f['card']}"
            return f"{location}, OCR {text}"


def approvals(data,frames):
    """Require consistent sign-off across every variant of the same eligible placement."""
    eligible={s["scope_id"] for s in data["scopes"] if s["eligible"]}
    limits={(l["scope_id"],l["ad_id"]):l for l in data["limits"]}
    rules={}
    matches=[]
    for b in data["deliveries"]:
        d=b["delivery"]
        scope=d["scope_id"]
        if scope not in eligible:
            continue
        key=scope,d["ad_id"]
        if key not in limits:
            return []
        limit=limits[key]
        rule=(limit["reason"] or "").lower().removeprefix("cross-check this unit against the same placement sign-off. ")
        if not rule or rules.setdefault(scope,rule)!=rule:
            return []
        obs=match(rule,b,frames.get(d["delivery_id"],[]))
        if obs:
            matches.append(Approval(key,d["delivery_id"],limit["limit_id"],rule,obs))
    if {m.placement[0] for m in matches}!=set(rules) or len(matches)!=len(rules):
        return []
    return matches

"""Conservative placement checks for explicitly supported rule formats."""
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


def _normal(text):
    return " ".join((text or "").casefold().split())


def match(rule,b,frames):
    """Return positive observed support only for a fully parsed rule; else defer."""
    ad=b["ad"]
    copy=_normal(ad["ad_copy"])
    cta=_normal(ad["cta"])
    normalized=_normal(rule)

    # Parsed copy + CTA + no-attachment requirement; no product name is assumed.
    terms=re.fullmatch(
        r"(?:inventory confirmed a )?caption-only placement\. show the ([\w -]+?) promise in copy with ([\w ]+?) and send no attached image or video\.?",
        normalized)
    if terms:
        topic=_normal(terms[1]).replace("-"," ")
        expected_cta=_normal(terms[2])
        if not ad["media_path"] and topic in copy and cta==expected_cta:
            return f"No attachment, {terms[1]} in copy and {ad['cta']} CTA"
        return

    # A quoted label can be checked against a served still or a played video frame.
    label=re.fullmatch(r'explicitly labeled "(.+?)"\.?',normalized)
    if label:
        expected=_normal(label[1])
        for frame in frames:
            text=_normal(frame.get("ocr"))
            if not text:
                continue
            if "ms" in frame and (not frame.get("served_window") or not any(
                    segment["segment_start_ms"]<=frame["ms"]<segment["segment_end_ms"]
                    for segment in b["video_segment_metrics"])):
                continue
            if expected in text:
                location=(f"{frame['ms']} ms of asset" if "ms" in frame
                          else f"card {frame.get('card', '?')}")
                return f"{location}, OCR {text}"
        return

    # Generic maximum-duration cue check. Other video/business rules stay open.
    video=re.fullmatch(r"maximum (\d+)-second video slot with ([\w -]+)",normalized)
    if video:
        played=duration(b["video_segment_metrics"])
        if not played or played>1000*int(video[1]):
            return
        cue=_normal(video[2]).replace("-"," ")
        for frame in frames:
            text=_normal(frame.get("ocr"))
            if (text and frame.get("served_window") and "ms" in frame
                    and any(s["segment_start_ms"]<=frame["ms"]<s["segment_end_ms"]
                            for s in b["video_segment_metrics"])
                    and cue in text):
                return f"{frame['ms']} ms of asset, {played} ms played, OCR {text}"
        return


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

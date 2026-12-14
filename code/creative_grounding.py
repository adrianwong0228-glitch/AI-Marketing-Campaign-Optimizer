"""Conservative, industry-independent creative hypotheses from observed copy and cues.
No external model, product catalog, case-specific copy, or inferred product facts.
"""
import re

_STOP = set("a an the this that those these of for to from in on at as by is are was were be been and or but with without how what why when which who can could should would will do does did your you our we it its their they them not only one more new test ad creative video opening frame cue show use move earlier first propose compare".split())


def words(text):
    return re.findall(r"[^\W_]+", (text or "").casefold(), re.UNICODE)


def meaningful(text):
    return {w for w in words(text) if len(w)>2 and w not in _STOP}


def contains_phrase(text, phrase):
    a,b=words(text),words(phrase)
    return bool(b) and any(a[i:i+len(b)]==b for i in range(len(a)-len(b)+1))


def cue_match(text, question, ad):
    """Only a named cue or observed CTA may justify relocating a sampled shot."""
    if not text or not meaningful(text):
        return False
    quoted=re.findall(r'[“"‘\']([^”"’\']+)[”"’\']',question)
    if any(meaningful(cue) and contains_phrase(text,cue) for cue in quoted):
        return True
    if len(meaningful(text)&meaningful(question))>=2:
        return True
    cta=(ad.get("cta") or "").strip()
    return bool(len(meaningful(cta))>=2 and contains_phrase(text,cta))


def first_line(ad):
    return next((line.strip() for line in (ad.get("ad_copy") or "").splitlines() if line.strip()),"")


def brief_focus(brief, question, ad, event):
    """Select an exact relevant brief excerpt; do not interpret it as approval."""
    focus=meaningful(question)|meaningful(event.replace("_"," "))|meaningful(first_line(ad))|meaningful(ad.get("cta"))
    lines=[line.strip() for line in (brief or "").splitlines() if 8<=len(line.strip())<=240]
    ranked=[(len(meaningful(line)&focus),-i,line) for i,line in enumerate(lines)]
    score,_,line=max(ranked,default=(0,0,""))
    return line if score>=2 else ""


def grounded_edit(question, ad, event, brief=""):
    """Propose one change to actual client material; never claim an unobserved fact.

    Return element, edit, source excerpt, extra controls. The caller retains
    semantic review and launch guards. The brief is not treated as ad copy.
    """
    q=question.casefold()
    lead=first_line(ad)
    cta=(ad.get("cta") or "").strip()
    anchor=lead[:160] or cta[:160]
    if re.search(r"\b(?:crop|framing|composition)\b",q):
        return ("framing","Test one alternative crop of the existing asset only after inspecting it; preserve the subject, required labels and all copy. Do not invent a visual.",anchor,["asset","caption","duration"])
    if re.search(r"\b(?:overlay|caption|cue)\b",q) and re.search(r"\b(?:earlier|timing|first|opening)\b",q):
        return ("cue timing","After verifying the requested cue in the existing asset, test moving only that cue earlier without changing its wording or duration.",anchor,["asset","caption wording","duration"])
    if lead:
        edit=f"Test rewriting only the existing opening line {lead[:160]!r} to make the qualifying action ({event.replace('_',' ')}) clearer."
        if cta and len(cta)<=80:
            if not contains_phrase(lead,cta):
                edit+=f" Candidate lead: {cta!r} followed by the unchanged original opening line."
            else:
                edit+=" Test moving the existing action phrase to the front of the lead only if its qualifiers can remain intact."
            edit+=f" Keep the existing CTA button {cta!r}."
        edit+=" Preserve all offer terms and eligibility; validate the revised wording against the client brief before launch."
    elif cta:
        edit=f"Test an opening line using the existing CTA wording {cta[:80]!r}, subject to client approval; do not add product or offer claims."
    else:
        edit="Obtain the client's current creative and approved action wording before drafting a single-variable opening-line test. Do not launch an unsupported variant."
    focus=brief_focus(brief,question,ad,event)
    if focus:
        edit+=f" Relevant brief excerpt to check: {focus!r}."
    return "lead sentence",edit,anchor,["destination","remaining copy","language"]


def still_brief(ad,event,peer_quote,brief=""):
    """A production brief grounded in the client's own copy, not a peer's product."""
    lead=first_line(ad)
    cta=(ad.get("cta") or "").strip()
    if not lead and not cta:
        return "Obtain the client's approved product image, headline and CTA before producing a still image; no unsupported product claims."
    text="Create a still image using the client's verified current product or service imagery; retain the existing offer and eligibility."
    if lead:
        text+=f" Headline source: {lead[:160]!r}."
    if cta:
        text+=f" CTA: {cta[:80]!r}."
    if "?" in peer_quote:
        text+=" Test a question-led headline using only the client's own verified benefit."
    else:
        text+=" Test a single benefit-led headline while preserving the original CTA."
    focus=brief_focus(brief,"",ad,event)
    if focus:
        text+=f" Relevant brief excerpt to check: {focus!r}."
    return text+f" Target the qualifying action ({event.replace('_',' ')}); confirm all final imagery and wording against the brief before launch."

"""Compile explicitly non-proratable two-market menus into legal portfolios."""
import re
from dataclasses import dataclass,asdict
from fractions import Fraction
from optimization import Problem,Option,cents


@dataclass(frozen=True)
class Leg:
    key: tuple
    price: int
    outcomes: int
    installs: int
    losses: int


def menu(data):
    req=data["request"]
    text=req.question.lower()
    if "fixed booking options" not in text:
        return None
    if not all(s in text for s in ("cannot be prorated","overlaps both standalone","combined projected","at most once")):
        raise ValueError("unresolved package terms")
    scopes={s["region"].lower():s["scope_id"] for s in data["scopes"] if s["eligible"]}
    singles=re.findall(r"spend \$(\d+) on (ad_\d+) in ([\w -]+?) for (\d+) qualifying orders from (\d+) installs with (\d+) expected uninstalls?",text)
    bundle=re.findall(r"\$(\d+) on ([\w -]+?) (ad_\d+) for (\d+)",text)
    losses=re.findall(r"(\d+)(?: uninstalls?)? from (\d+) ([\w -]+?) installs",text)
    local=re.search(r"(\d+(?:\.\d+)?)% uninstall cap in every funded market",text)
    combined=re.search(r"apply the (\d+(?:\.\d+)?)% secondary limit",text)
    if (len(singles)!=2 or len(bundle)!=2 or len(losses)!=2 or not combined
            or req.secondary_limit_pct!=Fraction(combined[1]) or req.secondary_operator!="<="
            or req.objective!="max_confirmed_outcomes" or ("every funded market" in text and not local)):
        raise ValueError("incomplete projected booking terms")
    first=tuple(Leg((scopes[region],ad),cents(price),int(n),int(base),int(bad))
                for price,ad,region,n,base,bad in singles)
    rates={region:(int(base),int(bad)) for bad,base,region in losses}
    second=tuple(Leg((scopes[region],ad),cents(price),int(n),*rates[region])
                 for price,region,ad,n in bundle)
    if (len({l.key[0] for l in first})!=2 or {l.key for l in first}!={l.key for l in second}
            or any(l.installs<=0 or l.losses>l.installs or min(l.outcomes,l.price)<=0 for l in first+second)):
        raise ValueError("inconsistent booking terms")
    return [(first[0],),(first[1],),first,second],Fraction(local[1]) if local else None


def feasible(data,legs,local):
    req=data["request"]
    scopes={s["scope_id"]:s["max_spend_usd"] for s in data["scopes"] if s["eligible"]}
    caps={(l["scope_id"],l["ad_id"]):l for l in data["limits"]}
    if sum(l.price for l in legs)>cents(req.budget_usd):
        return False
    for l in legs:
        cap=caps.get(l.key,{})
        if l.key[0] not in scopes or not any((b["delivery"]["scope_id"],b["ad"]["ad_id"])==l.key for b in data["deliveries"]):
            return False
        if any(v is not None and l.price>cents(v) for v in (scopes[l.key[0]],cap.get("max_spend_usd"))):
            return False
        if cap.get("remaining_capacity") is not None and l.outcomes>cap["remaining_capacity"]:
            return False
        if local is not None and 100*l.losses>local*l.installs:
            return False
    return 100*sum(l.losses for l in legs)<=req.secondary_limit_pct*sum(l.installs for l in legs)


def compile_menu(data,booking):
    choices,local=menu(data)
    req=data["request"]
    allowed=[legs for legs in choices if feasible(data,legs,local)]
    chosen=max(allowed,key=lambda legs:(sum(l.outcomes for l in legs),-sum(l.price for l in legs)),default=())
    options=tuple(Option(l.key,l.price,Fraction(l.outcomes,l.price),l.price,sources=(req.case_id,l.key[0])) for l in chosen)
    booking.problem=Problem(cents(req.budget_usd),options,(),req.objective)
    booking.semantic_evidence.append(dict(menu=[[asdict(l) for l in legs] for legs in choices],local_limit=local))
    lines=[f"{l.key[1]} in {l.key[0]} at USD {l.price/100:g} projects {l.outcomes} orders and {l.losses}/{l.installs} uninstalls" for l in chosen]
    if chosen:
        lines.append(f"Combined forecast {sum(l.outcomes for l in chosen)} orders, {sum(l.losses for l in chosen)}/{sum(l.installs for l in chosen)} uninstalls against {req.secondary_limit_pct}%")
    if local is not None:
        lines.append(f"Each funded market must also meet {local}%")
    return ". ".join(lines)+". Fixed options cannot be prorated or combined with the overlapping bundle."


def verify_menu(data,amounts):
    choices,local=menu(data)
    req=data["request"]
    # Recompute the optimum directly in dollars without using the compiled solver problem.
    valid=[]
    for legs in choices:
        if sum(l.price for l in legs)>req.budget_usd*100:
            continue
        if any(local is not None and Fraction(100*l.losses,l.installs)>local for l in legs):
            continue
        if Fraction(100*sum(l.losses for l in legs),sum(l.installs for l in legs))>req.secondary_limit_pct:
            continue
        if any(l.key[0]==s["scope_id"] and (not s["eligible"] or
               (s["max_spend_usd"] is not None and l.price>cents(s["max_spend_usd"])))
               for s in data["scopes"] for l in legs):
            continue
        if any(l.key==(c["scope_id"],c["ad_id"]) and
               ((c["max_spend_usd"] is not None and l.price>cents(c["max_spend_usd"])) or
                (c["remaining_capacity"] is not None and l.outcomes>c["remaining_capacity"]))
               for c in data["limits"] for l in legs):
            continue
        valid.append((sum(l.outcomes for l in legs),{l.key:l.price for l in legs}))
    best=max((v for v,_ in valid),default=0)
    if not any(v==best and purchase==amounts for v,purchase in valid+[(0,{})]):
        raise ValueError("invalid fixed portfolio")

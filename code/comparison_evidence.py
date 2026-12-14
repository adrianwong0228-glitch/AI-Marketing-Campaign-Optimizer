"""Source-bound A/B diagnostics: report observed contrasts, never infer visual causality.

The optimizer remains responsible for allocation. This module checks the assignment
record, actual delivery context, and settled outcome/quality counts. A missing
or ambiguous assignment stays unresolved; randomization alone does not establish
that a specific creative element was isolated.
"""
from collections import defaultdict
from fractions import Fraction
from difflib import SequenceMatcher
import re

DIMENSIONS = ("country", "region", "audience", "platform", "channel", "device", "os", "language", "age_band")
# These are general evidence conditions, not case IDs or predicted labels.
CONFLICT = re.compile(
    r"\b(?:not|never)\s+(?:randomi[sz]\w*|disjoint|deduplicated|mutually exclusive)\b"
    r"|\b(?:non[- ]random\w*|overlapping subjects|repeat shoppers|repeat subjects|repeated subjects|"
    r"cross[- ]arm overlap|contaminated|contamination|audience expansion|incompatible (?:tracking )?keys|"
    r"no cross[- ]list|no (?:cross[- ]arm )?(?:deduplication|assignment) sign[- ]off|"
    r"still open|not yet verified|not signed off|unspecified assignment)\b", re.I)
DISJOINT = re.compile(r"\b(?:disjoint subjects|roster passed deduplication|mutually exclusive arms|"
                      r"one eligible assignment per subject|distinct eligible keys across the entire experiment)\b", re.I)
RANDOM = re.compile(r"\b(?:at random|randomi[sz](?:ed|ation)|random assignment)\b", re.I)


def pooling_supported(records):
    """Require explicit cohort-level independence on every constituent record."""
    notes = [str(r.get("assignment_method") or "") for r in records]
    return bool(notes) and all(DISJOINT.search(note) and not CONFLICT.search(note) for note in notes)


def source_groups(x):
    metrics = {m.delivery_id: m for m in x.metrics}
    groups = defaultdict(lambda: defaultdict(list))
    for bundle in x.evidence["deliveries"]:
        did = bundle["delivery"]["delivery_id"]
        for assignment in bundle["ab_tests"]:
            if assignment.get("delivery_id") != did or did not in metrics:
                raise ValueError("comparison assignment attribution")
            groups[assignment["comparison_id"]][assignment["arm_id"]].append((assignment, bundle, metrics[did]))
    return groups


def observed_context(x, arms):
    scopes = {s["scope_id"]: s for s in x.evidence["scopes"]}
    def signature(records, field):
        values = []
        for _, b, m in records:
            d, ad = b["delivery"], b["ad"]
            if field in DIMENSIONS:
                value = scopes.get(d["scope_id"], {}).get(field)
            elif field == "delivery_date":
                value = d.get(field)
            elif field == "measurement_window":
                value = (m.secondary_report.row or {}).get("window_days")
            elif field == "served_video_window":
                value = tuple(sorted({(r["segment_start_ms"], r["segment_end_ms"])
                                      for r in b.get("video_segment_metrics", [])}))
            else:
                value = ad.get(field)
            values.append(value)
        return set(map(str, values))
    a, b = list(arms.values())
    scope_diffs = [f for f in (*DIMENSIONS, "delivery_date", "measurement_window")
                   if signature(a, f) != signature(b, f)]
    creative_diffs = [f for f in ("ad_copy", "cta", "media_path", "served_video_window")
                      if signature(a, f) != signature(b, f)]
    return scope_diffs, creative_diffs


def assignment_assessment(arms):
    if len(arms) != 2:
        return "unverified"
    records = [r for arm in arms.values() for r, _, _ in arm]
    ids = [r["delivery_id"] for r in records]
    if len(ids) != len(set(ids)):
        return "unverified"
    notes = [str(r.get("assignment_method") or "") for r in records]
    if any(CONFLICT.search(note) for note in notes):
        return "confounded or unsettled"
    if any(len(arm) > 1 and not pooling_supported([r for r, _, _ in arm]) for arm in arms.values()):
        return "unverified"
    if all(RANDOM.search(note) or DISJOINT.search(note) for note in notes):
        return "documented assignment"
    return "unverified"


def _totals(req, records):
    """Compute arm totals only for settled single or explicitly disjoint cohorts."""
    ms = [m for _, _, m in records]
    if len(ms) > 1 and (not pooling_supported([r for r, _, _ in records]) or
                         len({(m.ad_id, m.scope_id) for m in ms}) != 1):
        return None
    if len({m.delivery_id for m in ms}) != len(ms) or any(
            m.outcome_report.status != "confirmed" or m.secondary_report.status != "confirmed"
            or m.outcomes is None or m.spend <= 0 or m.reservation_only for m in ms):
        return None
    quality = [m.secondary_report.row for m in ms]
    if len({r.get("window_days") for r in quality}) != 1 or any(
            r.get("numerator") is None or not r.get("denominator") for r in quality):
        return None
    spend, outcomes = sum(m.spend for m in ms), sum(m.outcomes for m in ms)
    numerator, denominator = sum(r["numerator"] for r in quality), sum(r["denominator"] for r in quality)
    primary = (spend / outcomes if outcomes else None) if req.objective == "cost_per_outcome" else (
        sum(m.primary for m in ms) if all(m.primary is not None for m in ms) else None)
    secondary = Fraction(100 * numerator, denominator)
    compliant = secondary <= req.secondary_limit_pct if req.secondary_operator == "<=" else secondary >= req.secondary_limit_pct
    return spend, outcomes, primary, numerator, denominator, secondary, compliant


def _fmt(value):
    return "undefined" if value is None else f"{float(value):.8g}"


def _arm_line(req, arm, totals):
    if totals is None:
        return f"Arm check {arm}: no verified aggregate; use individual delivery observations only."
    spend, outcomes, primary, n, d, secondary, ok = totals
    return (f"Arm check {arm}: spend USD {_fmt(spend)}, {req.success_event} {outcomes}, "
            f"{req.objective} {_fmt(primary)}, outcomes/USD {_fmt(Fraction(outcomes)/spend)}, "
            f"{req.secondary_metric} {n}/{d} = {_fmt(secondary)}%, {'passes' if ok else 'fails'}.")


def _catalog_lines(arms, frames):
    """Quote observable catalog and sampled-frame details, without inferring visual semantics."""
    lines = []
    unique_copy = []
    for arm, records in arms.items():
        copies = list(dict.fromkeys((b["ad"].get("ad_copy") or "") for _, b, _ in records))
        unique_copy.append(copies)
        ctas = list(dict.fromkeys(str(b["ad"].get("cta") or "(none)") for _, b, _ in records))
        lines.append(f"Catalog {arm} CTA: " + " / ".join(ctas) + ".")
        seen = set()
        for _, b, m in records:
            segments = sorted({(r["segment_start_ms"], r["segment_end_ms"])
                               for r in b.get("video_segment_metrics", [])})
            if segments:
                lines.append(f"Recorded playback {m.delivery_id}: " + ", ".join(
                    f"{a}-{z} ms" for a, z in segments) + " in original asset coordinates.")
            for f in (frames or {}).get(m.delivery_id, []):
                quote = " ".join((f.get("ocr") or "").split())[:160]
                if not quote or quote in seen or len(seen) >= 2:
                    continue
                if "ms" in f:
                    if not f.get("served_window") or not any(a <= f["ms"] < z for a, z in segments):
                        continue
                    location = f"{f['ms']} ms of original asset"
                else:
                    location = f"card {f.get('card', 1)}"
                lines.append(f"Sampled text {m.ad_id}/{m.delivery_id}, {location}: {quote!r}.")
                seen.add(quote)
    if len(unique_copy) == 2 and all(len(copies) == 1 for copies in unique_copy):
        a, b = [v[0] for v in unique_copy]
        if a != b:
            # Exact substrings rather than an invented account of the creative change.
            differences = [(a[i:j], b[k:l]) for tag, i, j, k, l in
                           SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if tag != "equal"]
            if differences:
                old = " | ".join(v[0] for v in differences if v[0])[:180]
                new = " | ".join(v[1] for v in differences if v[1])[:180]
                lines.append(f"Catalog copy changed from {old!r} to {new!r} (changed text excerpts).")
    return lines


def _allocation_line(arms, amounts):
    keys = sorted({(m.scope_id, m.ad_id) for records in arms.values() for _, _, m in records})
    return "Current rollout among these observed placements: " + "; ".join(
        f"{ad}/{scope} USD {amounts.get((scope, ad), 0)/100:g}" for scope, ad in keys) + "."


def enrich_comparisons(x, comparisons, amounts, frames=None):
    """Add explicit metric movement, actual creative differences and rollout impact."""
    req = x.evidence["request"]
    groups = source_groups(x)
    for row in comparisons:
        if row["status"] != "analyzed" or row["comparison_id"] not in groups:
            continue
        arms = groups[row["comparison_id"]]
        if len(arms) != 2:
            continue
        # Keep the original observed findings; add a source-derived audit section.
        scope_diffs, creative_diffs = observed_context(x, arms)
        status = assignment_assessment(arms)
        lines = [f"Assignment assessment: {status}.",
                 "Observed delivery differences: " + (", ".join(scope_diffs) or "none among recorded dimensions") + ".",
                 "Observed creative differences: " + (", ".join(creative_diffs) or "none in catalog or recorded playback bounds") + "."]
        delivery_ids = [r["delivery_id"] for records in arms.values() for r, _, _ in records]
        distinct = len(delivery_ids) == len(set(delivery_ids))
        totals = {arm: _totals(req, records) if distinct else None for arm, records in arms.items()}
        lines.extend(_catalog_lines(arms, frames))
        lines.extend(_arm_line(req, arm, value) for arm, value in totals.items())
        (left, a), (right, b) = totals.items()
        if a is not None and b is not None:
            if a[2] is not None and b[2] is not None:
                delta = b[2] - a[2]
                lines.append(f"{right} minus {left}: {req.objective} {_fmt(delta)}; "
                             f"{req.secondary_metric} {_fmt(b[5]-a[5])} percentage points.")
            else:
                lines.append(f"{right} minus {left}: primary metric undefined for at least one arm; "
                             f"{req.secondary_metric} {_fmt(b[5]-a[5])} percentage points.")
            if a[0] != b[0]:
                lines.append("Spend differs; raw outcome counts alone do not measure efficiency.")
        else:
            lines.append("Do not rank an unsettled or unverified aggregate as a measured result.")
        if status != "documented assignment" or scope_diffs or len(creative_diffs) != 1:
            lines.append("Descriptive contrast only; the recorded evidence does not isolate a single creative cause.")
        else:
            lines.append("Assignment and recorded dimensions support comparison of the delivered treatments. "
                         "Verify actual creative detail and unrecorded controls before attributing lift to one element.")
        lines.append(_allocation_line(arms, amounts))
        lines.append("Rollout also depends on current eligibility, protected metric and spending limits, not the experimental label alone.")
        row["finding"] += " " + " ".join(lines)
    return comparisons


def verify_comparison_details(x, comparison, amounts, frames=None):
    """Check actual report identities, arms, counts, metric movement and allocation.

    This is not a vision model or a causal-effect estimator. Numeric checks use
    independently verified delivery metrics and sum the raw numerator/denominator
    counts instead of trusting the generated prose. Only documented assignment
    with settled, distinct evidence can satisfy the assignment-review obligation.
    """
    req = x.evidence["request"]
    arms = source_groups(x).get(comparison["comparison_id"], {})
    if len(arms) != 2 or set(comparison["arms"]) != set(arms):
        raise ValueError("comparison arm mismatch")
    assignments = [r for arm in arms.values() for r, _, _ in arm]
    expected_varied = {r["changed_element"] for r in assignments if r.get("changed_element")}
    expected_fixed = {r["held_fixed"] for r in assignments if r.get("held_fixed")}
    if set(comparison["varied"]) != expected_varied or set(comparison["held_fixed"]) != expected_fixed:
        raise ValueError("comparison controls mismatch")
    text = comparison["finding"]
    status = assignment_assessment(arms)
    scope_diffs, creative_diffs = observed_context(x, arms)
    for anchor in (f"Assignment assessment: {status}.",
                   "Observed delivery differences: " + (", ".join(scope_diffs) or "none among recorded dimensions") + ".",
                   "Observed creative differences: " + (", ".join(creative_diffs) or "none in catalog or recorded playback bounds") + ".",
                   _allocation_line(arms, amounts)):
        if anchor not in text:
            raise ValueError("comparison evidence mismatch")
    for anchor in _catalog_lines(arms, frames):
        if anchor not in text:
            raise ValueError("comparison creative evidence mismatch")
    ids = [r["delivery_id"] for r in assignments]
    distinct = len(ids) == len(set(ids))
    settled = True
    values = {}
    for arm, records in arms.items():
        ms = [m for _, _, m in records]
        if not all(m.delivery_id in text for m in ms):
            raise ValueError("incomplete assignment evidence")
        if not distinct or _totals(req, records) is None:
            settled = False
            if f"Arm check {arm}: no verified aggregate;" not in text:
                raise ValueError("unsupported comparison aggregate")
            continue
        # Reconstruct quantities from historical metric records, not output fields.
        spend = sum(Fraction(m.spend) for m in ms)
        count = sum(m.outcomes for m in ms)
        n = sum(m.secondary_report.row["numerator"] for m in ms)
        d = sum(m.secondary_report.row["denominator"] for m in ms)
        rate = Fraction(n * 100, d)
        primary = ((spend / count if count else None) if req.objective == "cost_per_outcome" else
                   (sum(m.primary for m in ms) if all(m.primary is not None for m in ms) else None))
        ok = (n * 100 <= req.secondary_limit_pct * d if req.secondary_operator == "<=" else
              n * 100 >= req.secondary_limit_pct * d)
        expected = (f"Arm check {arm}: spend USD {_fmt(spend)}, {req.success_event} {count}, "
                    f"{req.objective} {_fmt(primary)}, outcomes/USD {_fmt(Fraction(count)/spend)}, "
                    f"{req.secondary_metric} {n}/{d} = {_fmt(rate)}%, {'passes' if ok else 'fails'}.")
        if expected not in text or text.count(f"Arm check {arm}:") != 1:
            raise ValueError("comparison numeric mismatch")
        values[arm] = primary, rate
    if len(values) == 2:
        (left, (p1, s1)), (right, (p2, s2)) = values.items()
        primary_text = (f"{req.objective} {_fmt(p2-p1)};" if p1 is not None and p2 is not None else
                        "primary metric undefined for at least one arm;")
        expected = f"{right} minus {left}: {primary_text} {req.secondary_metric} {_fmt(s2-s1)} percentage points."
        if expected not in text:
            raise ValueError("comparison movement mismatch")
    # Context differences can be an intentional treatment but require semantic review.
    return (settled and status == "documented assignment" and not scope_diffs
            and bool(expected_varied and expected_fixed))

"""Entirely synthetic, two-case integration demo. Contains no competition rows."""
import argparse
import io
import json
import tempfile
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

from api import Analysis, Trace
from archive import Request
from metrics import calculate
from pilot import diagram
from semantic import Session, build, optimize_batch, packet, prepare


def fixture(key, policy, copy, media=""):
    req = Request(key, "demo", policy, date(2026, 1, 2), date(2026, 1, 3), Fraction(50),
                  "cost_per_outcome", "signup", None, None, "loss", "<=", Fraction(10))
    delivery = dict(delivery_id=key+"-event", scope_id="market", ad_id=key+"-ad",
                    delivery_date="2026-01-01", spend_usd=40)
    ad = dict(ad_id=delivery["ad_id"], ad_source="campaign", campaign_id=req.campaign_id,
              ad_copy=copy, cta="", media_path=media)
    row = dict(delivery_id=delivery["delivery_id"], reported_on="2026-01-02", settles_on=None)
    bundle = dict(delivery=delivery, ad=ad, ab_tests=[],
                  outcome_reports=[dict(row, report_id=key+"-out", event="signup", stage="outcome", count=8)],
                  secondary_reports=[dict(row, report_id=key+"-rate", metric="loss", numerator=1,
                                          denominator=20, window_days=1)])
    scope = dict(scope_id="market", case_id=key, eligible=1, max_spend_usd=40)
    evidence = dict(request=req, scopes=[scope], deliveries=[bundle], peers=[], limits=[], limit_history=[])
    return Analysis(evidence, [calculate(req, bundle)])


def demo(live=False):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "media").mkdir()
        (root / "media" / "panel.png").write_bytes(diagram())
        jobs = {
            "visual": fixture("visual", "Placement approval requires one blue disk on the left and "
                              "a pair of orange disks on the right. Maximum spend is $17.",
                              "See the pattern", "media/panel.png"),
            "copy": fixture("copy", "Placement approval requires a no-obligation invitation. "
                            "Exclude any offer that requires a purchase before joining.",
                            "Your membership starts with your first paid order.")}
        stream = io.StringIO()
        api = SimpleNamespace(archive=SimpleNamespace(root=root), trace=Trace(stream, "synthetic-v3"),
                              analyze=jobs.__getitem__)
        cues = [c for a in jobs.values() for c in prepare(a, build(a), root)]
        session = Session(approved_digest=packet(cues)[2] if live else "", trace=api.trace)
        bookings = optimize_batch(api, list(jobs), session)
        amounts = [sum(b.plan.amounts.values()) if b.plan else None for b in bookings]
        return dict(spend_cents=amounts, verified=amounts == [1700, 0], stop=session.stopped,
                    usage=session.journal, events=len(stream.getvalue().splitlines()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    print(json.dumps(demo(parser.parse_args().live), indent=2))

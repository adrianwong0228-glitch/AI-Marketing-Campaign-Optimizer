"""Read-only archive. Index the small input tables once, preserving row provenance."""
import csv
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Literal

DATA = Path(__file__).resolve().parents[1] / "dataset"


@dataclass(frozen=True)
class Request:
    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date
    budget_usd: Fraction
    objective: Literal["cost_per_outcome", "net_value", "max_confirmed_outcomes"]
    success_event: str
    outcome_value_usd: Fraction | None
    incentive_cost_usd: Fraction | None
    secondary_metric: str
    secondary_operator: Literal["<=", ">="]
    secondary_limit_pct: Fraction

    @classmethod
    def parse(cls, row):
        fields = dict(row)
        for key in ("as_of", "decision_deadline"):
            fields[key] = date.fromisoformat(row[key])
        for key in ("budget_usd", "outcome_value_usd", "incentive_cost_usd", "secondary_limit_pct"):
            fields[key] = Fraction(row[key]) if row[key] else None
        req = cls(**fields)
        if (not req.case_id or not req.campaign_id or not req.success_event or not req.secondary_metric
                or req.objective not in ("cost_per_outcome", "net_value", "max_confirmed_outcomes")
                or req.secondary_operator not in ("<=", ">=")
                or req.budget_usd is None or req.budget_usd < 0
                or req.secondary_limit_pct is None or not 0 <= req.secondary_limit_pct <= 100):
            raise ValueError(f"Invalid request fields for {req.case_id}")
        return req


TABLES = {
    "ads": "ad_id", "case_scopes": "case_id", "delivery_report": "scope_id",
    "ad_limits": "scope_id", "outcome_reports": "delivery_id",
    "secondary_reports": "delivery_id", "ab_tests": "delivery_id",
    "video_segment_metrics": "delivery_id",
}


def connect(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=ON")
    db.row_factory = sqlite3.Row
    return db


def visible(rows, cutoff, field="reported_on"):
    return [dict(row) for row in rows if date.fromisoformat(row[field]) <= cutoff]


def current_limits(rows, cutoff):
    """Resolve one current version per placement. Preserve earlier terms in history."""
    versions = defaultdict(list)
    for row in visible(rows, cutoff):
        if date.fromisoformat(row["effective_on"]) > cutoff:
            continue
        key = row["scope_id"], row["ad_id"]
        versions[key].append(row)
    active = []
    for key, group in versions.items():
        def version(row):
            return row["effective_on"], row["reported_on"]
        newest = max(map(version, group))
        current = [row for row in group if version(row) == newest]
        if len(current) != 1:
            raise ValueError(f"Conflicting limit versions for {key}")
        active.append(current[0])
    return active


class Archive:
    def __init__(self, root=DATA, *, sample=False):
        self.root = Path(root)
        self.requests = {}
        filename = "sample_marketing_requests.csv" if sample else "marketing_requests.csv"
        with (self.root / filename).open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                req = Request.parse(row)
                if req.case_id in self.requests:
                    raise ValueError("Duplicate request")
                self.requests[req.case_id] = req
        self.briefs = {}
        for path in (self.root / "campaign_briefs").glob("*.md"):
            text = path.read_text(encoding="utf-8-sig")
            campaign = re.search(r"Campaign ID.*?(campaign_\d+)", text)[1]
            if campaign in self.briefs:
                raise ValueError("Duplicate campaign brief")
            self.briefs[campaign] = text
        self._tables = {}
        for table, key in TABLES.items():
            index = defaultdict(list)
            with closing(connect(self.root / (table + ".sqlite"))) as db:
                for row in db.execute(f'SELECT * FROM "{table}"'):
                    index[row[key]].append(dict(row))
            self._tables[table] = dict(index)
        self._by_delivery = {row["delivery_id"]: row for group in
                             self._tables["delivery_report"].values() for row in group}
        if len(self._by_delivery) != sum(map(len, self._tables["delivery_report"].values())):
            raise ValueError("Duplicate delivery ID")
        self._peer_scopes = {s["scope_id"]: s for s in self._rows("case_scopes", None)}

    def _rows(self, table, key):
        return self._tables[table].get(key, ())

    def brief(self, campaign_id):
        return self.briefs[campaign_id]

    def _bundle(self, req, delivery):
        ad, = self._rows("ads", delivery["ad_id"])
        if ad["campaign_id"] != req.campaign_id:
            raise ValueError("Cross-campaign attribution")
        result = {"delivery": dict(delivery), "ad": dict(ad)}
        for table in ("outcome_reports", "secondary_reports", "ab_tests", "video_segment_metrics"):
            result[table] = visible(self._rows(table, delivery["delivery_id"]), req.as_of)
        return result

    def peer(self, case_id, delivery_id):
        """Only unassigned peer scopes for this campaign. Never a rollout candidate."""
        req = self.requests[case_id]
        row = self._by_delivery[delivery_id]
        scopes = self._peer_scopes
        ad, = self._rows("ads", row["ad_id"])
        if (row["scope_id"] not in scopes or ad["ad_source"] != "peer"
                or ad["campaign_id"] != req.campaign_id
                or date.fromisoformat(row["delivery_date"]) > req.as_of):
            raise ValueError("Reference outside permitted peer history")
        return dict(self._bundle(req, row), scope=dict(scopes[row["scope_id"]]))

    def peer_history(self, case_id, brand):
        """Named creative references may have several historical flights."""
        req = self.requests[case_id]
        for scope in self._rows("case_scopes", None):
            rows = self._rows("delivery_report", scope["scope_id"])
            for row in visible(rows, req.as_of, "delivery_date"):
                ad, = self._rows("ads", row["ad_id"])
                if (ad["campaign_id"] == req.campaign_id and ad["ad_source"] == "peer"
                        and ad["brand"].casefold() == brand.casefold()):
                    yield self.peer(case_id, row["delivery_id"])

    def retrieve(self, case_id):
        req = self.requests[case_id]
        scopes = [dict(s) for s in self._rows("case_scopes", case_id)]
        deliveries, history = [], []
        for scope in scopes:
            key = scope["scope_id"]
            history.extend(visible(self._rows("ad_limits", key), req.as_of))
            for row in visible(self._rows("delivery_report", key), req.as_of, "delivery_date"):
                bundle = self._bundle(req, row)
                if bundle["ad"]["ad_source"] != "campaign":
                    raise ValueError("Peer in client scope")
                deliveries.append(bundle)
        local = {b["delivery"]["delivery_id"] for b in deliveries}
        refs = set(re.findall(r"\bdelivery_\d+\b", req.question))
        peers = [self.peer(case_id, ref) for ref in sorted(refs - local)]
        if not peers and ("peer" in req.question.lower() or "worth borrowing" in req.question.lower()):
            brands = {ad["brand"] for group in self._tables["ads"].values() for ad in group
                      if ad["ad_source"] == "peer" and ad["campaign_id"] == req.campaign_id}
            for brand in sorted(brands):
                if brand.casefold() in req.question.casefold():
                    peers.extend(self.peer_history(case_id, brand))
        return dict(request=req, brief=self.brief(req.campaign_id), scopes=scopes,
                    deliveries=deliveries, peers=peers, limit_history=history,
                    limits=current_limits(history, req.as_of))

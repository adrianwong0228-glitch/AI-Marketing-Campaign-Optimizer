"""Local evidence API. No prediction, model, network or submission side effects."""
import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from fractions import Fraction
from typing import TextIO

from archive import Archive
from metrics import Result, calculate


def _encode(item):
    if isinstance(item, Fraction):
        return str(item)
    if isinstance(item, date):
        return item.isoformat()
    raise TypeError(type(item).__name__)


class Trace:
    """One append-only JSONL stream per run, owned by the caller."""
    def __init__(self, stream: TextIO, run_id: str):
        self.stream, self.run_id = stream, run_id

    def record(self, case_id, step, **payload):
        event = dict(timestamp=datetime.now(timezone.utc).isoformat(), run_id=self.run_id,
                     case_id=case_id, step=step, data=payload)
        self.stream.write(json.dumps(event, default=_encode, ensure_ascii=False,
                                     allow_nan=False, separators=(",", ":")) + "\n")
        self.stream.flush()


@dataclass
class Analysis:
    evidence: dict
    metrics: list[Result]


class EvidenceAPI:
    def __init__(self, archive: Archive, trace: Trace | None = None):
        self.archive, self.trace = archive, trace

    def analyze(self, case_id: str) -> Analysis:
        data = self.archive.retrieve(case_id)
        if self.trace:
            self.trace.record(case_id, "retrieve", request=asdict(data["request"]),
                              scopes=[s["scope_id"] for s in data["scopes"]],
                              limits=[l["limit_id"] for l in data["limits"]],
                              published_limits=[l["limit_id"] for l in data["limit_history"]],
                              deliveries=[self._ids(b) for b in data["deliveries"]],
                              peers=[self._ids(b) for b in data["peers"]])
        metrics = []
        for bundle in data["deliveries"]:
            result = calculate(data["request"], bundle, data["limits"])
            metrics.append(result)
            if self.trace:
                self.trace.record(case_id, "resolve_and_measure", **asdict(result))
        return Analysis(data, metrics)

    @staticmethod
    def _ids(bundle):
        return dict(delivery=bundle["delivery"]["delivery_id"], ad=bundle["ad"]["ad_id"],
                    reports=[r["report_id"] for table in ("outcome_reports", "secondary_reports")
                             for r in bundle[table]],
                    segments=[r["segment_report_id"] for r in bundle["video_segment_metrics"]],
                    comparisons=[(r["comparison_id"], r["arm_id"]) for r in bundle["ab_tests"]])

    def coverage(self):
        counts = Counter()
        for key in self.archive.requests:
            analysis = self.analyze(key)
            data = analysis.evidence
            if not (data["brief"] and data["scopes"] and analysis.metrics):
                raise ValueError(f"Incomplete retrieval for {key}")
            counts["requests"] += 1
            for name in ("scopes", "deliveries", "limits", "peers"):
                counts[name] += len(data[name])
            for result in analysis.metrics:
                counts["outcome_" + result.outcome_report.status] += 1
                counts["secondary_" + result.secondary_report.status] += 1
        return dict(counts)

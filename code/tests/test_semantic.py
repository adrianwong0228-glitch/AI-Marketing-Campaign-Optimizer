"""Synthetic and sample-only tests. Never connect to an AI provider."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from api import Trace
from api import Archive, EvidenceAPI
from semantic import Session, build, optimize_batch, packet, prepare, validate
from semantic_demo import fixture


class SemanticTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.analysis = fixture("demo", "Placement approval requires a free invitation. Maximum $12.",
                                "Join free")
        self.stream = io.StringIO()
        self.api = SimpleNamespace(archive=SimpleNamespace(root=self.root),
                                   analyze=lambda k: self.analysis, trace=Trace(self.stream, "offline"))
        self.cues = prepare(self.analysis, build(self.analysis), self.root)
        self.session = Session(cache=self.root, trace=self.api.trace)
        self.row = dict(ref=self.cues[0].ref, decision="allow", policy_excerpt="a free invitation",
                        copy_excerpt="Join free", cap_literal="$12", image_index=0,
                        reason="Invitation is free", observation="Free offer")

    def run_review(self, second):
        answers = [{"cached": True, "answer": {"reviews": [r]}} for r in (self.row,second)]
        with patch("semantic.run_batch", side_effect=answers):
            return optimize_batch(self.api, ["demo"], self.session)[0]

    def test_model_restriction_and_trace(self):
        booking = self.run_review(self.row)
        self.assertEqual(booking.plan.remaining, 3800)
        self.assertIn("demo-event", booking.semantic_evidence[0]["sources"])
        self.assertEqual(self.session.calls, 0)
        self.assertTrue(json.loads(self.stream.getvalue().splitlines()[-1])["data"]["source_limits_checked"])

    def test_disagreement_keeps_deferral(self):
        self.assertIsNone(self.run_review(dict(self.row, decision="exclude")).plan)

    def test_independent_anchor(self):
        self.assertIsNone(self.run_review(dict(self.row, policy_excerpt="Maximum $12")).plan)

    def test_missing_or_invented_sources(self):
        for change in ({"policy_excerpt":"free forever"}, {"copy_excerpt":"unverified"},
                       {"cap_literal":"$23"}, {"image_index":1}, {"ref":"foreign"}):
            with self.assertRaises(ValueError):
                validate({"reviews":[dict(self.row, **change)]}, self.cues)
        with self.assertRaises(ValueError):
            validate({"reviews":[]}, self.cues)

    def test_quota_stop_preserves_evidence(self):
        with patch("semantic.run_batch", side_effect=RuntimeError("Included allowance guard failed")) as fn:
            for _ in range(2):
                result = optimize_batch(self.api, ["demo"], self.session)[0]
                self.assertIsNone(result.plan)
                self.assertIn("quota_guard", result.unresolved)
            fn.assert_called_once()

    def test_deterministic_skips_model(self):
        self.analysis = fixture("demo", "Book supported spend.", "Join free")
        with patch("semantic.run_batch") as fn:
            self.assertEqual(optimize_batch(self.api, ["demo"], self.session)[0].plan.remaining, 1000)
            fn.assert_not_called()

    def test_unsupported_media_stays_unresolved(self):
        self.analysis = fixture("demo", "Placement approval requires a person.", "Join", "media/movie.mp4")
        with patch("semantic.run_batch") as fn:
            self.assertIsNone(optimize_batch(self.api, ["demo"], self.session)[0].plan)
            fn.assert_not_called()

    def test_consent_and_batch_bound(self):
        with patch("semantic.run_batch", side_effect=RuntimeError("No cached result")) as fn:
            self.session.approved_digest = "another-packet"
            self.session.review(self.cues)
            self.assertFalse(fn.call_args.kwargs["live"])
        with self.assertRaises(ValueError):
            optimize_batch(self.api, list("abcd"), self.session)

    def test_rejected_answer_still_counts_tokens(self):
        event = {"type":"turn.completed", "usage":{"input_tokens":100, "output_tokens":5,
                                                   "cached_input_tokens":30, "reasoning_output_tokens":3}}
        msg = {"type":"item.completed","item":{"type":"agent_message","text":"{}"}}
        result = SimpleNamespace(returncode=0, stdout=json.dumps(msg)+"\n"+json.dumps(event))
        quota = {"codex":dict(has_credits=False, unlimited=False, primary={"usedPercent":1},
                              secondary={"usedPercent":6})}
        self.session.approved_digest = packet(self.cues)[2]
        with patch("codex_runtime.shutil.which",return_value="codex"), \
             patch("codex_runtime.subprocess.check_output",return_value="mock"), \
             patch("codex_runtime.cli",return_value=("codex",{})), \
             patch("codex_runtime.allowance",return_value=quota), \
             patch("codex_runtime.subprocess.run",return_value=result):
            self.assertEqual(self.session.review(self.cues), {})
            self.assertEqual(self.session.calls, 1)
            self.assertEqual(self.session.journal[0]["known_tokens"],105)

    def test_unknown_usage_stops(self):
        self.session.record("test","audit",None,False)
        self.assertIsNone(self.session.journal[0]["known_tokens"])
        with patch("semantic.run_batch") as fn:
            self.session.review(self.cues)
            fn.assert_not_called()

    def test_approved_packet_cannot_exceed_two_calls(self):
        digest = packet(self.cues)[2]
        self.session.approved_digest = digest
        for role in ("interpret", "audit"):
            self.session.record(digest, role, {"input_tokens":10,"output_tokens":1}, False)
        with patch("semantic.run_batch", side_effect=RuntimeError("No cached result")) as fn:
            self.session.review(self.cues)
            self.assertFalse(fn.call_args.kwargs["live"])

    def test_sample_only_batch(self):
        archive = Archive(sample=True)
        with patch("semantic.run_batch") as fn:
            results = optimize_batch(EvidenceAPI(archive), list(archive.requests)[:3], self.session)
            self.assertTrue(all(b.plan for b in results))
            fn.assert_not_called()

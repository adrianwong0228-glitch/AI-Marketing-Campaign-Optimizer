"""Offline only. Do not use a live Codex login in automated tests."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_runtime import run_batch
from pilot import diagram, prepare, validate


class PilotTests(unittest.TestCase):
    def test_selection(self):
        cases = prepare()
        self.assertEqual(len({r.evidence["request"].case_id for r, _, _ in cases}), 3)
        self.assertTrue(diagram().startswith(b"\x89PNG"))
        with self.assertRaises(ValueError):
            validate({}, cases)

    @patch("codex_runtime.shutil.which", return_value="codex")
    @patch("codex_runtime.subprocess.check_output", return_value="test")
    @patch("codex_runtime.cli", side_effect=AssertionError("live call"))
    def test_cache_miss_is_offline(self, *_):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError, "No cached"):
                run_batch("test", {}, b"", Path(folder), lambda a: None)

    @patch("codex_runtime.shutil.which", return_value="codex")
    @patch("codex_runtime.subprocess.check_output", return_value="test")
    @patch("codex_runtime.cli", return_value=("codex", {}))
    @patch("codex_runtime.allowance")
    def test_unknown_paid_or_low_quota_blocked(self, allowance, *_):
        with tempfile.TemporaryDirectory() as folder:
            for balance, used in ((True, 5), (None, 10), (False, 90)):
                allowance.return_value = {"codex": {"has_credits": balance, "unlimited": False,
                    "primary": {"usedPercent": used}, "secondary": {"usedPercent": 10}}}
                with self.assertRaisesRegex(RuntimeError, "allowance guard"):
                    run_batch("test", {}, b"", Path(folder), lambda a: None, live=True)

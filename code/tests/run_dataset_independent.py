"""Run the full synthetic/local suite without the private dataset corpus."""
from pathlib import Path
import sys
import unittest


CODE_DIR = Path(__file__).resolve().parents[1]
TEST_DIR = CODE_DIR / "tests"
sys.path.insert(0, str(CODE_DIR))

DATASET_ONLY_CLASSES = (
    "test_foundation.ArchiveTests",
    "test_verification.IndependentVerificationTests",
)
DATASET_ONLY_TESTS = (
    "test_eligibility.ScreeningTests.test_all_requests",
    "test_optimization.BookingTests.test_sample_agreement",
    "test_optimization.BookingTests.test_trace",
    "test_pilot.PilotTests.test_selection",
    "test_semantic.SemanticTests.test_sample_only_batch",
)


def filter_suite(suite):
    filtered = unittest.TestSuite()
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            filtered.addTests(filter_suite(item))
            continue
        test_id = item.id()
        if any(name in test_id for name in DATASET_ONLY_CLASSES):
            continue
        if any(test_id.endswith(name) for name in DATASET_ONLY_TESTS):
            continue
        filtered.addTest(item)
    return filtered


if __name__ == "__main__":
    discovered = unittest.TestLoader().discover(
        start_dir=str(TEST_DIR), pattern="test*.py", top_level_dir=str(TEST_DIR)
    )
    result = unittest.TextTestRunner(verbosity=2).run(filter_suite(discovered))
    raise SystemExit(not result.wasSuccessful())

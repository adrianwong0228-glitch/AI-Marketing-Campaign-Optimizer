"""Run retrieval diagnostics only."""
import argparse
import json

from api import EvidenceAPI
from archive import Archive
from verify import verify_all


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--coverage", action="store_true")
    parser.add_argument("--optimize", action="store_true", help="Run local allocation diagnostics")
    parser.add_argument("--trace", help="Create a new JSONL file with --optimize")
    parser.add_argument("--verify", action="store_true", help="Cross-check using independent read-only SQL")
    args = parser.parse_args()
    if not (args.coverage or args.optimize or args.verify) or (args.trace and not args.optimize):
        parser.error("Choose --coverage, --verify or --optimize. Traces require --optimize.")
    report = {}
    if args.coverage or args.verify:
        api = EvidenceAPI(Archive())
        report.update(api.coverage())
        if args.verify:
            report["verified_requests"] = verify_all(api)
    if args.optimize:
        from diagnostics import diagnostic_run
        report.update(diagnostic_run(args.trace))
    print(json.dumps(report, indent=2, sort_keys=True))

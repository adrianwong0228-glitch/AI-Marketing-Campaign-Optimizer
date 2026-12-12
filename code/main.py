"""Run retrieval diagnostics only."""
import argparse
import json

from api import EvidenceAPI
from archive import Archive
from verify import verify_all


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--coverage", action="store_true", required=True)
    parser.add_argument("--verify", action="store_true", help="Cross-check using independent read-only SQL")
    args = parser.parse_args()
    api = EvidenceAPI(Archive())
    report = api.coverage()
    if args.verify:
        report["verified_requests"] = verify_all(api)
    print(json.dumps(report, indent=2, sort_keys=True))

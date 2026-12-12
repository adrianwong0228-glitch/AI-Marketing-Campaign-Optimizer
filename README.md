# Foundation v0.1 · private source backup

This is a standalone snapshot of the participant-authored implementation. There is no input archive or competition Git history here. The full coverage command and dataset integration tests described below require the authorized inputs in the original development checkout. Run the synthetic tests here from code/tests with the parent code directory on PYTHONPATH. The two synthetic revision descriptions in test_foundation.py are paraphrased for this backup. Short parser strings and schema names remain part of the implementation.

## Synchronizing a future milestone

1. Keep the original development checkout authoritative. Finish its tests there and append the development log there only. Record the milestone and test results without including private data in this repository.
2. In this backup check git status --short and git remote -v. Stop on uncommitted work or an unexpected destination. Work on a new local branch from the last reviewed backup commit. Never merge the competition repository, add it as a remote or copy its .git directory.
3. Review the current approved paths with git ls-files. Copy only reviewed source files from the development checkout by exact relative path. This snapshot contains .gitignore, code/requirements.txt, code/{api,archive,contract,main,metrics,verify}.py and code/tests/{test_foundation,test_verification}.py. Map code/DESIGN.md and code/README.md to the repository root. Preserve this section and the synthetic fixture edits when updating. Review new paths, renames and deletions individually. Never mirror the entire folder.
4. Reject symlinks, credentials, raw data, worked answers, transcripts, traces, generated plans, caches and archives. Check code, tests, comments, docs and Git author metadata for private material. Recheck contest rules and repository access before any external transfer.
5. Run the synthetic tests locally. Use git add -- followed by the exact reviewed paths. Inspect git diff --cached --stat, git diff --cached, git diff --cached --check and git status --short. Confirm every staged change belongs in the milestone. Commit locally and verify git ls-tree -r --name-only HEAD and git log -1.
6. Keep the commit local until the owner explicitly approves a push. First verify repository privacy, collaborators and remote history. If the remote has independent commits, stop and review the difference. Never force-push or assume that a private backup authorizes public distribution.

---


# Campaign evidence foundation

See [DESIGN.md](DESIGN.md) for approved decisions, planned features and open choices.

Use Python 3.11 or later. Tested on Windows with Python 3.13.5 and its bundled SQLite.
Run from the original development checkout with authorized inputs beside code/.

```powershell
python -m pip install --no-index -r code/requirements.txt
python code/main.py --coverage --verify
Set-Location code
python -m unittest discover -s tests -v
```

The dependency manifest currently needs no external packages. Coverage reports aggregate retrieval
and observation counts. It makes no network calls and writes no predictions.

The optional verification pass opens a second read-only SQL view of the source databases.
It checks client scopes, delivered ads, published outcome and secondary histories, current limits,
report selection and metric arithmetic. It uses the parsed request and any extracted per-ad
financial terms. It does not independently interpret natural language, review peer comparisons
or issue final evaluator verdicts.

## Python API

Run from code/ or add that directory to the Python import path.

```python
from archive import Archive
from api import EvidenceAPI, Trace

archive = Archive()
case_id = next(iter(archive.requests))
analysis = EvidenceAPI(archive).analyze(case_id)
print(analysis.metrics[0].sources)
```

Use contract.decision_metric(request, result) to convert one delivery to the typed output
shape. Aggregate comparable independent deliveries before emitting placement-level decisions.
Observation.excluded records visible report IDs and exclusion reasons. Future publications
are omitted entirely. metrics.rate_scenario(request, result, delta) changes the numerator
for a confirmed fixed cohort and reports hypothetical compliance and observed headroom
in percentage points. Scenario results are never fed back into the measured metric.

Pass an optional Trace(stream, run_id) to EvidenceAPI as its second argument. Use a caller-owned
UTF-8 append stream with LF newlines. Each JSON line records a retrieval or measurement event.
Fractions are strings in traces to preserve exact ratios. Output contract numeric fields use
JSON numbers. contract.decode reads and checks one CSV row. No plan writer is included yet.

Archive(sample=True) selects sample requests. Only tests load the worked answers.
Archive.retrieve returns a brief, request, scopes, ad and delivery bundles, current limits,
published limit history and separate peer bundles. Archive.peer requires a delivery from
a peer linked to the same campaign in a case-free scope. Archive.peer_history accepts a brand.
Evidence can include ineligible scopes for explanation. Eligibility must be checked before allocation.
Published limit history may contain future-effective proposals. Use limits for current versions.

## Measurement rules

The request cutoff governs delivery, publication, effect and settlement. The decision deadline
only flags whether a known pending settlement is scheduled in time. An open review remains
pending until a count is published. A reported numeric count with no outstanding settlement or
partial-window indication is treated as measured. No future revision is used to infer a status.

Resolve one delivery, qualifying event and stage at a time. Exclude incompatible dashboard
counts and use the latest matching snapshot. Conflicting same-date reports without a unique
signed or reconciled observation are unavailable. A signed correction replaces its prior total.
Each delivery remains separate until the caller verifies cohort independence and comparability
for pool_observations. Secondary rates use the underlying counts, with full precision for limits.

Signed term extraction covers dated per-ad prices and explicit reservation contribution quotes.
Reservation-only terms apply to reservation_value, which floors projected whole outcomes.
Unknown economics remain unavailable. Narrative business conditions, experimental validity,
creative review, optimization and independent scored evaluation are later stages.

The optional bounds and timing names in contract.py are local conventions where the guide
specifies information without naming individual keys. All published sample fields are supported.

# Local verification v0.4 · private source backup

This is a standalone snapshot of the participant-authored implementation. There is no input archive or competition Git history here. The full coverage command and dataset integration tests described below require the authorized inputs in the original development checkout. Run the synthetic tests here from code/tests with the parent code directory on PYTHONPATH. The two synthetic revision descriptions in test_foundation.py are paraphrased for this backup. Short parser strings and schema names remain part of the implementation.

## Synchronizing a future milestone

1. Keep the original development checkout authoritative. Finish its tests there and append the development log there only. Record the milestone and test results without including private data in this repository.
2. In this backup check git status --short and git remote -v. Stop on uncommitted work or an unexpected destination. Work on a new local branch from the last reviewed backup commit. Never merge the competition repository, add it as a remote or copy its .git directory.
3. Review the current approved paths with git ls-files. Copy only reviewed source files from the development checkout by exact relative path. This snapshot contains .gitignore, code/evaluation/baseline.py, code/requirements.txt, code/ocr.ps1, code/{allocation_check,api,archive,audit,batch,budget,codex_runtime,contract,diagnostics,experiment,eligibility,main,media,metrics,optimization,pilot,placement,production,reasoning,semantic,semantic_demo,verify}.py and code/tests/{test_eligibility,test_foundation,test_optimization,test_pilot,test_placement,test_production,test_semantic,test_verification}.py. Map code/DESIGN.md and code/README.md to the repository root. Preserve this section and the synthetic fixture edits when updating. Review new paths, renames and deletions individually. Never mirror the entire folder.
4. Reject symlinks, credentials, raw data, worked answers, transcripts, traces, generated plans, caches and archives. Check code, tests, comments, docs and Git author metadata for private material. Recheck contest rules and repository access before any external transfer.
5. Run the synthetic tests locally. Use git add -- followed by the exact reviewed paths. Inspect git diff --cached --stat, git diff --cached, git diff --cached --check and git status --short. Confirm every staged change belongs in the milestone. Commit locally and verify git ls-tree -r --name-only HEAD and git log -1.
6. Keep the commit local until the owner explicitly approves a push. First verify repository privacy, collaborators and remote history. If the remote has independent commits, stop and review the difference. Never force-push or assume that a private backup authorizes public distribution.

---

# Campaign decision agent v0.4

## Frozen offline baseline

Run `python code/batch.py scored --fresh` from the checkout root, then
`python code/evaluation/baseline.py` for a timestamped audit snapshot.
The scored command replaces the active export. The original comparison
snapshot is under `code/cache/baselines/v04/audited/` in the development
checkout. Keep it private. Compare future audit.csv rows by case_id and
check sha256.json before using the archived files. The adjacent time.txt
and run.txt record the first run with an existing media cache.

Revision `17614ff574f00416cd4f` exported 500 rows in 52.36 seconds, with
453 funded, two explicit holds and 45 deferrals. The built-in evaluator
reported 100 local passes and 400 reviews. The stricter audit recorded
98 local passes, 20 missing required proposals and 382 unresolved cases.
These are development checks. No external semantic model or official
scorer ran. The agent made zero model calls and incurred RM0 extra cost.

The offline pipeline now checks supported signed placement conditions against
delivered copy, CTA, individual gallery cards and served video windows. The
evaluator checks source membership, assignment coverage and supporting OCR.
Unresolved visual gates keep the spend on hold. A local review verdict can
also accompany a computed allocation. Check both the verdict and the unresolved
field in the allocation trace when counting deferred requests.

The deferred command also screens the other requests for semantic topics.
Resume checks the checkpoint digest, case, revision, plan and verdict against
the trace. A damaged checkpoint causes a fresh local decision. After an OCR
environment change, use a new media cache and run with --fresh.

## Local decision pipeline

Use CPython 3.13 on Windows x64 with Windows PowerShell and the installed English
Windows OCR language pack. From the original checkout root with authorized inputs under dataset/ run

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python -m pip install -r code/requirements.txt
.\.venv\Scripts\python -m unittest discover -s code/tests
.\.venv\Scripts\python code/batch.py samples
.\.venv\Scripts\python code/batch.py deferred
```

The samples command reads the reference CSV only after generating plans. Deferred
mode selects previously unsupported mathematical inputs using the baseline builder
and screens the rest for semantic topics. Both write only under code/cache/runs/.
Use this separate command for a full scored run when ready

```powershell
.\.venv\Scripts\python code/batch.py scored
```

The runner calls production.DecisionAPI.decide for each request. It resumes by
default using input and source fingerprints. Use --fresh to bypass decision
checkpoints. Media observations use a separate content and time-window cache.
OCR and video decoding can vary across Windows versions. If OCR is unavailable,
unreadable text cannot verify a claim. The runner never calls an external model.

Scored mode writes output.csv at the checkout root, code/traces/decisions.jsonl
and both reports under code/evaluation/. Hard failures are recorded under the run
directory and prevent a new export. REVIEW rows are drafts and can contain an
unallocated balance because a gate remains unresolved. Inspect these before use.
PASS_LOCAL covers structured evidence, arithmetic and contract checks only.
The current local rules cannot certify visual identity, full intent or every
creative recommendation. Keep caches and development traces out of distribution.

## Selective Codex integration

From the checkout root, use the virtual environment below. The following command replays
two synthetic placements from private cache, or returns deferred results on a cache miss.

```powershell
.\.venv\Scripts\python -B code/semantic_demo.py
```

Only the optional --live flag on this synthetic demo approves its exact evidence packet.
It uses the existing ChatGPT login and requests gpt-6.3-astra. Disable paid overages before
any use. No competition batch is enabled by this command. The private cache is excluded
from Git and cannot guarantee identical results on another machine.

Use semantic.optimize_batch(api, keys, session) for 1–3 requests. The default Session()
permits only cache replay. Live access requires the reviewed packet digest. Every batch
supports up to six candidates, 16 KB of serialized text and 6 MB of JPEG/PNG inputs.
The semantic session allows two live calls, rechecks both quota meters before each call
and blocks at 80% usage or unknown quota, credits or unlimited billing. A 30,000-token
preflight threshold blocks subsequent calls after that much consumption. It cannot cap
one in-flight answer. Use one Session across batches. No automatic retries.

Pass the same api.Trace to Session(trace=...) and EvidenceAPI for a combined JSONL log.
Session.journal separates new usage from cache hits. Cached input and reasoning tokens
are subsets of input and output. Missing usage is unknown and stops the session.
Returned bookings carry semantic_evidence, unresolved flags and the ordinary financial plan.
Two blind model passes adjudicate simple placement eligibility, not full plan correctness.

## Optional subscription pilot

Run `python code/pilot.py` for local cache replay. Cache misses stop by default.
`python code/pilot.py --live` allows one Codex CLI call on a miss. Only run with included
ChatGPT usage, paid overages disabled, and permission for the transformed inputs.
CLI 0.177.3 was tested on Windows. The adapter checks ChatGPT login and usage windows,
removes API key variables, ignores user model configuration, requests read-only ephemeral
execution in an empty temporary folder and rejects tool actions in the result.
Quota checks are safeguards, not a billing guarantee. No credentials are packaged.

The cache key includes CLI version, invocation flags, schema, prompt and synthetic image.
The model is the CLI default and can change. Replay preserves original call telemetry.
Count only new_calls and new_tokens for incremental consumption. The ignored cache is
private. A fresh checkout needs its own authorization for a live run.
This pilot measures selected allocation and interpretation fields, not complete scored plans.

See [DESIGN.md](DESIGN.md) for approved decisions, planned features and open choices.

Tested on Windows x64 with CPython 3.13.5, SciPy 1.18.1 and NumPy 2.5.5.
Run from the original development checkout with authorized inputs beside code/.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install --only-binary=:all: -r code/requirements.txt
.\.venv\Scripts\python code/main.py --coverage --verify --optimize
Set-Location code
..\.venv\Scripts\python -m unittest discover -s tests -v
```

Installation requires the pinned packages or a local wheel cache. After installation the
diagnostic run is offline and writes no submission CSV. Add --trace code/traces/run-name.jsonl
to the root invocation for a fresh local trace. Choose a new filename for each run.
The JSON summary includes the sample comparison, algorithm counts and deferred case IDs.
The diagnostic compares allocations by scope, ad and cents plus the unallocated balance.
It only opens the worked plans after solving all sample requests.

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

from budget import optimize, what_if_budget
booking = optimize(EvidenceAPI(archive), case_id)
if booking.plan is None:
    print(booking.unresolved)
else:
    print(booking.plan.amounts, booking.plan.remaining)  # cents
    print(what_if_budget(booking, 50))  # hypothetical USD, original constraints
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
Unknown economics remain unavailable. Experimental validity, creative approval and the
full scored evaluator still require work.

## Allocation diagnostics

The budget module converts recognized request and approval terms into placement bounds,
shared caps and fixed options. A missing scope cap adds no separate ceiling. An explicit zero
closes that placement. Repeated deliveries require reconciliation before pooling.
Financial results are provisional until creative, comparison and narrative review is complete.
Deferred cases have no plan. A hold is an actual decision to spend zero.

For ordinary divisible buys we assume historical outcomes per dollar continue within the
authorized amount. Cost-efficiency and volume use supported outcome equivalents. Net value
uses incremental contribution after media and applicable incentives. Fixed quotes with explicit
instructions use whole outcomes rounded down. The independent checker replays source limits
and searches for a better integer-cent solution under the compiled constraints. It raises on
a failed check or a 50,000-node verification limit. It cannot prove an unparsed business rule.

What-if budgets may reduce the original envelope. The one-event sensitivity test holds the
denominator fixed. Both leave the original solution unchanged. Trace rational values use
exact numerator/denominator strings and allocations use integer cents.

The optional bounds and timing names in contract.py are local conventions where the guide
specifies information without naming individual keys. All published sample fields are supported.

# AI Marketing Campaign Optimizer — portfolio edition v0.9

A local-first Python reference project for turning dated campaign evidence into
budget recommendations with explicit constraints, traceable calculations, and
visible review status. This edition contains reusable source and synthetic
tests only. It does not contain a competition dataset, scored output, private
evaluation report, submission bundle, trace, or credential.

## What it does

- Retrieves campaign requests, delivery records, limits, comparisons, and
  outcome reports through a small evidence API.
- Resolves dated measurements at the request cutoff, preserves source
  references, and keeps measured facts separate from hypothetical scenarios.
- Checks placement eligibility and supported financial terms before planning.
- Allocates a requested budget against the campaign objective and shared
  constraints, while leaving unsupported cases open for review.
- Produces a typed decision record and independently rechecks the plan against
  source limits and the compiled optimization problem.

## Architecture and optimization

`Archive` reads user-provided local records. `EvidenceAPI` assembles the
request-scoped evidence used by measurement, eligibility, comparison, and
planning modules. `DecisionAPI` coordinates planning, validation, bounded
correction, optional inference, and trace output. See [DESIGN.md](DESIGN.md)
for component boundaries and data flow.

The optimizer selects a method based on the decision structure:

- Greedy allocation for simple independent buys.
- Linear programming with SciPy/HiGHS for divisible spend and shared caps.
- Mixed-integer optimization for fixed-price, indivisible, or mutually
  exclusive options, including integer-cent allocation where required.
- Deterministic tie-breaking and an independent exact search for small
  allocation problems.

The objective is based on supported historical outcomes or net contribution.
Using past yield for future spend is a planning assumption, not a performance
guarantee. Unsupported terms do not silently become constraints or facts.

## Hybrid AI integration

The default decision pipeline is offline. An optional Codex CLI path can
propose a tightly bounded treatment or an evidence-quoted follow-up question.
The structured answer is reviewed in a second session, replayed locally, and
cannot waive unresolved checks or alter measured metrics and allocation
constraints. The text-only v0.9 route only adds an explicitly unresolved
question to rationale.

Live inference requires an explicit call limit and the
`--external-data-permitted` flag. It uses the caller's authenticated CLI
session, has no API-key or purchased-credit fallback, and records known and
unknown usage. Quota checks are safeguards, not a billing guarantee. Any
selected campaign text or media sent to an external runtime must be authorized
for that transfer.

## Synthetic testing

The portfolio includes synthetic unit and integration tests. They do not need
campaign data and do not make live model calls. Install the pinned dependencies
from the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install --only-binary=:all: -r code/requirements.txt
```

Run all tests that are independent of the private input corpus:

```powershell
python code/tests/run_dataset_independent.py
```

Dataset-backed checks require a local `dataset/` directory and are not included
in this portfolio. The dataset-independent suite completed with 128 tests
passing in the preparation environment; no full scored evaluation or live
inference was run.

## Limits and privacy

- Results depend on the quality and completeness of the user's local data.
- OCR and video decoding can miss or misread visual evidence. Missing evidence
  cannot prove a condition is absent.
- Model review is narrow and can share errors with the proposing session; it is
  not independent ground truth or a replacement for human approval.
- This repository contains no competition-derived result counts or
  competition-specific worked answers. Users remain responsible for data
  rights, organizer rules, and approval before sending data to an external
  model.

# Design notes

## Data flow

`Archive` reads user-supplied local records. `EvidenceAPI` selects evidence for
one request and exposes provenance alongside request, delivery, scope, limit,
comparison, and report records. Measurement resolves revisions at the request
cutoff and keeps confirmed facts separate from hypothetical scenarios.

The planner converts only recognized requirements into constraints. It routes
simple independent buys to greedy allocation, divisible buys with shared caps
to LP, and indivisible or exclusive choices to MILP. Results are verified
against both the compiled problem and source constraints before output
encoding. Unsupported or ambiguous requirements remain visible as open checks.

## Model boundary

Offline code owns dates, arithmetic, allocation, schema validation, and
evidence membership. Optional model calls may suggest a bounded treatment or a
follow-up question. The text-only v0.9 route cannot change financial decisions
or resolve an open issue. Local replay checks the packet, quote, result, and
preserved flags. A second session from the same provider can still share the
first session's errors.

Live inference is disabled by default. It requires an explicit call limit and
external-data permission, uses the user's authenticated Codex CLI session, and
records known and unknown usage. Account quota checks do not guarantee billing
outcomes or provider availability.

## Evaluation boundary

Synthetic tests cover arithmetic, optimization, provenance, review invariants,
and selected creative grounding behavior. They do not establish performance
on a private campaign corpus, quality of every interpretation, model
reproducibility, or compliance with a third-party dataset's transfer policy.
Those checks require authorized inputs and human review.

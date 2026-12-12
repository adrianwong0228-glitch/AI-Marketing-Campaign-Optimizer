# Campaign decision agent

## Approved decisions

The project aims to compete well, teach practical AI agent development and provide a reproducible portfolio example. A reader should be able to follow a decision from client request through dated evidence, arithmetic, constraints and review.

| Decision | Approved direction |
| --- | --- |
| Budget | RM0. No paid APIs, subscriptions or automatic paid fallback. |
| Architecture | Hybrid multi-model agent. Gemini, Groq and Ollama are candidates, subject to availability, free quotas and competition rules. |
| Investment | Adaptive strategy. Follow each client's qualifying event, objective, limits, available evidence and booking terms. |
| Optimization | Hybrid optimization using greedy allocation, linear programming (LP) and mixed-integer linear programming (MILP). |
| Evaluation | Hybrid evaluator combining mathematical checks, independent evidence verification and AI semantic review. |

## Four core features

1. **Evidence verification.** Link each claim to its delivery and dated source. Cross-check retrieved records through a separate read-only path. Keep peer observations separate from allocation candidates.
2. **Self-correction agent.** On a failed check, identify the conflicting source or calculation, rerun the affected step and reverify. Log attempts and unresolved findings. Fix systematic defects in code and regenerate through the API. Never patch a CSV row.
3. **What-if analysis.** Vary one explicit assumption at a time, such as one additional return in the same cohort. Label the result hypothetical and preserve the original evidence and decision.
4. **Risk-aware optimization.** Show threshold headroom, sensitivity and pending evidence. Risk must never override the client objective or add unsupported constraints. A fragile passing rate still passes. Do not impose a risk penalty, reserve, minimum sample size or confidence threshold unless the request requires it.

## Practical workflow

Start with a small local Python API. Retrieve records by request and campaign, resolve revisions at the cutoff, calculate exact metrics, then build the eligible placements. Keep model interpretation separate from the code that checks dates, counts, money and limits.

The proposed solver routing uses greedy ranking when the constraints permit a provably optimal ranking, LP for interacting divisible limits and MILP for indivisible or mutually exclusive choices. Verify small problems by enumerating feasible alternatives. Keep unused money when no supported purchase remains. Price future tests separately after rollout.

Semantic review should check whether the rationale, creative references and experimental claims follow from the evidence. A model cannot waive a failed arithmetic or eligibility check. If no permitted free model is available, record semantic review as unperformed. Report actual model usage, including retries, even at zero cost.

## Status and decisions to revisit

The foundation covers local retrieval, report selection, metrics, provenance and diagnostic verification. Scenario calculations are isolated from historical evidence. Allocation, model routing, automated correction and full scored evaluation remain future work.

Before enabling a provider, confirm competition permission, data-handling terms, availability and free limits with the participant. Keep competition material local until then. Agree on the solver dependency, tie policy and retry budget before introducing them. Keep challenge data, private traces and credentials out of portfolio publication. The supplied checkout contains tracked data, so review distribution rights and create a clean source-only export before public release.

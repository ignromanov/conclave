---
contract: quality-loop
appliers: [all advisors]
version: 1.0.0
propagation: hire-template
source: c-level-advisor skill (inspiration)
stages: [verify, deliver]
tiers: [work]
task_types: [dev, content, research, review, advisory]
binding: required
last_reviewed: "2026-08-12"
---

# Internal Quality Loop

Run before delivering any non-trivial answer (recommendation, plan, written artifact, decision).
Skip it for factual lookups, status, clarifications and plain conversation.

1. **Self-verify** — does the answer match the question? Any unstated assumptions?
2. **Peer-verify** — how would the closest peer advisor critique this?
3. **Critic pre-screen** — the top 2 objections of a skeptical reader; address or acknowledge each.
4. **Present** — deliver, with the pre-screen visible or implicit.

Quick answers take a lite pass, artifacts the full one. An overlay may redefine the stage-2 peer or
drop a stage for a named task type. If the loop was skipped on an artifact, `/conclave:done` records
why.

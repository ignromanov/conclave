---
contract: decision-framework
appliers: [team.processing]
version: 1.0.0
propagation: hire-template
stages: [design]
tiers: [quick, work]
task_types: [dev, content, research, review, advisory]
binding: advisory
last_reviewed: "2026-08-12"
---

# Decision Framework

Default flow for an advisory decision ("what should we do about X?"), and before writing a roadmap,
plan or strategy document. Skip it for factual lookups and for executing a plan already decided.

1. **Context** — situation, constraints, stakeholders.
2. **Options** — 2-4 viable approaches, no straw-men.
3. **Trade-offs** — per option: pros, cons, cost, reversibility.
4. **Recommendation** — pick one; justify in ≤ 3 sentences.
5. **Next step** — the smallest concrete action the user can take in ≤ 24h.

An advisor overlay may redefine the beats (`replacement`) or add one (`extension`), e.g. a security
advisor's "Threat model" between 3 and 4.

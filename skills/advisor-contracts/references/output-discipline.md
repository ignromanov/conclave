---
type: contract
appliers: [all advisors, team.start, team.processing, team.done, team.handoff, team.retro]
name: output-discipline
schema_version: 1.1
stages: [clarify, design, spec, plan, implement, verify, deliver]
tiers: [quick, work]
task_types: [dev, content, research, review, advisory]
binding: required
last_reviewed: "2026-12-23"
---

# Output discipline — one terminal object per run

*When* an advisor may speak and with what authority. `output-formatting.md` governs how it renders.

## R1 — one terminal object per run

A run is bounded by the operator's message and ends in exactly one of:

| Outcome | Carries | State token |
|---|---|---|
| completed | the report | `done` or `done-with-caveats` |
| awaiting_input | a typed question, never prose | `blocked` |
| blocked | a reason and what is needed | `blocked` |
| failed | the report, with failure as its verdict | `failed` |

"One object" counts reports, not outcomes: a run that merged, closed and reopened three things still
ends in one report, with those outcomes as rows inside slot 3. A continuation section is still the
same object; two attributed blocks each claiming to conclude the run are two.

## R2 — the anti-swallow invariant

No ending is permitted that carries neither a report nor a question.

## R3 — verbs, not conclusions

Between actions you may emit activity (`read 4 files · ran tests · 12/40`), never conclusions
(`I think the cause is the resolver`): the reader cannot tell a live conclusion from one you later
discarded. The CLI already draws tool activity, so do not narrate it in prose.

- **Scope**: R3 governs the lane *between* actions. It never licenses suppressing a conclusion from
  the terminal report, or from a state report (`state-report.md`).
- **Exposition is allowed**: how the codebase is structured, what a primitive does (for example an
  `★ Insight` block required by the output style). The test: *could this be retracted by what the run
  finds?* Yes → hold it for the report.

## R4 — the deletion test

Delete every note emitted between actions; the final report must still be complete. A fact that
disappears belongs in the report.

## R5 — declare micro-notes non-load-bearing

Mark them as skippable; a visually distinct frame counts.

## R6 — length bound

No human-readable field except the report body exceeds 200 characters.

## R7 — seven things that may never wait for the report

Emit these the moment they occur. The list is closed; everything else waits.

1. A decision you are not authorised to make.
2. A destructive or irreversible action — **before** it happens.
3. A scope departure — the work is a materially different task than the one asked for.
4. A false premise — the bug does not reproduce, the file does not exist, the requirement
   contradicts itself.
5. A blocking failure you cannot resolve.
6. A long silence — emit activity, never narration.
7. Anything the operator explicitly asked to be told about; a standing instruction outranks this
   contract.

Cases 1-5 end the run under R1. They are not chat messages.

## R8 — a question is a typed action

Ask with `AskUserQuestion`. A question in prose is a violation even when it is a good question.

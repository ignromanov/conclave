---
name: advisor-contracts
description: >-
  Internal contract library — NOT auto-activated. The shared behavioral substrate every advisor
  session loads: session lifecycle, agent-data policy, decision framework, quality loop, feedback
  protocol, output formatting, executor protocol, persona voice, and the spec-051 memory invariants
  (full set in the SKILL.md table). Load by path when authoring or auditing advisor behavior;
  `/conclave:processing` imports the references directly. Not a standalone advisor — the common contract
  substrate for the roster.
---

# advisor-contracts

The contract substrate shared by every Conclave advisor. The individual contracts live under
[`references/`](references/), are imported verbatim by `/conclave:processing` once the task is known, and
are read by the engine's `session_init` overlay scan. This SKILL.md is the discovery entry point;
the references are the authoritative content.

⚠️ That import is an **explicit per-file list, not a glob**: a command loads only the contracts named in
its own ``!`cat …/references/<name>.md` `` lines. `processing` loads the set a whole session works under;
`start` stays light (spec 125) and the later commands load only what they add. A reference added to this directory
reaches no session until it is wired into such a list. `state-report.md`, `persona-voice.md`,
`executor-protocol.md`, `autonomous-pipeline.md`, `spawned-advisor-brief.md` and
`spec-051-invariants.md` are in none; they are loaded by path when needed.

Every import is paid for on every run: `tests/test_prompt_load_budget.py` holds a ceiling per command.

## `appliers:` — who loads a contract

Every reference declares its scope in frontmatter, and the suite reads it (#268):

```yaml
appliers: [all advisors]                      # policy — binds wherever it is loaded
appliers: [all executors]                     # exec-*.md agent-defs
appliers: [team.start, team.processing]       # these commands must load it: import, or a path in a step
appliers: [all advisors, team.start]          # universal, and start.md must load it
```

Two gates, both directions, in `tests/test_a_contract_declares_who_loads_it.py`:

- a command may import only contracts whose scope covers it;
- a contract naming `team.<cmd>` must actually be imported by `commands/<cmd>.md`.

## Absorbed contracts and branch contracts

Most references are **absorbed**: they bind by sitting in the session's context, and no step
names them. That is correct, not a gap — a ceremonial sentence pointing at
`advisor-anti-patterns.md` adds nothing a reader obeys.

A **branch** contract is different: it states what fires it and carries `## Steps` to run, so some
command must evaluate its trigger. Exactly one reference is a branch today —
`first-launch-protocol.md` — and the suite derives that from the document rather than from a
declared field. A branch a command imports and never
names is dead prose (GH#169).

| Reference | Governs |
|-----------|---------|
| `session-lifecycle.md` | the mandatory start → processing → done lifecycle |
| `agent-data-policy.md` | CODE vs DATA boundary, where an advisor may write |
| `github-issues-protocol.md` | GitHub Issues as source of truth |
| `decision-framework.md` | confidence-graduated authority |
| `quality-loop.md` | the per-task quality gate |
| `feedback-protocol.md` | how advisors emit feedback into the notebook |
| `output-discipline.md` | when an advisor may speak, and with what authority |
| `output-formatting.md` | the ▍-framed output instantiation |
| `state-report.md` | the inventory surface — what a state answer shows, and in what order |
| `question-shape.md` | the prose-context + condensed-Ask pattern |
| `advisor-anti-patterns.md` | failure modes to avoid |
| `first-launch-protocol.md` | first-session bootstrap |
| `persona-voice.md` | the 4-axis persona identity |
| `executor-protocol.md` | how advisors dispatch `exec.*` executors |
| `autonomous-pipeline.md` | the 089 oracle/verifier signal flow |
| `spawned-advisor-brief.md` | brief shape for spawned advisor subagents |
| `spec-051-invariants.md` | memory-architecture invariants |

> Not a standalone advisor — infrastructure shared by the roster.

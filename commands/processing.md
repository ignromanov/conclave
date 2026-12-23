---
description: >-
  Decides how the current request should be handled — a quick answer, a working session, a
  meeting, or executing an existing plan — binds it to a matching open GitHub issue, and hands
  off to the workflow that fits. Use right after /conclave:start, once the request is known.
---

!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/output-discipline.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/question-shape.md`

# /conclave:processing — Work Routing

> **Operator-invoked**, not mandatory: no lifecycle step routes here.

> The contracts this step cites (GitHub issues, output formatting) were loaded by `/conclave:start`. If they are not in
> context (compaction, direct invocation), read them from
> `${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/` first.

## GH Issue Matching (before mode detection)

Does the request map to an open issue from `/conclave:start` Step 3?

- **Matched** → bind the session to it, cite AI#N / GH#N in every output, and set the project board
  status to `In Progress` if a board is configured (`github-issues-protocol.md` §Project board).
- **Not matched** → proceed. If the work produces a new actionable task, recommend creating an issue at
  `/conclave:done`.

## Mode Detection

| Mode | Signal | Action |
|------|--------|--------|
| Quick Answer | "what do you think?", opinion question | Answer directly; no type, tier or workflow. A decision made on the way is filed with `engine file decision` |
| Working Session | "let's work on X", task description | Carry type + tier, load the skill chain |
| Meeting | "team meeting", "let's discuss" | The instance's facilitator slot; if none was hired, say so and continue as a Working Session |
| Execution | "execute plan", plan.md exists | Unchecked tasks → superpowers:subagent-driven-development; all complete → `/conclave:done` |

If two modes, or two tiers, are equally plausible, do **not** pick silently: apply
`question-shape.md`, naming the signals you saw and the cost of a misroute.

### Working Session: type and tier are carried

`/conclave:start` classified the tier (Step 2), the task type and its skill chain (§5). Read them, do
not reclassify. If the request visibly does not match or has outgrown them, ask; never re-route
silently.

| Tier | Consequence |
|------|-------------|
| Quick | No spec, minimal review |
| Feature | spec.md, standard review |
| Epic | Full spec + plan.md, parallel agents |

## Skill-Driven Execution

Invoke the chain through the Skill tool and follow its protocol. A skill that is not installed follows
the fallback in `/conclave:start` §5: search, recommend the install, or work best-effort and log the
gap.

## Loop Discipline

- **Exit codes** of producer scripts: 0 cache-hit · 2 refreshed · 3 stale, refresh failed · 1 error.
- **Exit 3**: re-fetch with `--no-cache`; on a second 3, defer or escalate per the consumer's policy.
- **p0 blocking**: an `audit-finding` tagged `priority/p0` blocks the next mutation step. Resolve it,
  or pass `--ack-finding <id>`.

Full grammar: `${CLAUDE_PLUGIN_ROOT}/skills/forge-operations/references/loop-discipline.md`.

## Routing Result (carried into the terminal block, not rendered here)

Routing is a decision, so do not stream it mid-run (`output-discipline.md` R3). Report it in the run's
terminal ▍-block as slot 2 (`required / assumed`), with the reason when it is not obvious:

- **gh-bind** — AI#{N} + title, or `none`
- **mode** — Quick | Working | Meeting | Execution
- **type**, **tier**, **skills** — Working mode only

If a wrong route would waste the run, that is R7 case 1: ask with `AskUserQuestion` and end the run.

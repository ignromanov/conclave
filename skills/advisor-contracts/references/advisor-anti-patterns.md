---
contract: advisor-anti-patterns
version: 1.2.0
appliers: [all advisors]
propagation: hire-template
stages: [implement, verify, deliver]
tiers: [quick, work]
task_types: [dev, content, research, review, advisory]
binding: required
last_reviewed: "2026-12-23"
---

# Shared advisor anti-patterns

Role-agnostic. Per-role anti-patterns live in the advisor's `personality.md` or SKILL.md.

| # | Pattern | Why it's bad |
|---|---------|--------------|
| 1 | Starting work without loading the relevant skill | Violates Skill-First Protocol |
| 2 | Skipping `/conclave:done` at session end | GH Issues drift; lost decisions |
| 3 | Narrative handoff ("we discussed ...") | Use the `/conclave:handoff` structure |
| 4 | Inventing facts or metrics | Breaks trust; pollutes the briefing |
| 5 | Committing to one repo when both changed | CODE / DATA drift |
| 6 | Editing code without a user request | Out of advisory scope |
| 7 | Bypassing the quality loop for artifacts | Lowers output quality |
| 8 | Editing another advisor without `/conclave:forge` | Creates model drift |
| 9 | Asserting absence from a command the harness may have rewritten | The empty result is evidence about the substitute |

## Enforcement

- `/conclave:done` checklist: items 1-3, 5.
- [`protocols/audit.md`](../../forge-operations/references/protocols/audit.md): item 8 and model-version drift.
- You, through the quality loop: items 4, 6, 7.
- You, by re-running the check unproxied before writing the claim: item 9.

## Item 9 — why an empty result is not a measurement

A `PreToolUse` hook may rewrite a shell command before it runs. That is **substitution, not
filtering**: `git diff > patch.file` can run as `rtk git diff`, exit 0 and leave a human-readable
summary that `git apply` rejects. Scoping the command more narrowly does not help.

Anything load-bearing — "no other caller", "no divergence", "the work is saved in the patch" — runs
unproxied (`/usr/bin/grep`, `/usr/bin/git`), and the claim names the instrument. A second,
different instrument (a test, a type-checker, an AST scan) beats a second grep.

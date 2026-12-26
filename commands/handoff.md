---
description: >-
  Writes a structured resume-prompt for unfinished work — what was done, what is left, and
  where to pick it up — so the next session continues instead of rediscovering the context.
  Use when stopping mid-task; /conclave:done invokes it automatically when work is incomplete.
---

!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/output-discipline.md`

# /conclave:handoff — Resume Prompt Creation

> **MANDATORY** when work is incomplete. Invoked by `/conclave:done`.

## Resume-Prompt Format

```markdown
# Resume: [task name]

> Created: YYYY-MM-DD | Agent: [name] [emoji] | GH Issue: #N   ← resolvable, or "none — <why>"

## Status: IN_PROGRESS | BLOCKED
## Task: one-line description
## Completed
- bullet items (3-7)
## Current State
- paths of the files that were modified (paths, not descriptions)
## Next Steps
1. concrete action (not "continue work")
## Blockers
- if any (or "None")
## Failed Approaches
- what was tried and why it didn't work (or "None")
## Required Skills
- skills needed in the next session
```

Structured fields with concrete values, never narrative prose ("we discussed…").

## Validation — before filing

1. Every path in "Current State" exists (`ls` each one).
2. The GH issue is still open: `gh api repos/<code-repo>/issues/<N> --jq .state`. Closed means the
   handoff is already exhausted: file nothing, or reference the successor issue. Issues live in the
   CODE repo, never in DATA, so name that repo.
3. Next Steps are actionable, and Required Skills are real names from the available-skills list.
4. A failure's root cause is stated as fact only with the output that confirmed it; otherwise label it
   `hypothesis:`.

## File handoff

Compose the body into `/tmp/handoff-<slug>.md`, then:

```bash
python -m engine file handoff \
  --from <advisor> --to <recipient> \
  --date <ISO-date> --priority <p0|p1|p2|p3> \
  --title "<title>" --slug <slug> \
  --body-file /tmp/handoff-<slug>.md \
  --gh-issue <#N | AI#N | owner/repo#N | https://github.com/o/r/issues/N> \
  [--policy <ref>]
```

- **`--to` decides who receives it**: it surfaces at *that* advisor's next session start, not at
  yours. Only a hired advisor id is accepted.
- **The reference is required**: it is how a later reader answers "is this still live?". Free text, a
  bare number and a spec number are refused. With genuinely nothing to reference, replace
  `--gh-issue` with `--no-issue "<why>"`; the reason is written into the document.
- Through `/conclave:done` the same pair is `--handoff-issue` / `--handoff-no-issue` on
  `engine session close`, and the commit is part of its aggregate. Filed outside it, `git add` and
  `git commit` are yours.
- **Retire a handoff whose work shipped**: `python -m engine lifecycle archive-handoff <filename.md>`
  (a reversible move). Untouched for more than 336h it drops to the `stale handoffs` list.

## Chat-output

▍ **{persona-emoji} {advisor} · handoff · {date}**
▍
▍ **status**     {IN_PROGRESS | BLOCKED}
▍ **to**         {persona-emoji} {recipient}
▍ **slug**       `{slug}`
▍ **file**       `ops/handoffs/{date}-{advisor}-{slug}.md`
▍ **gh-issue**   AI#{N} ({title})                    ← or `none — {reason}`
▍ **priority**   {p0 | p1 | p2 | p3}
▍ ⚠ **blocker**  {one line}                          ← OMIT if IN_PROGRESS
▍
▍ **next →** resume via `/conclave:start` in the next session

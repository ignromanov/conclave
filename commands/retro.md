---
description: >-
  Runs a three-question retrospective — what worked, what did not, what to try next — and
  appends it to the retro log. Use at a session or sprint boundary when the team wants the
  lesson recorded rather than re-learned. Takes about ten minutes.
tier: lifecycle
created: 2026-05-07
---

!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/output-discipline.md`

# /conclave:retro — Lightweight retrospective

> 3 questions, ≤10 min, append-only log.

Run it when the founder says "retro" / "ретро", after a major spec completes, or after every 3rd
`/conclave:done`. It needs 2+ participants or a finished multi-session epic; it is not for solo work.

## Three questions

Ask them through AskUserQuestion; the founder and any dispatched advisors contribute.

1. **What worked?** — keep doing
2. **What didn't?** — stop or change
3. **What to try?** — small experiment for the next cycle

## Output

Append to `.conclave/agent-memory/advisors/retros/YYYY-MM-DD-retro.md`:

```markdown
---
date: YYYY-MM-DD
participants: [list]
trigger: manual|auto-spec-complete|every-3rd-done
---

# Retro — YYYY-MM-DD

## Worked
- ...

## Didn't
- ...

## Try next
- ...

## Action items (optional)
- @<advisor>: <task> (priority: pN)
```

An action item never stays free-floating: file it as a GH issue.
`python -m engine inbox to-issues --advisor <id> --file <path>` prints the `gh issue create` commands
and runs them only with `--execute`.

## Chat-output

▍ **participants · retro · {date}**
▍
▍ **trigger**    {manual | auto-spec-complete | every-3rd-done}
▍ **worked**     {one-line summary}
▍ **didnt**      {one-line summary}
▍ **try-next**   {one-line summary}
▍ **action →**   {persona-emoji} {assignee}: {task} ({priority})  ← OMIT if none; one row per action
▍ **file**       `agent-memory/advisors/retros/{date}-retro.md`
▍
▍ **next →** file action items as GH Issues

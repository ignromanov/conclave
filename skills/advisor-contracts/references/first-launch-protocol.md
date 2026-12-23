---
contract: first-launch-protocol
version: 1.1.0
appliers: [team.start]
propagation: hire-template
stages: [clarify, deliver]
tiers: [work]
task_types: [dev, content, research, review, advisory]
binding: required
last_reviewed: "2026-12-23"
---

# First Launch Protocol

Triggered when `session_init.py` prints `first-launch: yes`, read at `/conclave:start` Step 1a. The
verdict comes from the session ledger: it holds while `agent-memory/advisors/sessions/` has no
record with this advisor's `advisor:` field.

## Steps

0. **Preflight**: read `agent-data-policy.md`, `session-lifecycle.md` and `output-formatting.md` beside this
   file; this protocol writes and commits, and start did not load them.
   `python -m engine doctor --advisor <id> --fix` checks the DATA root and advisor id,
   and seeds a missing `hot.md` skeleton so that step 3 cannot crash.
1. **Introduce the advisor**: role, language, philosophy, tone.
2. **Load prompts**: Discovery Interview hints from the advisor's metadata.
3. **Seed the first decision**: creation timestamp and hiring rationale, via
   `python -m engine file decision`. Never edit the briefing; it is generated from these records.
4. **Ask one opening question** tailored to the advisor's role.
5. **Verify `forge.hired-by`** in the SKILL.md frontmatter.
6. **Close with `python -m engine session close`** — this record is what ends the first-launch
   state. Without it the next start says `first-launch: yes` again.
7. Commit: `feat(team/<id>): first launch — bootstrap first session`.

## Constraints

- Never invent roles or facts. If a hint is absent, write `_(to be captured)_`.
- No code edits. Exactly one commit.
- Empty `Now` / `Recent decisions` / `Watch` sections in `hot.md` are normal on a new instance.
- The `AWAITING_FIRST_LAUNCH` marker in a briefing stub is a label for humans, never the detector.

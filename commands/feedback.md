---
description: >-
  Records a work review at the end of a session or dispatch — what caused friction, where it
  happened, the evidence for it, and the one change that would fix it. Use when finishing any
  agent run; the items feed the triage backlog that repairs the system.
---

!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/feedback-protocol.md`

# /conclave:feedback — Universal Work Review Emission

> **MANDATORY** at the end of every session or dispatch.

The schema, enums and minimum-item rule are in `feedback-protocol.md` above. This command is the
procedure.

## Step 1 — Capture the skill version

```bash
SKILL_VER="sha256:$(shasum -a 256 .claude/skills/<your-skill>/SKILL.md | cut -c1-12)"
```

`<your-skill>` is the primary skill of this session; for several, the entry-point one.

## Step 2 — Scaffold the review file

From the engine's CODE root, with `CONCLAVE_AI_ROOT` naming the DATA root:

```bash
cd "${CLAUDE_PLUGIN_ROOT:-${CONCLAVE_ENGINE_ROOT%/engine}}" && export CONCLAVE_AI_ROOT="<DATA root>"
uv run --project engine/scripts/feedback \
  python engine/scripts/feedback/feedback_emit.py \
  --agent <your-agent-slug> \
  --agent-type <advisor|executor|other> \
  --session-ref <session-id-or-dispatch-id> \
  --skill-version "$SKILL_VER" \
  [--no-op]
```

It writes `ops/feedback/<today>/<agent>-<session>.md` as a draft and prints the path.

## Step 3 — Fill in the review

- Replace the `summary` placeholder with one neutral sentence: what was attempted, what happened.
- One item per distinct finding; count minor variants in `below_threshold_count`.
- `evidence` is a concrete artefact: `bash exit=1: command not found: uv (line 42 of emit.sh)`, not "my
  observation".

```yaml
items:
  - id: it-1
    category: skill-gap
    layer: skill
    location:
      skill: exec.atlas-dev
      section: "Before Exit"
    observation: "emit.sh path still referenced in Before Exit block after channel B deletion"
    severity: medium
    frequency: every-dispatch
    evidence: "grep result: .claude/skills/exec.atlas-dev/SKILL.md:L88 contains emit.sh"
    suggested_fix: "Replace the emit.sh reference with /conclave:feedback."   # optional
```

**Data classification** — none of these may appear in any field; use reference ids and excerpts:

- wallet addresses, private keys, tx-hashes (`0x` + 40 or 64 hex)
- GH tokens (`gh[ps]_…`), RPC URLs (`alchemy|infura|quicknode|drpc`)
- invoice URL fragments (`#N4Ig`, `#H4sI`), `?og=` params
- social URLs (`t.me|twitter.com|x.com|farcaster.xyz|warpcast.com`), IP and email addresses
- wiki paths outside `_bridges/`

Leave the DATA CLASSIFICATION WARNING comment in the file.

## Step 4 — Finalize

```bash
uv run --project engine/scripts/feedback \
  python engine/scripts/feedback/feedback_emit.py \
  --finalize "<path printed by Step 2>"
```

It validates, then flips the draft flag. On a violation it prints the error and leaves the draft: fix
the field and re-run. Do **not** hand-edit `_draft`.

## Multi-advisor meetings

Each participating advisor emits their own review; the facilitator adds one on the workflow itself.
Overlapping fingerprints are expected and deduplicated.

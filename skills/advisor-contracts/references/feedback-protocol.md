---
contract: feedback-protocol
appliers: [all advisors]
stages: [deliver]
tiers: [quick, work]
task_types: [dev, content, research, review, advisory]
binding: required
last_reviewed: "2026-12-23"
---

# Feedback Protocol — Unified Work Reviews

Every agent emits a work review at the end of every session or dispatch, executors included, whatever
the outcome. The items feed the triage backlog that repairs the system.

## Review schema

One review = one file, `ops/feedback/YYYY-MM-DD/<agent>-<session>.md`: structured frontmatter, plus
optional notes in the body.

### File-level frontmatter

| Field | Notes |
|-------|-------|
| `feedback_id` | auto — `fb-<unix-ts>-<6 hex>` |
| `agent` | emitting agent |
| `agent_type` | `advisor` (any advisor or lifecycle command) · `executor` (any `exec` agent) · `other` |
| `session_ref` | session id / dispatch id |
| `created`, `updated_at` | ISO8601; `updated_at` moves on every rewrite |
| `skill_version` | `sha256:<12-hex>` of the primary skill |
| `summary` | one neutral sentence framing the session (always present) |
| `items[]` | cap 3–5, highest value first |
| `below_threshold_count` | minor items that did not make the cap; `> 0` requires at least one item |
| `_draft` | `true` until finalized; the index skips drafts |

`items[]` may be empty in two cases: a structural no-op (`--no-op`: zero mutations, zero side-effecting
tool calls), or an advisor session whose retrospective answered `nothing` to every prompt; say so in
`summary`. An unexamined "nothing notable" is neither.

### Per-item fields

Enums are closed; an unknown value rejects the review.

| Field | Values / rule |
|-------|---------------|
| `id` | **string** (e.g. `"i1"`) — a bare YAML int rejects the whole review |
| `category` | `script-defect` · `doc-contradiction` · `naming-inconsistency` · `skill-inaccuracy` · `skill-gap` · `process-friction` · `data-access` · `idea` · `positive` · `near-miss` |
| `layer` | `infra` · `skill` · `contract` · `memory` · `workflow` — where the defect surfaced |
| `location` | **mandatory** object `{ file, line?, skill?, section? }`, at least one of `file` / `skill` / `section`. `skill` is a skill-path slug matching `team.*` / `exec.*` / `workflow.*` / `util.*`, **not** a bare agent name |
| `observation` | **mandatory** — what was witnessed: output, error, missing field. Not an opinion |
| `evidence` | **mandatory** — a specific tool-call id, file excerpt or test output. Missing ⇒ rejected at ingest |
| `severity` | `low` · `medium` · `high` · `critical` |
| `frequency` | `first-time` · `occasional` · `every-dispatch` |
| `interpretation` | optional — root cause |
| `suggested_fix` | optional — one concrete change, ≤2 sentences. **Never invent one to fill the field** |
| `occurrence_count`, `notes` | optional |
| `fingerprint` | auto — hash of `(location, category)`, the dedup key |
| `status` | `open` · `accepted` · `in_progress` · `resolved` · `re-occurred` · `rejected` · `deferred` · `acknowledged` |
| `owner`, `issue`, `resolved_at` | written by triage |
| `migrated`, `legacy_source` | legacy imports only |

`re-occurred` is set by the emitter. `acknowledged` is terminal for `positive` and `near-miss`,
which name no fix.

### Routing (set by triage)

The owner is **whoever decides the shape of the fix**, never the `layer` it surfaced in.

1. Name the artefact the fix changes — a file, or the verb that writes it.
2. The owner is the advisor whose declared scope covers it: the `description` in its agent
   definition. Read owners from the roster.
3. Two scopes cover it → the one whose `Not for …` clause does not exclude it. None covers
   it → Forge, with the gap named in the triage note: that is a roster gap, not meta-work.

Forge's own fence: agent text (skills, contracts, commands, templates), the roster, and the
hire / evolve / audit protocols.

An `idea` routes the same way. A `positive` or `near-miss` gets **no owner** and no issue.

## How to emit

```bash
python engine/scripts/feedback/feedback_emit.py \
  --agent <slug> --agent-type <advisor|executor|other> \
  --session-ref <id> --skill-version sha256:<12-hex> [--no-op]
# fill items[], then finalize through the validating path:
python engine/scripts/feedback/feedback_emit.py --finalize ops/feedback/<today>/<agent>-<session>.md
```

`--finalize` validates and flips `_draft` only if the review passes; otherwise it names the
offending field. Never edit the flag by hand: `engine session emission-gate` checks the same three
conditions (file present, not a draft, schema-valid) before `/conclave:done` may proceed (GH#310).

## Cadence triage

`/conclave:start` prints a `feedback:` line when triage is due: more than 7 days since the last
*completed* triage, or ≥ 15 new reviews since. `/conclave:triage` runs the pipeline.
Nothing closes a stale item on its own: `feedback_triage.py --monthly` only **lists** them.

Routing waits for that window. An agent blocked mid-session still tells the user live.

## What this is NOT

Not a product bug tracker (GH Issues), not strategy opinion (mentions, decisions), not a session
diary (`sessions/`), not a request channel to the user (tell them directly **and** record it here).

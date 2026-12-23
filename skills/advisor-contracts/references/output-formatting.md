---
type: contract
appliers: [all advisors, team.processing, team.done]
name: output-formatting
schema_version: 5.0
stages: [clarify, design, implement, verify, deliver]
tiers: [quick, work]
task_types: [dev, content, research, review, advisory]
binding: required
last_reviewed: "2026-12-23"
---

# Output Formatting Contract — the ▍-framed block

How every advisor block in chat looks, and what a report must contain. `output-discipline.md`
governs *when* you may speak. Files on disk (handoffs, retros, session records) keep their own
markdown format; this contract covers chat output only.

**Core principle**: silence on success, signal on exception. Structure comes from alignment, bold
keys and one `▍` frame, not from decoration.

## Render format (canonical)

```
▍ **{persona-emoji} {advisor} · session-end · {date}**
▍
▍ **committed**  `{repo} {sha1}` {kind} + `{sha2}` {kind}
▍ **filed**      `{decisions_path}`
▍ **updated**    hot.md ({sections touched})
▍ **changed**    {N} files — {short_breakdown}
▍ **recorded**   `{session_record_path}` {duration}
▍ **mention →**  {persona-emoji} {recipient} ({topic})
▍ ⚠ **infra**    {one line}                       ← exception rows only when NOT clean
▍ **reflexion**  "{one-sentence post-mortem}"
▍
▍ **next →** {primary next action} · {optional second}
▍
▍ **Concepts**: advisor:{slug}, {3-5 domain tags}
```

`▍` (U+258D) opens every line, blank spacers included. Values start at column ~14 from the gutter.

## Rules

### 1. Silence on success, signal on exception — session-summary scope only

Show a row only when it has content; omit empty and zero rows. `⚠` (warn) or `✗` (error) sits
between the gutter and the bold key, only on a row that deviates from "ok". A clean block has
neither, and that absence is the green signal.

This governs summaries and other *exception surfaces*. A **state report** is an *inventory
surface*: it states successes and renders zeros — see `state-report.md`.

### 2. Functional emoji set (4 max) + persona emoji

Functional: `⚠` warn · `✗` error · `▍` frame · `→` next action. Nothing else decorates a row: no
📦/💬/📜, no ✅/🟢, no two-glyph stacks, no decorative closing line.

Persona emoji identifies an agent: one per agent, stable across sessions, read from the agent-def
frontmatter (`emoji:`) and never assumed. Only 🔨 Forge is fixed by the engine. It appears in two
places: your own in the header line, and another agent's in a value cell that refers to them.

### 3. ▍-gutter + bold keys, not table syntax

- No markdown tables (one exception under slot 4 below), no box-drawing (`╭─╮`, `┌┬┐`), no heavy `▌`.
- Pad with plain spaces, never HTML entities: the chat shows `&nbsp;` literally.
- A long value continues on the next ▍-line, indented to the value column, with no key and no
  chevron. `›` is reserved for list items (Pattern C).

### 4. Inline sidecars

`infra` and `reflexion` are ordinary rows of the same block, never a separate section.

### 5. `next →` is required, machine-readable

One line, imperative actions separated by `·`. `engine briefing build` seeds the next session's
queue from it.

### 6. ▍-block is the universal emphasis convention

The same frame carries session summaries, PENDING decisions and mid-session callouts: bold title,
lone `▍`, content. At most one ad-hoc ▍-block per response.

### 7. No bare identifiers — the referent travels with the pointer

An issue number, spec number, slug or SHA is a pointer, and the operator does not hold the registry
in memory. Every identifier outside the header and the `recorded`/`committed` rows carries an
inline gloss in the same cell, repeated per block: `#142 (102 charters fields that do not exist)`,
not `#142`. The same goes for `Concepts` tags and for any glyph outside the functional four. When
the gloss overflows the column, keep the gloss and wrap the value.

### 8. The voice is always named

Every ▍-block opens with persona emoji + agent id. Anything the reader is meant to act on arrives
inside such an attributed block; prose outside it is working narration.

## Severity source-of-truth

- `⚠`/`✗` come only from a real signal: non-zero exit code, failed `gh` call, failed audit.
- Omitting a row asserts "checked, no signal". If you are not sure the check passed, emit the row
  with `⚠` and the reason. An impression ("session went well") never justifies omitting one.

## Report slots (spec 113 §6)

What a report must contain. **Lead with requirements and assumptions, never with a narrative of
what you did**: readers miss more errors in a process story, and trust it more.

| # | Slot | Binding |
|---|---|---|
| 1 | **verdict** — one line + a token from `done · done-with-caveats · blocked · failed` | MUST |
| 2 | **required / assumed** — what was asked, what you assumed to proceed | MUST |
| 3 | **changed** — files, commands, resources. Facts, not adjectives | MUST |
| 4 | **evidence** — test output, measurements, quotations with locations | MUST |
| 5 | **actions** — numbered, owner-attributed, independently actionable | MUST when non-empty |
| 6 | **not checked** — paths not executed, cases not covered, assumptions unverified | MUST |
| 7 | **confidence** — from a fixed scale, plus what would change the verdict | SHOULD |
| 8 | **where** — paths, IDs, branches. The re-entry points | MUST |

- **Budget**: ~30 lines for a `quick` tier, two screens for `work`. Over budget, shorten slots 2 and 3;
  slot 4 and slot 6 are never cut, they *move* to the session record in
  `agent-memory/advisors/sessions/`, cited by path from slot 8. Need it before the close? Write the
  record early and append; do not invent a directory.
- **Bad outcome**: lead with what is unknown, and do not perform effort. On success, keep the
  effort summary brief.
- **Numbers may be tabulated**: ≥3 rows sharing the same numeric fields inside slot 4 may be one
  markdown table, one per report.

**Slot 4 also records *how* a claim was established.** Nothing enforces these three; you do:

1. **An absence needs a control probe.** "Zero mentions", "no divergence" carries beside it the same
   instrument run on a case known to be non-zero. Without it, write `unmeasured`, never zero.
2. **A relayed fact carries its source, and is re-derived before it acts.** Another agent's prose, or
   your own earlier message, is not a measurement: render `relayed ← <source>`.
3. **Quote fidelity is not finding correctness.** Quotes that match their `file:line` do not verify
   the conclusion built on them. Never report the one as the other.

## List rendering (fan-out / batch ops)

One pattern per block.

**Pattern B (default)** — count, em-dash, items separated by `·`, same recipient grouped:

```
▍ **mention →**   2 — 🔷 architect (P1, api) · ⚖️ chair (P2, funding)
▍ **resolved**    4 — 🔷 architect ×3 (api-v2 P1, spec-054, sync FYI) · ⚡ growth (copy P2)
```

**Pattern C** — when items average > 40 chars, exceed 5 per category, or the line would pass ~120
chars: a count row, then one `›` line per item aligned under the value column.

```
▍ **resolved**    8 cleared
▍                 › 🔷 architect · api-v2 (P1, refs decision)
```

**Pattern D** — numbered 1..N, only when the order itself matters (pipeline steps, audit findings).

Repeating the key on every item (Pattern A) is acceptable only for ≤3 items per category.

## Per-skill instantiation

| Skill | Header | Required keys |
|---|---|---|
| *(default — any run not listed)* | `{persona-emoji} {advisor} · report · {date}` | the eight slots of §Report slots |
| `/conclave:done` | `… · session-end · …` | `committed`, `filed`, `updated`, `changed`, `recorded`, `mention →`/`dispatched` (if any), `infra` (if NOT clean), `reflexion`, `next →`, `Concepts` |
| `/conclave:forge` hire | `🔨 forge · hire · {date}` | `created`, `model-version`, `personality`, `briefing-seeded`, `next →` |
| `/conclave:forge` evolve | `🔨 forge · evolve · {date}` | `target`, `aspect`, `changed`, `audit`, `next →` |
| `/conclave:forge` audit | `🔨 forge · audit · {date}` | `scanned`, `findings` (with severity), `resolved`, `pending`, `next →` |
| advisor `fan-out` | `… · fan-out · …` | `filed`, `mention →`, `resolved` (Pattern B), `dispatched`, `defect`, `inbox` (each if any), `next →` |

`start`, `processing`, `handoff`, `retro` and `triage` carry their own block in their command file.

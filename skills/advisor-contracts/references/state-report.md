---
type: contract
appliers: [all advisors]
name: state-report
schema_version: 1.1
stages: [clarify, deliver]
tiers: [quick, work]
task_types: [advisory, research, review]
binding: required
last_reviewed: "2026-09-19"
---

# State Report Contract — the inventory surface

> **Purpose**: governs the surface an advisor produces when the operator asks a *state question*
> ("what is going on", "where are we", "что происходит") across specs, tasks, queues, CI, or any
> subset. `output-formatting.md` governs the *session summary* (an exception surface: silence on
> success). This file governs the *state report* (an inventory surface: successes are load-bearing
> information). The two are injected together; this header is the scope boundary. Origin: spec 115.

## The surface class test

A render is a state report iff it answers a question about **the system's state**, not about **the
run that produced it**. Its verdict token (`done` etc., output-discipline R1) describes the run;
nothing in the report's *content* is that token, because the system is never "done". When in doubt:
if "9 specs done" is signal rather than noise, you are on this surface.

## Shape — two layers, one answer

1. **Glance layer** — one ▍-block, ≤ 12 content lines, readable without scrolling.
2. **Work layer** — full detail below, one `##`-section per glance row, same names, same order, so
   the glance block is the table of contents. Completeness lives here, never in follow-up questions.
3. **Proof layer** — inside each work section: the file path or command that regenerates every
   number, so any count can be checked in one hop.

## Rules

### 1. The voice is always named

Line 1 of the glance block is the speaker anchor: persona emoji + advisor id + surface name +
date. An advisor speaking in role never emits an unattributed conclusion: advisor-voiced blocks
carry the ▍ gutter and open with the anchor; prose outside ▍-blocks is working narration, not a
finding.

### 2. Slot order — by what the reader must do

Fixed order and names every run, so a repeat reader can diff against memory:

| # | Slot | Carries |
|---|---|---|
| 0 | **состояние** | one counted-noun summary line, same categories in the same order every time, zeros included |
| 1 | ✗ **блокер** | what is blocked right now, with its cause and its known remedy |
| 2 | ⚠ **за вами** | decisions only the operator can make |
| 3 | ⚠ **стоит** | queues that have not moved — the staleness slot |
| 4 | **движется / чисто** | in-flight work, then explicit positive claims |
| 5 | **next →** | actions, owner-attributable, no line numbers |

Uncertainty ranks *above* known-bad within a slot: "we cannot tell" is more urgent than "we know
it is degraded". ≤ 4 deviation clusters total; group further findings, do not flatten them.
**What counts as a deviation is rule 7b** — check the set before grouping it.

### 3. Success is stated, never implied

Every clean section ends in a positive claim in words. On this surface an omitted row is NOT a
green signal (that rule is `output-formatting.md` §1 and stops at the session summary). Zeros render.

### 4. No bare identifiers — the referent travels with the pointer

`#142`, `spec 109`, a slug, a SHA are pointers, not messages. Every identifier carries an inline
gloss in the same cell, e.g. `104 (конституция: запустить пилот)`. The unit is the *screen*, not
the document, so the gloss repeats per block. Any glyph outside the functional four is an
identifier too and gets a word beside it. No exception for expert readers.

### 5. Every count carries its scope noun and its one-hop path

Not "0/237" but "0 из 237 фидбек-записей resolved", with the work section naming the file or
command that reproduces the number. A compressed summary must preserve the categories the reader
decides on (e.g. never fold "replace" into add+destroy).

### 6. Absence is not zero

A measured zero renders `0`. An instrument that never ran renders `—` plus a mandatory reason in
words: `триаж — не шёл ни разу (last-triage пуст)`. The two must never render alike, and `—` with
no reason is a violation. (The web dashboard renders this as `◌ unknown` per
`display-contract-liveness.md` §3.1; the terminal uses `—` because U+25CC renders unreliably.)

### 7. Staleness has a grammar

Every queue gets two thresholds (warn / error) computed from its last **movement**, never its
last read. Age renders beside the verdict as evidence: `стоит · медиана 35д`. "Stale" (aged past
threshold) and "absent" (rule 6) are different states and render differently.
**Age renders as words, and only as words**; it may not take the glyph (rule 7a).

### 7a. Two axes, one glyph column

A slot is judged on two independent axes that must not share a carrier:

| Axis | Asks | Carrier |
|---|---|---|
| **content** | is what we measured a problem? | the glyph ⚠ / ✗, and slot placement |
| **freshness** | can this reading be trusted? (rule 7) | words in the value cell, never the glyph |

Collapsing them inverts the surface silently: a clean `0 p0-блокеров` wears ✗ because its
snapshot is old, while a bad count from a recently written file wears nothing.

1. **`Absent` is always a deviation and keeps ⚠.** An instrument that never ran is a fact about
   the system, not about the reading's age.
2. **A stale reading loses the glyph and gains a words suffix**: `· снимку 19ч`,
   `· очередь не двигалась 12д`.
3. **The glyph otherwise carries content severity.** `SectionResult` has
   `severity: "ok" | "warn" | "error" | None`, default `None`. A section builder sets it only where
   it has a defensible threshold (`ветки`: a branch requiring action is a deviation; `p0`: zero
   blockers is `ok`). `None` renders no glyph, the honest state for a slot nobody has judged.

### 7b. Rule 2's budget counts deviations, not stale reads

The deviation set is `Absent` ∪ content-bad. **Staleness is evidence attached to a row, never a
cluster of its own**: sources that are all a day old are not new findings. **Before grouping to fit
the budget, check what the budget is counting**; grouping a miscounted set is wrong in a new way.

### 8. The glance layer carries no coordinates

No file:line, command strings or byte counts in the glance block. A filename may appear as a noun
(`hot.py`); a line number may not (`hot.py:6,45` is work-layer material). The glance row states
the claim; the work section under the same name carries the coordinate. This keeps the 12-line
promise, and in layer 1 the gloss wins over the citation.

### 9. Work layer grammar

- Tables are **permitted** here for ≥ 3 items sharing the same fields (specs, issues, queues), a
  deliberate carve-out from the session-summary anti-pattern. Key-value ▍-rows are for
  heterogeneous one-off facts.
- A fact never lives inside a prose paragraph. Prose appears only in "reason" cells, wrapped
  ≤ 72 columns.
- Bold marks at most one fact per section (anchor keys aside).
- A fixed **ruled out** slot lists hypotheses investigated and falsified during the survey, one
  line each, so no retraction is silently dropped.
- **not checked** (output-formatting slot 6) transfers to this surface unchanged: sources not
  consulted are listed, because an incomplete answer that looks complete is the worst failure.

### 10. Language is systematic, not mixed

Keys and prose are in the operator's language (instance configuration). Identifiers, registry
status literals and proper names stay in their original form (`PR`, `done`, `live lane`). The
split is by token class, never a per-row mix.

### 11. One model, three printers

The state projection (counts, statuses, ages and their sources) is one canonical model. This
terminal render, the spec-102 dashboard and `engine status` (GH#57) are printers over it. A
printer's formatting need never bends the model; a display requirement that needs a missing field
specifies the field and hands it to the read-model owner, after checking the field actually exists
(GH#142).

## Reference render (instance-language example)

```
▍ 🎨 **kosmos-cxo · состояние · 31.08**
▍ 1 блокер · 3 решения за вами · 3 очереди стоят · 9 спек готово
▍
▍ ✗ **блокер**   PR #150 (починка hot.md) красный 9 дней — фраза из чартера
▍                в докстринге триггерит анти-утечку · лечение: переписать 2 строки
▍ ⚠ **за вами**  решения: 104 (конституция: запустить пилот) ·
▍                109 (имя для executors) · 113 (чем заменить engine publish)
▍ ⚠ **стоит**    фидбек: 0 из 237 записей resolved · триаж — не шёл ни разу
▍                хендофы: 13 открыто, архив пуст · issues: 67 из 99 старше месяца
▍ **движется**   4 спеки в работе · ⚠ 110 КБ спек-работы не в коммитах DATA
▍ **чисто**      9 спек готово · CI live-линия зелёная
▍ **next →**     переписать 2 строки в hot.py · закоммитить DATA · триаж
```

Work layer follows as `## блокер`, `## за вами`, `## стоит`, `## движется / чисто` (same order),
then `## ruled out` and `## not checked`. A section opens with the claim in words, gives its table,
and closes with `→ пруф: <file or command>`.

## What carries over, what does not

| From | Carries over | Does not |
|---|---|---|
| `output-formatting.md` | ▍-gutter + bold keys · functional glyph set (⚠ ✗ ▍ →) · persona emoji as identity anchors · severity source-of-truth (⚠/✗ only from a real signal) · slot 6 not-checked · `next →` | §1 silence-on-success · zero-rows anti-pattern · the 8-slot task-report skeleton (built for a reviewer verifying one run; this reader asks "what needs me") |
| `output-discipline.md` | R1 (the report is the run's one terminal object) · R7 interrupts · R8 typed questions | R3 does not apply to the report body — a state report is conclusions by design |
| `display-contract-liveness.md` | absence-vs-zero as a semantic primitive · degrade-never-lie · per-source freshness | the `◌` glyph (web-only render) · process-liveness states (that contract governs the process axis; this one governs artifacts and queues — a report mixing both cites each contract for its own axis) |

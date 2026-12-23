---
protocol: audit
version: 1.0.0
description: |
  Detects drift across the agent model. Read-only by default. --fix delegates to Evolve.
  Also runs as sub-call from Evolve Stage 7.
stages: [verify]
tiers: [work]
task_types: [advisory]
binding: required
last_reviewed: "2026-08-12"
---

# Audit protocol

## Modes
- `read-only` (default): prints findings.
- `--fix`: groups findings and delegates to Evolve with computed args.

## Categories

This table says what each audit is for and how severe its findings are. It is written by hand and may lag; the Run loop may not.

| # | Category | Script | Severity |
|---|----------|--------|----------|
| 1 | Version alignment | `engine audit versions` | WARN (MINOR gap) / CRIT (MAJOR) |
| 2 | Phantom skills | `engine audit phantom-skills` | WARN |
| 3 | Bloat | `engine audit bloat` | WARN / CRIT (>2× cap) |
| 4 | Missing required sections | inline grep | WARN |
| 5 | Registry consistency | `engine audit registry-consistency` | CRIT |
| 6 | Overlay health | `engine audit overlays` | WARN / INFO |
| 7 | Contract integrity | inline | INFO |
| 8 | Config safety | `engine audit agent-configs` | CRIT (secret/injection) / WARN (--no-verify, --force) |
| 9 | Skill stocktake | `engine skill stocktake` | INFO (Improve/Retire/Merge verdicts) — advisory only |
| 10 | Skills/plugins sprawl | `engine audit skills` → `protocols/audit-skills.md` | INFO (S1-S10 defect categories, advisory) |
| 11 | Scope collision (spec 089) | `engine audit scope-collision` | CRIT (overlapping `owns:` across agents) |
| 12 | Phantom-skill pre-gate (spec 089) | `engine audit phantom-skills` (BLOCKING — mirrors hire.md G1) | CRIT (blocks register/promote) |
| 13 | Judge incentive + calibration floor (spec 089) | inline grep + `current.yaml` read | WARN (D19 phrase missing) / **CRIT** (calibration absent/stale/below-floor, D32) |
| 14 | Identity parity | `engine audit identity-parity` | CRIT (the two `description` copies disagree, or one is empty) |
| 15 | Advisor labels | `engine audit advisor-labels` | WARN (a roster advisor with no `advisor:<id>` label, or a label naming nobody in the roster) |

## Run

```
for name in $(engine audit --list); do
  engine audit "$name"
done
```

The set is derived, never listed (#302); a test fails if this loop and the CLI registry disagree. Aggregate findings by (category, severity, target).

## Fix-mode delegation

`--fix` is protocol-level, not a CLI flag (`engine audit <name>` has none): Audit delegates the categorized findings to `evolve`.

| Category | Delegation |
|----------|-----------|
| version_alignment | `evolve(target=<advisor>, aspects=[<missing>])` |
| phantom_skills | `evolve(target=<advisor>, aspect=toolbox, action=remove-skill)` |
| bloat | `evolve(target=<advisor>, aspects=[identity,responsibilities], action=thin-refactor)` |
| overlay_drift | `evolve(target=<advisor>, aspect=contract-overlays, action=update-overlay)` |
| registry | `python -m engine register advisor --rebuild` |

**ARCHITECTURE.md maintenance hook** — when one of these architectural categories triggers a fix (evolve is delegated), the same prompt as `protocols/evolve.md` Stage 6 fires: review `ARCHITECTURE.md` §A/§B/§C for impact, or annotate `architecture-impact: none — <rationale>` in the propagation commit. Mechanical staleness is covered by `engine audit architecture-doc`; this gate covers conceptual currency.

## Missing required sections (Category 4)

Each advisor needs a `forge:` frontmatter block with 3 fields, and body sections `## Identity`, `## Scope`, `## Contract Overrides`.

## Cat 11 — Scope collision (spec 089, D8/R6) — CRIT

Two distinct agents must never claim the same `owns:` artifact. Run:

```bash
python -m engine audit scope-collision
# exit 0 = OK · exit 3 = collision(s) found (CRIT) · exit 1 = error (no agents dir)
```

Read-only. On a collision, file a drift entry and delegate to `evolve` to re-scope one agent's `owns:` (the role-bounded one keeps it; the overlapping one drops it or is rejected at hire).

## Cat 12 — Phantom-skill pre-gate (spec 089) — CRIT, BLOCKING

The `engine audit phantom-skills` check that `hire.md` G1 runs, enforced post-hoc as **blocking** (unlike advisory Cat 2). Any agent whose Toolbox lists a skill that `engine skill verify` calls `PHANTOM` → **block register/promote** until fixed. A `BUILTIN` skill (declared in `references/harness-builtins.md`) is not a phantom and does not block (#168).

## Cat 13 — Judge incentive + calibration floor (spec 089, D19/D32)

Two sub-checks on the `exec-themis-judge.md` / `exec-socra-critic.md` / `exec-metron-rank.md` agent-defs (keyed by filename; no `role:` frontmatter field exists in exec-*.md):

**13a — D19 incentive phrase (WARN).** The judge agent-def MUST carry the verbatim D19 phrase. Missing → WARN + delegate to `evolve` to inject it (hire.md §3a.7).

```bash
grep -qF "Rigorous rejection is the path of least resistance" .claude/agents/exec-themis-judge.md \
  || echo "Cat13a WARN: D19 incentive phrase absent from judge agent-def"
```

**13b — calibration floor (CRIT, D32).** Each of `exec-themis-judge` / `exec-socra-critic` / `exec-metron-rank` MUST have its `current.yaml` under `.conclave/agent-memory/executors/` — `themis-judge/calibration/current.yaml` (judge), `socra-critic/calibration/current.yaml` (critic), `metron-rank/calibration/current.yaml` (ranker) — with **all three** true:

- `threshold_met: true` (FPR ≤0.10, FNR ≤0.15, ECE ≤0.15, κ ≥0.60 — themis floors)
- `run_at` within 30 days
- `agent_model_version` matches the agent's current `forge:` model-version

Otherwise **block register/promote/dispatch** (`advisory` permits dispatch-with-note but blocks promotion). Absent / stale (>30d) / version-mismatch → verdicts become `inconclusive` + `calibration_note`, no promotion, no gating role. There is no automated pre-P6 guard; this check runs only in `forge evolve` Stage 7.

## Quality loop
Before emitting findings, apply `contracts/quality-loop.md`. Report skipped items with reason.

## Drift rules for spec 051 memory layout

| Check | Severity |
|-------|----------|
| `.claude/skills/team.<a>/memory/BRIEFING.md` exists | ERROR |
| `.claude/skills/team.<a>/memory/topics/{inbox,decisions,sessions}.md` exists | ERROR |
| `.claude/skills/team.<a>/memory/topics/*.md` exists (legacy) | ERROR |
| `memory/personality.md` contains facts also in `.ai/product.md`/`progress.md` | WARN (grep-based) |
| Mention in `.ai/agent-memory/advisors/mentions/<a>/open/` older than 14 days | WARN (frontmatter.created) |
| Mention `ref_session` points to non-existent session file | ERROR |
| Session `decisions` list references non-existent decision slug | ERROR |
| Same mention id in both `open/` and `archive/` | ERROR |

## How to run

See § Run above; the loop is written only there.

## Risk Register

Open risks across the agent system live in `.ai/agent-memory/advisors/risk-register.md` (frontmatter `updated: YYYY-MM-DD`), one table: `| ID | Risk | Likelihood | Impact | Owner | Mitigation | Status |`. A risk may carry an `audit_trigger:` in Mitigation (e.g. run after each agent-teams plugin version bump; voice-schema risk: run forge audit after each forge evolve session that touches the voice schema).

### Audit phase

In each `audit.md` run, Quorum: reads the register; asks each `active` risk's owner advisor "Status changed?" (manual gate); appends new risks surfaced by the audit; marks mitigated ones `mitigated` (never deleted).

## Drift Prediction

- **Predict**: per advisor, list the 3 most likely drift modes, each with likelihood, a past example and an early signal.
- **Prepare**: define a behavioral test with a threshold for each (e.g. last 5 PR-feedback sessions; ≥3 cases of unrequested abstraction = drift confirmed).
- **Validate**: run the tests during audit; above threshold, file a drift entry and dispatch Kai for a `/conclave:forge evolve` adjustment.

### Audit cadence

- Quick audit: every 5th `/conclave:done` — quick risk review
- Full audit: monthly — full predict-prepare-validate cycle for all advisors
- Triggered audit: on founder report of drift symptom

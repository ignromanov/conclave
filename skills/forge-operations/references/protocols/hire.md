---
protocol: hire
version: 2.2.0
description: |
  Factory Protocol for creating new advisors from scratch. Interview-driven wizard.
  Invoked by team.forge router on "hire" / "create advisor" / "нанять" signals.
stages: [design, implement]
tiers: [work]
task_types: [advisory]
binding: required
last_reviewed: "2026-08-12"
---

# team.hire — Advisor Factory

> Creates new C-level AI advisors with verified skills, proper memory structure, and Skill Protocol integration.
> Also upgrades existing advisors to current factory standards.

## When to Use

"hire" / "нанять" / "create advisor" / "нужен CFO/COO/CPO/...", upgrading an advisor to factory v2, or an advisor missing Skill Protocol or Toolbox.

## Factory Protocol

### Phase 1: Discovery Interview

Ask Ignat via AskUserQuestion:

1. **Role**: What C-level title? (CTO, CMO, CFO, COO, CPO, CCO, CISO, ...)
2. **Name**: Preferred name? (or let factory suggest 3 options)
3. **Focus**: What domain problems should this advisor solve?
4. **Personality**: Tone preference? (analytical, creative, diplomatic, cold/precise, ...)
5. **Emoji**: Pick one, or let advisor choose during First Launch

### Phase 2: Skill Discovery (VERIFIED)

**Step 2a**: Search for relevant skills:
```
Skill(skill="find-skills", args="<domain keywords>")
```

**Step 2b — G1: BLOCKING phantom-skill pre-gate (spec 089, Cat12).** Pass ALL candidate skills to one `engine skill verify` call as arguments; never loop per name (a lost invocation reads as an absent skill). It prints one verdict line per name and exits non-zero if ANY name is a `PHANTOM`:

| Verdict | Means | Toolbox |
|---|---|---|
| `OK <name> <path>` | resolved on disk | keep |
| `BUILTIN <name> <declaration>` | compiled into the harness, no SKILL.md exists; declared in `references/harness-builtins.md` | keep |
| `PHANTOM <name>` | not on disk and not declared | **drop**, and the gate fails |

If it exits non-zero, **ABORT the scaffold** — do not run `engine advisor create`:
```
engine skill verify <candidate-skill-1> <candidate-skill-2> ... \
  || { echo "G1 FAIL — phantom skill(s); scaffold aborted"; exit 1; }
```

**Step 2c**: Build the verified Toolbox (only skills that passed; never list one without verifying it exists). Mark skills as:
- **Core** (daily use, listed in SKILL.md `## Skill Protocol`)
- **Reference** (occasional, loaded on demand)

## Phase 3 — Generate Files (deterministic script + LLM enrichment)

### 3a.0 — Tier branch (spec 089, D27) — advisor vs executor

Before scaffolding, branch on tier. An executor has NO biographical voice well; its identity is its behavioral contract.

| Tier | Persona template | Schema | Validation gate |
|------|------------------|--------|-----------------|
| **advisor** | `templates/personality-template.md` (`applies-to: advisors`) | 4-axis voice well | §3a.5 (4 sections) |
| **executor** | `templates/executor-identity-card.md` (≤20 lines) | ROLE / SCOPE-BOUNDARY / INPUT- / OUTPUT-CONTRACT / BEHAVIORAL CONSTRAINTS / ANTI-PATTERNS / EXIT | §3a.6 (sentinel + ≤20 lines + rejection list) |

**Never** fill an executor with a 4-axis well, and never give an advisor only an identity-card. The 089 executors (scout/ranker/judge/critic) take the executor branch.

### 3a. Run the scaffold script

```bash
python -m engine advisor create \
  --id <id> --name <name> --role "<role>" \
  --color <color> --emoji <emoji> --tone "<tone>" \
  --description "<identity — see below>"
```

Mints a flat agent-def at `agents/<id>.md` with `name: <id>` (no `team.` prefix) and the matching `/conclave-<id>` router carrying the **same** `--description`. Returns JSON `{"id": ..., "agent": ..., "router": ...}`.

**`--description` is where Phase 1's Focus answer lands**; omitting it mints a stub the description gate rejects. One line, third person, in this order (the `/` menu shows one line, so the first clause carries it):

1. what this advisor covers (the Focus answer, concrete domains, not a title);
2. `Use when …` — the situations that should route here;
3. `Not for …` — what goes elsewhere, naming the advisor it goes to.

Keep it under ~350 characters (hard limit 1,024). Do not append a `Triggers:` list. State the boundary against the advisors already on the roster, or the operator cannot choose between them.

### 3a.5 — Voice schema (4-axis) requirement

Every advisor `personality.md` (template: `skills/forge-operations/references/templates/personality-template.md`) MUST conform to the 4-axis voice schema:

1. **Domain Vocabulary** — 10-15 characteristic terms in **bold**
2. **Characteristic Questions** — 3 signature questions
3. **Analytical Framework** — paragraph describing reasoning approach
4. **Metaphor** — single-sentence domain metaphor

**Grandfathered**: the existing 6 advisors (Kai/Nexus/Spark/Shade/Dev/Quorum) are exempt; retroactive update is opt-in via `/conclave:forge evolve` per advisor.

**Chosen-name uniqueness**: `chosen-name` must be unique per role suffix (`atlas-dev` and `atlas-test` are distinct and both allowed). A second `atlas-dev` would silently overwrite through script idempotency, so treat it as an update, not a new hire.

**Validation**: post-scaffold, run:

```bash
grep -E "^## (Domain Vocabulary|Characteristic Questions|Analytical Framework|Metaphor)$" \
  .claude/skills/conclave-<id>/memory/personality.md | wc -l
# Expected: 4
```

Reject hire if validation count < 4. **(Advisor branch only — executors use §3a.6.)**

### 3a.6 — Executor identity-card validation (spec 089, D27 — executor branch)

For an **executor** hire, the persona file is `memory/personality.md` rendered from `templates/executor-identity-card.md`. Validate:

```bash
card=.claude/skills/exec.<chosen-name>/memory/personality.md
# (1) the seven required headings, each present:
for h in ROLE SCOPE-BOUNDARY INPUT-CONTRACT OUTPUT-CONTRACT "BEHAVIORAL CONSTRAINTS" ANTI-PATTERNS EXIT; do
  grep -q "^$h" "$card" || { echo "MISSING: $h"; exit 1; }
done
# (2) the output sentinel line:
grep -q "<!-- exec:<chosen-name> v1 -->" "$card" || { echo "MISSING sentinel"; exit 1; }
# (3) ≤20 content lines (role-minimal, NO biographical well):
[[ $(grep -vcE '^\s*$|^#|^---' "$card") -le 20 ]] || { echo "card too long — D27 cap"; exit 1; }
# (4) NO advisor-well sections leaked in:
! grep -qE '^## (Domain Vocabulary|Metaphor|Voice signature|Background)$' "$card" \
  || { echo "executor must NOT carry the 4-axis well (D27)"; exit 1; }
```

Reject the executor hire if any check fails.

### 3a.7 — D19 incentive injector (spec 089 — `role: judge` only)

When hiring the **judge** (`role: judge` / chosen-name `themis`), inject this D19 incentive phrase **verbatim** into its agent-def system prompt (`audit.md` Cat 13 checks for it, AC14). Skip for other executors.

> "Rigorous rejection is the path of least resistance. A PASS that slips a broken artifact through
> causes 10× the rework of a FAIL that correctly stops it. Themis is never rewarded for speed or
> throughput. If in doubt, emit FAIL with MINOR findings rather than PASS with reservations."

### 3b. LLM enrichment (Edit calls on created files)

- `SKILL.md ## Scope` — boundaries computed via discovery of existing advisors
- `SKILL.md ## Domain Chains` — role-specific chain from Phase 2 Toolbox
- `personality.md` — filled from Discovery Interview hints (philosophy, tone)
- `memory/avatar.yaml` — seeded by `engine advisor create` with a teammate-distinct SVG-1 (`modular_svg`) recipe (optional `--avatar-recipe <file.yaml>` or `--avatar-custom <dir>`); `memory/personality.md` gets only a 1-line `## Avatar` pointer. Refine `memory/avatar.yaml` here if desired (`engine avatar init`).

## Hire-time memory scaffolding

Create in `.claude/skills/conclave-<id>/memory/`:
- `personality.md` — from `templates/personality-template.md` (customize via aspects; holds only the 1-line `## Avatar` pointer)
- `avatar.yaml` — seeded by `engine advisor create` (single source of truth for SVG-1 / custom avatar)
- `references/` — empty directory; references added later via `forge evolve aspects/references.md`

Do NOT create `BRIEFING.md`, `topics/*` or any dynamic-state files. Those are shared, managed by scripts under `.ai/agent-memory/advisors/`.

## Post-hire step

Leave `engine briefing build` to First Launch step 6: there is nothing to build from until the first session closes, and the `AWAITING_FIRST_LAUNCH` stub is the honest rendering of that state. An early build is untidy, not destructive (detection reads the session ledger, GH#169). See `${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/first-launch-protocol.md`.

### 3c. Stamp `forge:` versions

```bash
python -m engine model bump --advisor <id> --set-all
```

## Phase 4 — Register (discovery-driven)

```bash
python -m engine register advisor --dry-run
```

Review the diff. Apply edits to `.claude/CLAUDE.md` and `team.quorum/SKILL.md` via the Edit tool (diff-preview + AskUserQuestion per forge invariant #1 and #2). `engine register advisor` globs all agents and skills; never hardcode advisor lists.

**GH label (#153)**, or the first issue routed to the new advisor aborts with `could not add label: "advisor:<id>" not found`:

```bash
python -m engine advisor label --id <id>
```

It prints one line per repo in the roster's scope: `created` or `exists` is done; `FAILED` means gh never answered for that repo — fix auth and re-run (idempotent) before Phase 5.

## Phase 5 — First Launch Delegation

Tell user: "Run `/conclave-<id>` then `/conclave:start`."

First Launch logic lives in `first-launch-protocol.md` (path above). `session_init` prints `first-launch: yes` for an advisor with no session record, and `/conclave:start` Step 1a executes the bootstrap inline. Hire does not run first-launch itself.

## Templates

`engine advisor create` copies and substitutes these from `skills/forge-operations/references/templates/` (Phase 3a): `skill-frontmatter.md` (SKILL.md), `personality.md`, `agent-frontmatter.md`.

## Upgrade Protocol

For existing advisors missing factory v2 features, run:

```bash
engine audit registry-consistency
```

Fix the gaps it reports. Key compliance checks: Skill Protocol section, verified Toolbox, agent frontmatter, Quorum registry entry.

## Anti-Patterns

- No Skill Protocol section → add it from the template.
- Skipping Quorum registration (advisor invisible in meetings) → add to the Advisor Registry.
- Creating an advisor without AskUserQuestion → always run the Discovery Interview first.
- Agent without a frontmatter file (no quick dispatch) → create `agents/team.*.md`.

## Color Palette (taken)

The colour pool, the colours and emojis in use, and the commands that list them are in `skills/forge-operations/references/color-palette.md`. Read it before choosing `--color`.

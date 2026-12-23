---
protocol: compose-roster
version: 1.0.0
description: |
  Facilitation protocol for deriving a fit-for-domain advisor roster from a foreign
  project-context. Forge reasons about what advisory roles a product *needs* and emits a
  justified role-manifest (≥3 roles, each with a project-context-cited rationale). The
  operator approves the manifest; per-role creation then runs via hire.md.
  Invoked by the team.forge router on "compose roster" / "bootstrap a team for <project>" /
  "which advisors does <project> need" signals.
related:
  - hire.md          # downstream: creates one advisor per approved manifest role
  - audit.md         # drift detection over the resulting roster
stages: [design]
tiers: [work]
task_types: [advisory]
binding: required
last_reviewed: "2026-08-12"
---

# team.forge — Compose Roster

> Turns a foreign `project-context.md` + `constitution.md` into a **role-manifest**: the advisors a domain needs, each justified from the context. It answers **which** roles; `hire.md` answers **how** to build one.

## When to Use

- Standing up an advisory team for a **new instance** (a project the engine has not staffed yet).
- The operator says "compose a roster for <project>", "which advisors does <project> need", or "bootstrap a team from this project-context".
- NOT for adding a single advisor to an existing roster — that is a direct `hire.md` call.
- NOT for composing deontic norms within hired roles — that is the separate 091 layer.

## What this is (and is not)

This is role selection by Forge's reasoned judgment from the context, not a mechanical validator or a copied template roster. Its output is a `role-manifest.yaml` proposal; hiring happens per manifest row via `hire.md`. Forge proposes and composes the content; the operator **approves** and does not author it.

## Input

1. **`project-context.md`** — the instance's domain context (what it does, domain concepts, stack, constraints, audience). For a foreign target it is **Scout-distilled from the real repo**, operator-reviewed for accuracy only — never authored as advisor briefings.
2. **`constitution.md`** — the instance's shared principles (they transfer across domains when the value system is shared; every domain anchor is still new).

These two files are the **only** inputs. If the manifest cannot be re-derived from them alone, it fails the reproducibility check (Phase 4).

## Phase 1 — Reason about domain needs (facilitation, not validation)

Forge reads both inputs and reasons, in the open, about the work the product generates:

- **What work does THIS product generate that needs an advisor?**
- **Which concerns dominate?** Privacy? i18n/community? Client-side perf at scale? Domain correctness? Product/UX? Distribution?
- **Where is the risk concentrated?** A concern with high blast radius or recurring change earns a dedicated role; an incidental one folds into an adjacent role.

The role-set is genuinely open and need not match any prior roster. Do not re-skin a known team.

## Phase 2 — Derive the role-manifest (≥3 roles)

Produce `role-manifest.yaml` with **≥3 roles**:

```yaml
# role-manifest.yaml — Forge-composed proposal (operator-approved, not operator-authored)
project: <instance name>
derived_from:
  - project-context.md
  - constitution.md
roles:
  - id: <slug>                      # ^[a-z0-9-]+$ (engine advisor create contract)
    role: "<C-level / advisory title>"
    purpose: "<one line: what this advisor owns>"
    domain_anchors:                 # cited FROM project-context
      - "<concept> (project-context.md §<section>)"
    voice_cadence: "<template pack assignment — voice, not body>"
    rationale: |                    # THE PROOF ARTIFACT
      <2-4 sentences citing the project-context: what work/concern/risk justifies this role,
       and why it is a distinct seat rather than folded into another.>
  # … ≥2 more roles …
```

Rules:
- **`domain_anchors` must cite the project-context** (section or concept), never generic boilerplate.
- **`rationale`** must be falsifiable against the context, not aspirational.
- **`voice_cadence` is doc-only**; the personality well is filled at first launch, not here.
- No domain terms borrowed from another instance unless they genuinely appear in *this* context.

## Phase 3 — Operator approval gate (approval ≠ authoring)

Present the manifest (roles + rationales) to the operator via **AskUserQuestion** (Cardinal mandatory-approval). The operator approves / revises / rejects per role and does **not** write roles, anchors or rationale; if the operator dictates the roles, the proof is void.

- Approve → Phase 4.
- Revise → Forge re-derives the flagged rows from the context (not from operator-supplied content).
- Reject → stop; the context may be too thin to staff (surface what is missing).

## Phase 4 — Hand off to hire + verify

1. **Per approved role**, run `hire.md` Phase 3 onward: `engine advisor create` → `engine register advisor` → `python -m engine briefing build <id>`. Point the roster/`CONCLAVE_AI_ROOT` at the instance. An early briefing build does not skip First Launch, which reads the session ledger (GH#169).
2. **Zero-bleed check** — each advisor's first-session opening is judged on-domain with **zero foreign-instance bleed** by `exec.themis-judge` (a different run than the one that generated the openings).
3. **Reproducibility check** — re-run Phases 1–2 from `project-context.md` + `constitution.md` alone and confirm an **equivalent** role-manifest rationale.

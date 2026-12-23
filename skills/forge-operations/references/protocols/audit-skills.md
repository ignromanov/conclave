---
protocol: audit-skills
version: 1.0.0
description: |
  Inventories all installed Claude Code skills + plugins, clusters them by domain,
  detects dead/redundant/wrong-stack/duplicate clusters, and routes per-cluster
  decisions (quarantine | disable | uninstall) through AskUserQuestion gates.
  Reversible by default. Read-only without --apply.
inherits:
  - contracts/decision-framework.md
  - contracts/quality-loop.md
trigger:
  cadence: quarterly OR post-pivot OR after-major-release OR on-context-bloat
  signals:
    - '"audit skills" / "проверь скиллы" / "очисти плагины"'
    - skill-list line count > 250 (proxy for sprawl)
    - product roadmap pivot (e.g., dropped feature group)
    - new advisor created (may obsolete predecessors)
stages: [verify, implement]
tiers: [work]
task_types: [advisory]
binding: required
last_reviewed: "2026-08-12"
---

# audit-skills protocol

> Sister-protocol to `protocols/audit.md` (advisor model drift); this one audits external skill/plugin sprawl, which costs context tokens in every session and makes overlapping triggers compete.

## Categories of skill/plugin defect

| # | Category | Heuristic | Default action | Severity |
|---|----------|-----------|----------------|----------|
| **S1** | **Stale-task** | Skill tied to a completed/dropped spec | quarantine loose; disable plugin | WARN |
| **S2** | **Wrong-stack** | Targets tech the host project does NOT use | quarantine / uninstall | WARN |
| **S3** | **Duplicate-canon** | ≥2 skills with overlapping `description:` trigger keywords | keep 1 canonical, quarantine rest | INFO |
| **S4** | **Advisor-mimic** | Loose skill imitates a `team.*` advisor (`cto-advisor`, `c-level-advisor`) | quarantine — `/conclave-*` is canon | INFO |
| **S5** | **Orchestration-dupe** | Skill/plugin duplicates Quorum's role (cognitive-orchestration, agent-orchestration, conductor, full-stack-orchestration, team-collaboration) | disable plugin | INFO |
| **S6** | **Solo-mismatch** | Assumes a team-of-N workflow (agile/Scrum, standup automation, project-management) for a solo founder | disable plugin | INFO |
| **S7** | **Wrong-audience** | Skill for personas the operator is not (`interview-assist` for job-seekers, `claude-cost-optimization` for API-SDK builders) | disable plugin / quarantine | INFO |
| **S8** | **Sleeping plugin** | Installed, absent from `enabledPlugins` AND > 30 days unused | uninstall (frees marketplace) | INFO |
| **S9** | **Cold loose skill** | In `~/.claude/skills/` or `.ai/.claude/skills/` but not in transcripts for 30 days | flag for review (don't auto-remove) | INFO |
| **S10** | **Project-scoped duplicate** | Same plugin installed in both `project` AND `user` scope | uninstall project-scoped (keep user) | WARN |

## Discovery sources

```bash
ls ~/.claude/skills/ | grep -v "^_quarantine"      # user loose skills
ls .claude/skills/ | grep -v "^_quarantine"        # project loose skills
cat ~/.claude/plugins/installed_plugins.json | jq '.plugins | keys[]'   # installed plugins (with scope)
cat ~/.claude/settings.json | jq '.enabledPlugins | to_entries[] | "\(.value) \(.key)"'   # enabled vs installed
```

## Procedure

### Stage 1 — INVENTORY

```bash
engine audit skills --write
```
Output: `agent-memory/advisors/audits/YYYY-MM-DD-skills.md` with loose user and project skills, installed plugins (enabled/disabled, scope, marketplace) and suspected duplicates (SKILL.md description token-overlap > 60%). Plugin-bundled skills are visible only in the live session's skill list.

### Stage 2 — CLUSTER

Classify each candidate into S1-S10. For deep clusters (≥4 overlapping skills or ≥10 plugins) ALWAYS dispatch a `general-purpose` agent with `run_in_background=true` (manual reading costs too much main context), and apply other approved batches meanwhile. Its task: read SKILL.md / plugin.json for each; compare scope, trigger keywords and unique value-add; recommend keep-1 canonical plus a quarantine list; report under 600 words.

### Stage 3 — PROPOSE

Build a matrix, rendered in the ▍-framed format (per `contracts/output-formatting.md`):

| Cluster | Members | Category | Recommendation | Reversibility |
|---------|---------|----------|----------------|---------------|
| <name> | a, b, c | S3 | keep `a`, quarantine `b, c` | `mv _quarantine` ↔ `mv back` |

### Stage 4 — APPROVE (AskUserQuestion gate)

**MANDATORY** — never silent-remove. Apply Question-shape from `team.start` Step 1b:
1. Prose context per cluster (what gets removed, why, blast radius)
2. AskUserQuestion: labels ≤ 5 words, options for *batch-approve* / *per-item* / *skip-cluster*

Three batch modes:
- **Conservative**: only quarantine loose skills (zero plugin changes)
- **Standard**: quarantine + disable plugins
- **Aggressive**: quarantine + disable + uninstall (S8)

### Stage 5 — APPLY

Per cluster, in order:

| Action | Mechanism | Reversibility |
|--------|-----------|---------------|
| Quarantine loose skill | `mv ~/.claude/skills/<x> ~/.claude/skills/_quarantine/YYYY-MM-DD/user-skills/` | `mv` back |
| Quarantine project skill | `mv .claude/skills/<x> .claude/skills/_quarantine/YYYY-MM-DD/project-skills/` | `mv` back |
| Disable plugin | Edit `~/.claude/settings.json` → `enabledPlugins.<name>: false` | edit `true` |
| Uninstall plugin | `claude plugin uninstall <name>@<marketplace>` (or via `/plugin` UI) | `claude plugin install ...` |
| Archive stale spec resume-prompt | `mv ops/specs/<n>/resume-prompt.md archive/YYYY-MM-DD-skills-audit/` | `mv` back |

**Known blocker**: editing `~/.claude/settings.json` may be hard-blocked by Claude Code's self-modification classifier. Do not work around it; instruct the user to do one of:
- Run `/plugin disable <name>` interactively, OR
- Add explicit `Bash(Edit ~/.claude/settings.json)` permission, OR
- Edit manually before the next session restart.

Document blocked actions in the audit log with `BLOCKED: needs manual confirmation`.

### Stage 6 — VERIFY

```bash
# Confirm quarantine moves
diff <(ls ~/.claude/skills/) <(ls ~/.claude/skills/_quarantine/YYYY-MM-DD/user-skills/)
# Confirm settings.json delta
git diff ~/.claude/settings.json  # if git-tracked, else jq before/after
```

Plugin disables reach the available-skill list only after a restart; confirm it shrank in the next session.

### Stage 7 — LOG

Write the report to `agent-memory/advisors/audits/YYYY-MM-DD-skills.md`: frontmatter `date`, `operator` (advisor or "ignat-direct"), `mode` (standard | aggressive | conservative); sections **Before** (loose user / project skill counts, enabled vs installed plugins), **Removed** (cluster → action → status), **Blocked** (needs manual intervention), **After** (inventory re-run after a restart).

### Stage 8 — COMMIT

Single commit per audit (spec 051 batch principle):
```
chore(skills-audit): YYYY-MM-DD — quarantine N loose, disable P plugins, uninstall Q
```

## Anti-patterns

| Pattern | Why bad |
|---------|---------|
| Auto-remove without AskUserQuestion gate | Violates Cardinal Rule #2 (mandatory approval) |
| Hard-delete loose skill (`rm -rf`) | Loses reversibility — always `mv` to `_quarantine/` |
| Uninstall plugin without checking dependents | Other skills may reference it (e.g. `plugin-dev:agent-development`) |
| Edit `enabledPlugins` for a plugin not in the map | Absence = de-facto disabled, no action needed |
| Quarantine `team.*` lifecycle skills | Forbidden — infrastructure (`LIFECYCLE_SKILLS` invariant in SKILL.md §Shared invariants) |
| Run without inventory snapshot | Can't roll back without the starting state |

## Decision boundaries

| Situation | Owner |
|-----------|-------|
| Quarterly audit cadence | team.forge (auto-trigger via cron-style reminder) |
| Mid-session "this skill conflicts with what I want" | team.quorum delegates to forge audit-skills |
| New advisor created — check for predecessor skills | Forge hire protocol invokes audit-skills as sub-call |
| Post-spec-archive — drop related skills | Spec close hook triggers audit-skills with `--spec <id>` filter |
| Operator on the fly: "remove that skill" | Direct quarantine, log retroactively in next audit |

## Operator overrides

- Bash scripting cluster (S3): keep ALL 3 (Ignat's preference beats the heuristic).
- Token/context optimizers (S3): canonical is `context-management`. Skill/agent creators (S3): replaced by `superpowers:writing-skills` + `plugin-dev`.

## See also

- `protocols/audit.md` — advisor-model drift audit
- `contracts/decision-framework.md` — AskUserQuestion patterns
- `agent-memory/advisors/audits/` — past audit reports

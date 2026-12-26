---
contract: github-issues-protocol
version: 1.3.0
appliers: [team.processing, team.done]
propagation: hire-template
stages: [clarify, design, implement, deliver]
tiers: [quick, work]
task_types: [dev, content, research, review, advisory]
binding: required
last_reviewed: "2026-12-26"
---

# GitHub Issues Protocol

GitHub Issues are the source of truth for tasks. `GH#N` = `${MAIN_REPO}` (public, code), `AI#N` =
`${AI_REPO}` (private, ops). Briefings and session records cite issues by number only.

```bash
# Per-instance values; an instance with a single repo has ai_repo null.
OWNER=$(python3 engine/scripts/lib/roster.py github.owner); MAIN_REPO=$(python3 engine/scripts/lib/roster.py github.main_repo); AI_REPO=$(python3 engine/scripts/lib/roster.py github.ai_repo)
```

## ⚠️ Always pass `-R <repo>`

Without `-R`, `gh` uses the current git remote, which in the main checkout is the **public** repo.
**Nothing enforces this**: no hook inspects it. You are the only thing standing between a private
task and a public repository. The same goes for `--limit`: without it every `gh` list stops at 30.

## When `gh` answers 403

A Claude Code cloud session closes GraphQL, so `gh issue`, `gh pr`, `gh label` and `gh project` are
refused there. REST works everywhere and names its repo in the path:

| Instead of | Run |
|---|---|
| `gh issue view <N>` | `gh api repos/<owner>/<repo>/issues/<N>` |
| `gh issue create` | `gh api repos/<owner>/<repo>/issues -f title=… -f body=… -f "labels[]=…"` |
| `gh issue comment <N>` | `gh api repos/<owner>/<repo>/issues/<N>/comments -f body=…` |
| `gh issue close <N>` | `gh api -X PATCH repos/<owner>/<repo>/issues/<N> -f state=closed` |
| `gh issue list`, `gh pr list` | `gh api "repos/<owner>/<repo>/issues?state=open&per_page=100" --paginate`; for PRs `/pulls`. `/issues` returns PRs too: drop rows with `.pull_request` |

The project board and `gh issue transfer` have no REST form: say that the step was not done.

## Which repo

Grantor reads it → helps → `${MAIN_REPO}`. Competitor reads it → hurts → `${AI_REPO}`.

| Type label | Repo |
|------------|------|
| `bug` · `feature` · `task` · `tech-debt` · `refactor` | `${MAIN_REPO}` |
| `security:hardening` · `security:audit` (high-level only) | `${MAIN_REPO}` |
| `strategy` · `content` · `grant` · `research` · `ops` · `agent-infra` · `meeting-action` · `documentation` (internal) | `${AI_REPO}` |

A mixed issue becomes two, one per repo, cross-referenced (`see AI#N` / `see GH#N`).

**Never in public issues**: auth-bypass techniques, API key patterns, exploit payloads, tolerance or
threshold values an attacker could tune against, internals of endpoints that move money or
credentials. The test: does publishing it shorten an attack? Vulnerabilities go to GitHub Security
Advisories only.

## Creating and changing issues

```bash
gh issue create -R ${OWNER}/<repo> --title "[area] Short imperative description" --body "…" \
  --label "<type>,<p0|p1|p2>,advisor:<id>" [--milestone "<exact title>"]
gh issue close <N> -R ${OWNER}/<repo> --comment "Done in session YYYY-MM-DD"
gh issue transfer <N> ${OWNER}/<correct-repo> -R ${OWNER}/<wrong-repo>   # filed in the wrong repo
```

- **Required labels: type + priority + advisor.** GH Actions maps them to the board fields.
- `p0` critical · `p1` must-have · `p2` nice-to-have.
- `advisor:<id>` and `area:*` are instance data: discover them (`ls .claude/agents/*.md`,
  `gh label list`), never hardcode. Pair `area:*` with a code-side type label.
- Milestones are instance data too; a catch-all `Backlog` with no due date always exists.

## Project board

Optional: skip this section when `github.board_number` is null. IDs are minted per project; resolve
them once.

```bash
gh project view ${PROJECT_NUM} --owner ${OWNER} --format json          # .id → PROJECT_ID
gh project field-list ${PROJECT_NUM} --owner ${OWNER} --format json     # field and option ids
gh project item-edit --project-id ${PROJECT_ID} --id <item> --field-id <field> --single-select-option-id <option>
gh project item-list ${PROJECT_NUM} --owner ${OWNER} --limit 100 --format json \
  | python3 engine/scripts/lifecycle/gh_board_query.py --mode missing-fields      # audit
```

Every item has all 5 fields set: **Status, Advisor, Priority, Type, Source Repo**. GitHub does not
enforce it. Type options: Dev · Strategy · Content · Grant · Agent-Infra · Meeting-Action · Research ·
Ops. Status: Backlog → Ready → In Progress (max 3) → Done; any → Blocked (with a comment) →
Ready. Never reverse Done: reopen the issue.

## In a session

| Moment | Action |
|-------|--------|
| Start | list your open issues in every repo, flag drift against the briefing |
| Pick up an issue | Status → In Progress |
| External blocker | Status → Blocked + comment |
| Prerequisite done | dependents Blocked → Ready |
| Done, complete | close the issue, Status → Done, archive the item |
| Done, partial | keep In Progress + progress comment |
| Done, always | issues you touched have all 5 fields; issues you created sit in the repo their type label requires — transfer the ones that do not |

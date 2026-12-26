---
description: >-
  Sets up the work once the task is known — loads the contracts it is held to, sizes it, binds it to
  an open GitHub issue, audits leftover branches, and hands off to the skill chain that fits. Use
  right after /conclave:start, as soon as the operator picks a task, before the first change.
---

!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/agent-data-policy.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/github-issues-protocol.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/session-lifecycle.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/decision-framework.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/quality-loop.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/advisor-anti-patterns.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/output-formatting.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/output-discipline.md`

# /conclave:processing — Work Setup

> **MANDATORY** before the first change of a session. `/conclave:start` Step 3 routes here; a quick
> question skips it.

If `question-shape.md` is not in context (compaction, direct invocation), read it from
`${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/` first. Read `.conclave/agent-memory/hot.md` once: what
other sessions are doing now. It is generated; never edit it directly. Read the instance's product and
constitution references too, unless they are already in context.

## 1. Mode and tier

| Mode | Signal | Action |
|------|--------|--------|
| Quick Answer | "what do you think?", opinion question | Answer directly; no type, tier or workflow. A decision made on the way is filed with `engine file decision` |
| Working Session | "let's work on X", task description | Steps 2-6 |
| Meeting | "team meeting", "let's discuss" | The instance's facilitator slot; if none was hired, say so and continue as a Working Session |
| Execution | "execute plan", plan.md exists | Unchecked tasks → superpowers:subagent-driven-development; all complete → `/conclave:done` |

If two modes, or two tiers, are equally plausible, do **not** pick silently: apply
`question-shape.md`, naming the signals you saw and the cost of a misroute.

| Tier | Signal | Consequence |
|------|--------|-------------|
| Quick | Under 30 minutes | Step 2 only, then the work. No spec, minimal review |
| Feature | 1-4 hours, clear scope | Steps 2-6. spec.md, standard review |
| Epic | Multi-session, worktree, epic scope | Steps 2-6 + a checkpoint plan. Full spec + plan.md, parallel agents |

If the request outgrows its tier later, ask; never re-route silently.

> **Meta-advisor carve-out:** an advisor in `META_ADVISORS` (check the set, never a literal id)
> follows `forge-operations` instead of domain tiers and has no project board. It **does** have an
> issue queue: Step 2 applies to it unchanged.

## 2. GitHub issue (all tiers)

```bash
ROOT="${CONCLAVE_ENGINE_ROOT:-${CLAUDE_PLUGIN_ROOT:+$CLAUDE_PLUGIN_ROOT/engine}}"
: "${ROOT:?no engine root — export CONCLAVE_ENGINE_ROOT (the engine/ dir) or CLAUDE_PLUGIN_ROOT}"
ADVISOR="<advisor>"
for REPO in $(PYTHONPATH="$ROOT/scripts" python3 -m engine lifecycle gh-repos); do
  for LABEL in "advisor:$ADVISOR" p0; do          # p0: every advisor's blockers
    echo "== $REPO $LABEL"
    gh api "repos/$REPO/issues?state=open&labels=$LABEL&per_page=100" --paginate \
      --jq '.[] | select(.pull_request | not) | "#\(.number) \(.title)"'
  done
  gh api "repos/$REPO/issues?state=open&labels=p1&sort=updated&per_page=100" \
    --jq "[.[] | select(.pull_request | not) | select([.labels[].name] | index(\"advisor:$ADVISOR\") | not)]
          | \"possibly mis-routed p1: \(length) open\", (.[:5][] | \"  #\(.number) \(.title[:72])\")"
done
```

- **The request maps to an open issue** → bind the session to it, cite AI#N / GH#N in every output, and
  set the project board status to `In Progress` if a board is configured
  (`github-issues-protocol.md` §Project board).
- **It does not** → proceed. If the work produces a new actionable task, recommend an issue at
  `/conclave:done`.
- The third query exists because an issue filed under someone else's label appears in no queue of
  yours. Render the count and those five titles, never the full list. If one is plainly your domain,
  name it and propose a relabel; do not silently adopt or relabel it.
- The briefing and GitHub disagree → GitHub is the truth. `/conclave:done` handles the cleanup.
- The p1 count covers one page: 100 means "at least 100". `gh-repos` exits
  1 when no repo is configured; never build the slug from raw roster keys.

## 3. Branch audit (Feature/Epic)

```bash
ROOT="${CONCLAVE_ENGINE_ROOT:-${CLAUDE_PLUGIN_ROOT:+$CLAUDE_PLUGIN_ROOT/engine}}"
: "${ROOT:?no engine root — export CONCLAVE_ENGINE_ROOT (the engine/ dir) or CLAUDE_PLUGIN_ROOT}"
git fetch --quiet --prune origin
PYTHONPATH="$ROOT/scripts" python3 -m engine status --branches
```

It joins every local branch with its PR, what landed after the merge, and its worktree, then lists the
DATA repo's uncommitted paths. The default branch, `main`, `master` and `develop` are never listed. Show the rows that need action as a compact table; a long list is the
finding, not a reason to skip it.

| Verdict | Meaning → do |
|---|---|
| `shipped` | The PR merged and nothing landed after it → offer the printed cleanup. `-D` is expected: `-d` refuses a squash-merged branch |
| `beyond_merge` | Commits landed **after** the merge → real work, keep it |
| `inspect` | A signal could not be measured → read the log, do not guess |
| `unproposed` | Unshipped work with no open PR → flag it with its age |
| `landed_elsewhere` | No patches of its own, idle for days → stale, offer the cleanup |
| `in_flight`, `fresh_start` | Live work → leave it |

`not measured` with exit 1 means GitHub or git did not answer: report the audit as not measured, never as clean. Delete
nothing without the operator's word.

## 4. Wiki context (Feature/Epic)

List the vault's areas with `ls "$(python3 engine/scripts/lib/roster.py knowledge.wiki_path)"` and
`/wiki:browse <area>` the one or two that match this advisor's responsibilities; two is the ceiling.
Skip the step when the task does not need domain knowledge, none matches, or it is already loaded.
`/wiki:query "topic"` serves a task-specific question.

## 5. Skill chain

| Task Type | Skill Chain |
|-----------|-------------|
| New feature | superpowers:brainstorming → superpowers:writing-plans |
| Bug fix | superpowers:systematic-debugging |
| Content | marketing-skills:product-marketing-context → marketing-skills:copywriting → marketing-skills:copy-editing |
| Grant | grant-proposal-assistant † |
| Code review | superpowers:requesting-code-review |
| Security | senior-security † |
| Meeting | the instance's facilitator slot, if one was hired — see the roster |
| Plan execution | superpowers:subagent-driven-development |

† user-level skill, shipped by no plugin and absent on a fresh install; `find-skills` is another.
The third-party chains are provenance, cited here and never `Skill()`-ed from engine code.

No matching skill → search with `find-skills`: installed → invoke; remote → recommend the install to
the user; none → work best-effort and log the gap in `/conclave:done`.

Resuming a handoff → load the skills its "Required Skills" section names as well.

Invoke the chain through the Skill tool and follow its protocol.

## 6. Tasks (Feature/Epic)

**MANDATORY**: create tasks for the session (TaskCreate). The last one is always "Run
/conclave:done completion checklist".

## Loop Discipline

- **Exit codes** of producer scripts: 0 cache-hit · 2 refreshed · 3 stale, refresh failed · 1 error.
- **Exit 3**: re-fetch with `--no-cache`; on a second 3, defer or escalate per the consumer's policy.
- **p0 blocking**: an `audit-finding` tagged `priority/p0` blocks the next mutation step. Resolve it,
  or pass `--ack-finding <id>`.

Full grammar: `${CLAUDE_PLUGIN_ROOT}/skills/forge-operations/references/loop-discipline.md`.

## Routing Result (carried into the terminal block, not rendered here)

Routing is a decision, so do not stream it mid-run (`output-discipline.md` R3). Report it in the run's
terminal ▍-block as slot 2 (`required / assumed`), with the reason when it is not obvious:

- **gh-bind** — AI#{N} + title, or `none`
- **mode** — Quick | Working | Meeting | Execution
- **type**, **tier**, **skills** — Working mode only

The operator has already picked the task, so do not ask them to confirm the route.

If a wrong route would waste the run, that is R7 case 1: ask with `AskUserQuestion` and end the run.

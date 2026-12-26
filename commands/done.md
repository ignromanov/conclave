---
description: >-
  Closes an advisor session so nothing is silently lost — commits the work, syncs GitHub
  issues, files decisions and mentions, records what was learned, and writes a resume-prompt
  if anything is unfinished. Use as the last step of every advisor session.
---

!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/github-issues-protocol.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/session-lifecycle.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/feedback-protocol.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/output-formatting.md`
!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/output-discipline.md`

# /conclave:done — Completion Checklist

> **MANDATORY** for every advisor session.

## Closing the session

**Execution order**: Infra → Lifecycle Retrospective → Feedback emission → artifacts → Reflexion → hot.md → `engine session close` → commit

The phases below are written in that order. The GitHub and conditional items of the **Checklist** at the
end belong to the artifacts step; read them before composing the session body.

## Phase: Infra (run-log surface)

```bash
python -m engine lifecycle runlog-summary --advisor <advisor> --date <YYYY-MM-DD>
```

One line over the `python -m engine …` calls of that **UTC** date (a late-evening session writes
tomorrow's file). Bare scripts such as `session_init.py` are not covered: missing, not idle.
Non-blocking.

- Every script exited 0 or 2 (2 = refreshed = success) → **omit the row**.
- Any other exit → `▍ ⚠ **infra**    {n} scripts · {total_ms}ms · {errors} errors · {first_failing_script} exit={code}`
- The failing script is `engine briefing build`, `engine session close` or `engine file decision` (P0)
  → the same row with `✗`.

## Phase: Lifecycle Retrospective

A review of the **lifecycle infrastructure itself** through this session's episodes. Runs every session,
non-blocking, and before Feedback emission, because a finalized review takes no more
findings; one that surfaces later goes into the session body.

**Answer from the transcript, not from memory of it.** Each answer is a thing in the record, quoted: a
command, its output, a line in a file. Report what happened, not why you think it did. If there is no
such episode, the answer is `nothing`; that is complete for any prompt, including all six. A composed
answer is indistinguishable from a real one at triage.

| Prompt | What the answer consists of | Files as |
|--------|-----------------------------|----------|
| **job** | The spec or issue worked on, by number, each with its gloss. Frames the session, files nothing. | — |
| **stuck** | One moment, not a survey: the command you ran and the output that came back, verbatim. | `script-defect` · `process-friction` · `data-access` |
| **instead** | What you executed next, quoted, with the number of times you ran it. | `process-friction` · `skill-gap` |
| **acted-on** | A line you acted on, quoted, with the path that carried it. If the result differed from what the line said, both. | `doc-contradiction` · `naming-inconsistency` · `skill-inaccuracy` |
| **removed-step** | *"X removed Y"*: one artefact and the named step you would otherwise have taken. Both halves, or `nothing`. | `positive` |
| **unexecuted** | One claim you made with no command behind it, quoted, and the command that would decide it. If you ran it later, what came back too. | `idea` · `near-miss` |

`unexecuted` files `idea` while the claim is undecided, `near-miss` once you ran the deciding command
and caught the error yourself.

Each finding becomes one item of the review below, at most 5; if there are more, keep the
highest-leverage ones and note the count in the reflexion.

- `observation` opens with the prompt id: `stuck: gh issue list returned 30 rows for an advisor with 75
  open`.
- Put `harness:` ahead of it when the item is about the tool layer (CLI, tool calls, cwd persistence)
  rather than the engine. File it all the same.
- Put `hypothesis:` ahead of it when the evidence is neither a quote nor a re-runnable command.
- `suggested_fix` only if it comes from what you executed. Severity is not inflated for suggestions.

Row, only when ≥ 1 finding was filed (`✗` instead of `⚠` if any is `high` or `critical`):
`▍ ⚠ **retro**    {N} findings — {"stuck:1 · instead:2"} · in /conclave:feedback items`

## Phase: Feedback emission

**MANDATORY.** The single feedback channel is `/conclave:feedback`. Scaffold, fill `items[]` (the
retrospective findings included), then **finalize**:

```bash
PLUGIN_ROOT="${CLAUDE_PLUGIN_ROOT:-${CONCLAVE_ENGINE_ROOT%/engine}}"
: "${PLUGIN_ROOT:?no engine root — export CONCLAVE_ENGINE_ROOT (the engine/ dir) or CLAUDE_PLUGIN_ROOT}"
python3 "$PLUGIN_ROOT/engine/scripts/feedback/feedback_emit.py" \
  --agent <advisor-slug> \
  --agent-type advisor \
  --session-ref <session-id> \
  --skill-version sha256:<12-hex>
```

```bash
PLUGIN_ROOT="${CLAUDE_PLUGIN_ROOT:-${CONCLAVE_ENGINE_ROOT%/engine}}"
: "${PLUGIN_ROOT:?no engine root — export CONCLAVE_ENGINE_ROOT (the engine/ dir) or CLAUDE_PLUGIN_ROOT}"
python3 "$PLUGIN_ROOT/engine/scripts/feedback/feedback_emit.py" --finalize ops/feedback/<today>/<your-file>.md
```

Do **not** set `_draft` by hand. A zero-mutation session may use `--no-op`.

### Mandatory emission gate (AC12)

From the DATA root:

```bash
CONCLAVE_AI_ROOT="$(pwd)" \
TODAY="$(date -u +%Y-%m-%d)" \
ADVISOR_NAME="<advisor-slug>" \
SESSION_ID="<session-ref>" \
  python3 -m engine session emission-gate
```

Non-zero → the review is missing, still a draft or invalid. Fix it before continuing.

## Phase: Artifacts, close, commit

1. Compose into `/tmp/`: `session-body-<ts>.md` (always), `decision-<slug>.md` per decision,
   `mention-<i>.md` per mention, `handoff-<slug>.md` if handing off.

2. File each decision:
   ```bash
   python -m engine file decision \
     --slug <slug> --by <advisor> --date <ISO-date> \
     --body-file /tmp/decision-<slug>.md \
     [--meeting <ref>] [--session <pre-computed-session-id>]
   ```

3. Reach each peer live first (`session-lifecycle.md` §Peer sessions): `SendMessage` to an online peer
   plus its one `hot.md` line, and no mention. Only when the peer is offline, the send failed, or the
   tools are not in this session:
   ```bash
   python -m engine mention create \
     --from <advisor> --to <recipient> \
     --body-file /tmp/mention-<i>.md \
     [--priority p0|p1|p2|fyi] \
     [--ref-session <session-id>] [--ref-decision <slug>] [--ref-issue AI#N]
   ```

3b. **(Optional)** If your board is active, refresh its status card and leave at most one closing
   observation (`skills/advisor-board/SKILL.md`). If the operator owes you an answer:
   `board state waiting --speech "<question>"`. If the project's standing changed, rewrite the shared
   summary (`python3 -m engine board summary --as <advisor-id>`).

4. Close the session (write the reflexion first, see below):
   ```bash
   python -m engine session close \
     --advisor <advisor> --slug <session-slug> --date <date> \
     --body-file /tmp/session-body-<ts>.md \
     --reflexion "<one sentence, or '—'>" \
     [--decisions <slug,slug>] \
     [--resolves-mentions <id,id>] \
     [--issues-touched AI#N,AI#N] \
     [--handoff-file /tmp/handoff-<slug>.md \
      --handoff-to <advisor> --handoff-priority <p0|p1|p2|p3> \
      --handoff-title <title> --handoff-slug <slug> \
      (--handoff-issue <#N|AI#N|owner/repo#N|URL> | --handoff-no-issue "<why>")] \
     [--force]
   ```
   - **Close can refuse.** It re-checks every unit the ledger records as completed and exits 1, naming
     the unit and the ref, when evidence no longer resolves. Usually you fix the evidence: re-commit,
     restore the artefact, or record the unit again. `--force` is for a real and acceptable gap; the
     disagreement is written into the session record. A check that could not *run* never refuses.
   - `--handoff-file` files a **new** handoff and needs all four companions plus exactly one of
     `--handoff-issue` / `--handoff-no-issue`; a missing one aborts before anything is written. If the
     handoff was already filed with `engine file handoff`, omit it and cite its path in the body.

5. One aggregate commit. Stage every DATA path this session touched by name; never `git add -A` when
   unrelated work is dirty:
   ```bash
   cd "$CONCLAVE_AI_ROOT"   # the DATA root
   git status -s
   git add agent-memory/advisors agent-memory/hot.md ops/handoffs ops/feedback   # plus any touched ops/specs/ or ops/decisions/
   git commit -m "session: <advisor> <slug> (decisions:N, mentions:M, handoff:Y/N)"
   ```
   In a cloud session push this branch too: the machine is deleted, and an unpushed record with it. If the
   DATA repo merges PRs by itself, its PR comes after the last commit.

6. Comment on every issue in `--issues-touched`: `gh api repos/<repo>/issues/<N>/comments -f body="..."`.

### Reflexion

One sentence, ≤ 280 chars: *what surprised me / what I'd do differently*. **Mandatory** argument;
`/conclave:start` Step 1c shows it to this advisor's next 3 sessions. Name a file, function or decision,
imply a behaviour change, admit failures; the highest-leverage retrospective finding is a strong
candidate. Nothing notable → `"—"` and omit the row. Filler ("good session") is forbidden.

### hot.md reconciliation (facilitator only; Forge when none was hired)

`grep -c "\[!contradiction\]" .conclave/agent-memory/hot.md`. For each marker, show the block to the
founder, ask **keep A / keep B / merge / archive both**, and apply the answer in `hot.md`. Other
advisors skip this, to avoid races.

## Checklist

Gates: **Auto** — do it, mention it in the summary · **Notify** — do it, show the user after ·
**Approve** — AskUserQuestion before acting.

### Mandatory (always)

1. ☐ **All changes committed AND the PR state re-read from the remote** — Auto / Notify
   - `git status` in both the CODE repo and `.conclave/`; commit, or explain why not.
   - `git status` is local and cannot see a merge, so ask the remote about every branch you pushed:
     ```bash
     git fetch --quiet --prune origin
     for BRANCH in <branches-pushed-this-session>; do
       gh api "repos/{owner}/{repo}/pulls?head={owner}:$BRANCH&state=all&per_page=100" \
         --jq '.[] | "#\(.number) \(.state) merged=\(.merged_at // "—")"'
     done
     ```
   - Report each PR as **merged / open / closed-unmerged**, with `mergedAt`. Merged → say that the
     branch is gone from the remote. Open → name what it waits on (review, CI, conflict).

2. ☐ **GH Issues synced** in every repo — Auto (comment, status) / Notify (close)
   - Worked on → comment the result, update the board status. Complete → close, archive the board item.
   - Blocked → status `Blocked` + a comment. New actionable task → recommend an issue; the operator
     confirms.

3. ☐ **Session artifacts filed** through the engine CLI (steps 1-5 above) — Auto

### Conditional

4. ☐ **IF new knowledge** → wiki: `/wiki:capture --clipboard "Title"`, or `/wiki:capture <url>` for a
   web source — Auto
5. ☐ **IF new slice/component** → the instance's own architecture registries, if it keeps any — Auto
6. ☐ **IF spec deviation** → update spec.md — Approve
7. ☐ **IF work incomplete** → `/conclave:handoff`
8. ☐ **IF skill gap found** → log it and recommend `writing-skills` — Notify
9. ☐ **IF this session exhausted a handoff** → archive it, or it resurfaces at every start — Notify
   ```bash
   python -m engine lifecycle archive-handoff <filename>.md --dry-run   # confirm first
   python -m engine lifecycle archive-handoff <filename>.md
   ```
   A move, never a delete. Work that is still open stays live.
10. ☐ **IF the agent holds duties** → discharge check — Auto (record) / Notify (anything owed)
   ```bash
   # one per duty that activated; outcome ∈ discharged | deferred | skipped | errored | condition-unmet
   python -m engine duty record --advisor <id> --duty <duty_id> \
     --session <session_id> --outcome <outcome> [--note "..."]
   python -m engine duty discharge --advisor <id> --session <session_id>
   ```
   - `condition` is prose that **you** evaluate. Record the unhappy outcomes as readily as the happy one.
   - Only a norm in the operator-owned `.conclave/roster/norms.yaml` makes a duty an `[obligation]`;
     a self-written one is `[advice]` and never owed.
   - Exit 0 = nothing owed → omit the row. Exit 2 is **not** a failure: surface its `DEFERRED:` /
     `UNEVALUATED:` lines as a ⚠ **duties** row and let the operator decide.
   - Executors use `--executor <slug>` at dispatch end (`executor-protocol.md`).

## Summary Format

The chat output is the ▍-framed session-end block of `output-formatting.md`: §Render format, the
`/conclave:done` key set, §Severity source-of-truth.

After every 3rd `/conclave:done`, or after a major spec merge, ask whether to run `/conclave:retro`.

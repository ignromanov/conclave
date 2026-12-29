# Conclave — Capability Catalog

> **Scope**: What the system does end-to-end, from an operator view. For each capability:
> what it does, which module/skill provides it, how it is invoked.
> Implementation detail (script counts, maturity) lives in the authoring instance's private
> build-state notes, not in this distribution.
> Architecture breakdown → [`engine-modules.md`](engine-modules.md).

---

## 1. Run a Session (Lifecycle)

**What it does:** Enforces a mandatory open/close ritual for every advisor session. Without
the ritual, GH issues drift, session artifacts go unfiled, and knowledge is lost. With it,
every session produces a machine-readable record, briefings stay current, and reflexion
sentences feed the next session as priors.

**Module:** C-004 Lifecycle
**Skills:** `team.start` → `team.processing` → [work] → `team.done` → `team.handoff` (conditional)

**Invocation:**

```
/team.start
```

1. Runs `lifecycle/session_init.py --advisor <advisor>` in a single call. Orchestrates: GH
   snapshot (TTL=900s from `gh-cache/`; no live calls from briefing), briefing build-and-compare
   (always rebuilds; writes only when the rendered content actually differs from what's on
   disk), resume scan (handoffs whose `**To**:` header addresses the advisor; the filename is
   the fallback when it addresses nobody hired),
   reflexion extract (last 3 session frontmatter `reflexion:` fields injected as priors),
   overlay scan, feedback cadence check.
2. Reads `agent-memory/advisors/briefings/<advisor>.md` into context.
3. Shows a short card (queue counts, unfinished work, new operator notes), offers up to three
   tasks and asks via `AskUserQuestion`. The contracts load later, in `/team.processing`.

```
/team.processing
```

Runs once the task is known. Loads the contracts and `agent-memory/hot.md`, then: mode and tier
detection, GitHub issue match, branch audit, skill chain routing (e.g. brainstorming → writing-plans for a feature;
systematic-debugging for a bug fix). Creates TaskList entries including
`/team.done` as the final mandatory task.

```
/team.done
```

Phases in execution order:

| Phase | What happens |
|-------|-------------|
| Feedback emission | `feedback_emit.py` scaffolds review; agent fills `items[]`; `--finalize` validates + flips `_draft: false`; emission gate (`engine session emission-gate`) blocks if missing |
| Study | **retired 2026-09-19 (spec 121 P1)** — `study_phase.py` and its six steps are removed; see §8 |
| Infra | `engine lifecycle runlog-summary`: surfaces script exit codes from `run-log/`; row omitted if all clean |
| Lifecycle Retrospective | 6 episodic prompts (job / stuck / instead / acted-on / removed-step / unexecuted), answered from the transcript; `nothing` is a valid answer to each; findings filed as `/team.feedback` items; cap 5 per session |
| Reflexion | One sentence ≤280 chars; persisted to `session.md` frontmatter; read back for 3 sessions |
| hot.md reconciliation | Resolve `[!contradiction]` markers (Quorum/Forge only, to avoid race conditions) |
| `engine session close` | Files session record + decisions + mentions + optional handoff; single aggregate commit to `agent-memory/advisors/` + `ops/handoffs/` |

```
/team.handoff    # conditional — when session incomplete
```

Creates structured `ops/handoffs/YYYY-MM-DD-<advisor>-<slug>.md` with skill chain, current
state, and next action. Picked up by `session_init.py` resume scan on next open.

---

## 2. Hire / Evolve / Audit an Advisor (Forge)

**What it does:** Factory operations for the advisor model. Hire creates a new advisor from
template; evolve mutates one aspect (voice, responsibilities, toolbox, model-version, overlay,
contract); audit detects drift between SKILL.md, agent.md, briefing, and contracts.

**Module:** C-003 Forge
**Skill:** `team.forge` (router → protocol file on demand; never loads all three at once)

**Invocation:**

```
/team.forge
```

Signal routing:

| Signal | Protocol | Key scripts |
|--------|----------|------------|
| "hire" / "create advisor" / "нанять" | `protocols/hire.md` | `engine advisor create`, `engine register advisor` |
| Mutation phrase for existing advisor | `protocols/evolve.md` | `engine overlay apply`, `engine model bump`, per-aspect scripts |
| "audit" / "check drift" | `protocols/audit.md` | `engine audit agent-configs`, `engine audit overlays`, `engine audit versions` |
| "audit skills" / skill sprawl | `protocols/audit-skills.md` | `engine audit skills`, `engine audit phantom-skills`, `engine skill stocktake` |
| Ambiguous | `AskUserQuestion` | — |

Shared invariants across all protocols: diff-preview before every Edit; `AskUserQuestion` at
every commit boundary; per-aspect commits to `.ai/`; no `--force`, no `--no-verify`.

Forge's facilitation mode (Conclave base, absorbed from Quorum): meeting convene, agenda,
turn-taking, minutes filing, cross-advisor routing. Mode is detected at session start and
never toggled mid-session.

---

## 3. Run a Meeting (Facilitation)

**What it does:** Convenes a structured multi-advisor discussion. Handles agenda, turn-taking,
synthesis, and files machine-readable minutes. Supports autonomous mode (Forge runs the full
agenda; user reads minutes asynchronously).

**Module:** C-003 Forge (facilitation mode) / `team.quorum` (reference instance)
**Skill:** `team.quorum` in the reference instance; Forge facilitation protocol in Conclave

**Invocation:**

```
/team.quorum   # reference instance
```

1. Loads all 5 advisor briefings into context for cross-advisor synthesis.
2. Sets agenda from user prompt or open GH issues.
3. Routes turns by advisor lane; Quorum stays neutral on domain (never opines).
4. Files `ops/meetings/YYYY-MM-DD-<slug>.md` (minutes).
5. Sends cross-advisor mentions via `engine mention create --from quorum --to <advisor>`.
6. Resolves `[!contradiction]` markers in `hot.md` at close.

Autonomous mode: Quorum runs agenda, files minutes, sends mentions — user reads results
without round-trips. Invoked: `"Run a team meeting about X, I'll read the minutes later"`.

---

## 4. Dispatch an Executor

**What it does:** Spawns a bounded task worker — implementation, testing, research, ranking,
red-teaming, or verdict — with strict file-ownership and skill discipline. Advisors never
implement code directly; they dispatch Atlas. Advisors never run tests; they dispatch Iris.

**Module:** Executor layer
**Skills:** `exec.atlas-dev`, `exec.iris-test`, `exec.scout`, `exec.ranker`, `exec.critic`, `exec.judge`

### Atlas (implementation)

Dispatched when a spec is locked and code placement is needed.

```python
TeamCreate(team_name="atlas-<task-slug>")
Agent(team_name=..., name="atlas", subagent_type="exec.atlas-dev",
      model="opus", prompt=task_brief)
```

Required input: `candidate_id`, `file_ownership` (explicit paths Atlas may mutate),
`do_nots[]`, `ac_contract_ref` (path to acceptance criteria). Vague briefs without
`file_ownership` → Atlas emits `inconclusive + stall_reason` and stalls rather than guessing.
Commits: named files only — never `git add -A`.

### Iris (quality gate)

Dispatched to validate an implementation, run the test pipeline, or review against spec/prod/mobile.

```python
TeamCreate(team_name="iris-<task-slug>")
Agent(team_name=..., name="iris", subagent_type="exec.iris-test",
      model="opus", prompt=task_brief)
```

Auto-detects mode from dispatch keywords:

| Keyword | Mode | What runs |
|---------|------|-----------|
| "DoD" / "spec acceptance" / "conformance" | v1 | Spec-conformance review |
| "production screenshot" / "parity" / "live render" | v2 | v1 + production visual baseline comparison |
| "mobile" / "UX" / "phone" / "accessibility" / "HIG" | v3 | Mobile-UX standards review (WCAG / HIG / Material) |
| "lint" / "type-check" / "tests" / "build" / "coverage" | pipeline | 4+1 pipeline; structured YAML verdict |

Override with explicit `--mode v1|v2|v3|pipeline|all`. Iris is also the deterministic floor
in the P6 oracle pipeline (produces `oracle-signal.yaml` for Judge to consume).

### Oracle pipeline executors

Dispatched in sequence by the autonomous pipeline (P1–P6 spine):

```python
# P1 research wave
Agent(subagent_type="exec.scout", prompt=research_brief)
# → ranked cited options + scope_questions[]

# P6 rank sub-phase (N>1 candidates)
Agent(subagent_type="exec.ranker", prompt=rank_brief)
# → rank-<slug>-<ts>.yaml

# P6 concurrent branch (run in parallel)
Agent(subagent_type="exec.critic", prompt=critic_brief)
# → critic-refutation.yaml (one-way; Socra exits after writing)
# Iris dispatched as deterministic floor
# → oracle-signal.yaml

# P6 verdict (after floor + critic seals)
Agent(subagent_type="exec.judge", prompt=verdict_brief)
# → verdict-<slug>.yaml
```

Judge constraint D18.1: the same model-run that generated an artifact cannot judge it —
producer ≠ evaluator is a hard invariant.

---

## 5. Feedback Cadence (emit → triage → archive)

**What it does:** Structured end-of-session signal capture and weekly dedup/triage pipeline.
Creates a machine-readable record of every agent's friction and ideas; routes accepted items
to GH issues; archives resolved reviews. This is the Notebook module (C-001).

**Module:** C-001 Notebook
**Skills:** `team.feedback` (emit), `team.feedback-triage` (cadence)

### Emit (mandatory, every session end)

Every agent emits exactly one review per session. Invoked by `/team.done` — or directly:

```bash
uv run --project .claude/skills/team.forge/scripts/feedback \
  python .claude/skills/team.forge/scripts/feedback/feedback_emit.py \
  --agent <slug> --agent-type advisor|executor|other \
  --session-ref <id> --skill-version sha256:<12hex>
# fill items[] in scaffolded file, then finalize:
feedback_emit.py --finalize ops/feedback/<today>/<file>.md
```

Schema enforces: `items[]` cap 3–5; `evidence` mandatory on every item (restatements
rejected); closed enums for `category`, `layer`, `frequency`. `_draft: false` set only by
`--finalize` after schema validation passes. Files skipped by aggregator while `_draft: true`.

### Triage (weekly cadence)

Triggered by `session_init.py` when `now − last_triage > 7 days` OR new reviews ≥ 15,
where `last_triage` is the timestamp recorded in `_index/last-triage` by
`--complete-triage` at the end of a session (an empty marker means never):

```bash
python .claude/skills/team.forge/scripts/feedback/feedback_triage.py --digest
```

Six-step pipeline:

1. **Validation gate** — schema-invalid `_draft:false` reviews abort triage immediately.
2. **Dedup digest** — fingerprint dedup; duplicates increment `hit_count`.
3. **Cluster classify** — group by category/layer; surface high-`hit_count` clusters.
4. **Status-write** — set `status: accepted | rejected | deferred` on each review file.
5. **GH issues + archive** — open GH issue per `accepted` item; archive `resolved` reviews.
6. **Record completion** — `--complete-triage` stamps `_index/last-triage`; the only
   write that resets the cadence clock.

---

## 6. Self-Healing Closing Loop (093)

**What it does:** Automates the gap between `accepted` and `resolved`. The live reference-instance index
(2026-06-11, 339 rows) shows **71 `accepted` vs 21 `resolved`** — accepted work isn't closing
because the only path to `resolved` is a manual `--set`. Much of that 71 is already fixed on
disk, never marked. The closing loop automates the verify-before-fold pass.

**Module:** C-006 Closing Loop
**Script:** `feedback_verify.py` (~150 LOC, **complete but starved** — active spec 093). The
code exists; what's missing is *inputs*: no `verify:` predicates are authored and `hit_count`
is never written, so on live data it yields 0 auto-closes and 0 nominations. The migration
task is to **feed** it (author predicates, wire `hit_count`), not to build it.

> **Update (2026-08-31)**: two thirds of that list are done. `hit_count` is derived at sweep
> time by grouping on `fingerprint` (no persistence), nominations route to 091 L1, rotted
> predicates are reported `broken` instead of silently read as "not done yet", and the loop
> has closed items on their own predicates for the first time (MTTR 52d and 42d). What is
> still missing is only the first item — **authored predicates**: 2 of 171 accepted items
> carry one. The sweep now prints that ratio beside its yield, `/conclave:triage` Step 2.5 is
> the step that writes them, and `--set ... accepted` refuses an item that carries neither a
> predicate nor a recorded `verify_waiver:` — so the starvation cannot silently resume.
**Conclave role:** Component-zero — smallest shippable slice proving the self-improvement thesis

**Two outputs from one verification pass:**

| Output | Trigger | Action |
|--------|---------|--------|
| Closing signal | Item verified as fixed on disk | Status → `resolved`; drains into archive on next triage |
| Nomination signal | Same pattern recurs across N items AND holds under oracle check | Nominated as skill/contract mutation candidate → human-gated Forge evolve |

**Verification approach (hybrid):**

Deterministic check first (file existence, pattern match, script exit code). LLM sampling only
where deterministic check is insufficient (e.g. "output shape drift"). Confidence-graduated:
deterministic signal → auto-act; fuzzy signal → propose for human approval; skill/contract
mutation → always human-gated.

The closing loop drains the backlog; the nomination branch feeds the learning loop.
Both run from a single default `feedback_verify.py` invocation (the scan is the no-flag default; `--apply` performs the write-back). There is no `--scan-accepted` flag.

---

## 7. Memory and Briefing Recall

**What it does:** Provides every advisor with full session context at open — current focus,
open issues, pending decisions, recent reflexions — without re-reading raw history. Briefings
are the cache; sessions/decisions/GH issues are the truth.

**Module:** C-002 Briefings + C-005 Memory
**Scripts:** `briefing/regen.py`, `lifecycle/session_init.py`

**Two-layer architecture:**

| Layer | Storage | Who writes | Freshness |
|-------|---------|-----------|-----------|
| Source of truth | `agent-memory/advisors/{sessions,decisions,mentions}/` + GH issues | Written by `engine session close`, `engine file decision`, `engine mention create` | Append-only, never overwritten |
| Cache (briefings) | `agent-memory/advisors/briefings/<advisor>.md` | `regen.py` | Rebuilt every session; written only when content actually differs (build-and-compare in `session_init.py`) |
| Cross-agent live | `agent-memory/hot.md` (≤500 words) | Lifecycle scripts; reconciled by Quorum/Forge | Updated per session; four sections: Now / Open threads / Recent decisions / Watch. All append-only except Now, which drains as sessions close |

Briefing structure: eager layer ≤6000 chars (current focus, open issues, recent decisions,
personality, reflexion buffer) + archival sections (full session history, full decision log).
Eager layer is what advisors actually load at session start; archival on demand.

Reflexion buffer: last-3-session `reflexion:` frontmatter sentences injected as priors via
`session_init.py`. Inspired by Shinn et al. NeurIPS 2023 (Reflexion) — episodic verbal
feedback improves next-session accuracy without retraining.

---

## 8. Wiki Capture (Knowledge Graduation) — **retired 2026-09-19 (spec 121 P1)**

**This section described a phase that has been removed.** It is kept as a record, not as a
description of behaviour — which is the distinction spec 121 exists to enforce.

**What it was.** A Study phase in `/conclave:done`, mandatory for spec and research sessions,
promoting durable understanding from session artifacts into a team wiki. `study_phase.py`
orchestrated six shell steps: capture-suggest → promote-decision → bridge-rebuild → audit-stale →
hot-sync → link-check, with step 4 P0-blocking on contradictions.

**Why it is gone, measured rather than argued.** The 096/099 extraction carried the orchestrator and
**not its steps**. The source tree — `~/code/vl/ai/.claude/skills/team.forge/scripts/` — holds both
`lifecycle/study_phase.py` and `wiki/` with seven scripts; this distribution received the first and
never the second. Every step sat behind an `is_file()` guard, so the phase ran, warned and exited
having done nothing, for its whole life here. It did not decay into being stepless; it arrived that
way. The figure it printed was short too: `steps-not-run:3` against six, because steps 2 and 3 are
conditional on step 1 producing candidates and were never reached to be counted.

**The design was not untried, and that is why it loses.** In the origin instance it ran and produced
its artefact — `~/code/vl/wiki/_bridges/ops-bridge.md`, dated 2026-06-03. Then both instances stopped
using it: that vault's newest file is 2026-06-17 across 1058 files, this one's 2026-07-31 across 53.
The larger, older, more invested corpus is the deader. A subsystem built, run, and abandoned twice is
starved of demand, not of implementation.

**On the `ADR-0003` citation this section used to carry.** It was never false. VoidPay numbered two
documents `0003` — `contracts/wiki-workflow.md`, which defines `wiki_failure_policy: defer` and
`wiki_p0_policy: block`, and `decisions/0003-y-script-exit-codes.md`, which defines neither. The
extraction carried the second and left the first, so in this repository the reference silently
resolved to the wrong record. **Nothing failed; the number still resolved.** A reference-checker
would have reported `ADR-0003 found` and gone green — which is why it survived four months.

The contract is archived at
`.conclave/ops/specs/121-study-phase-orchestrates-nothing/wiki-workflow-contract.md`, marked retired.

Ruled by helm-ceo on 2026-09-19, after a cross-instance reachability search found no caller of
`study_phase.py` outside this project.

---

## 9. Autonomous Pipeline / Oracle (089)

**What it does:** Runs a full autonomous research → generate → rank → verify → verdict cycle
without round-trips to the user. Produces the external falsification signal required by the
learning loop. Intrinsic self-correction degrades; without an external verifier, promoted
lessons are unreliable.

**Module:** C-007 Oracle
**Status:** ~30% built — design-locked; ranker/judge/critic scripts exist; pipeline not fully wired

**Pipeline (P1–P7):**

| Phase | Executor | Output artifact |
|-------|----------|----------------|
| P1 — research | Scout | Ranked cited options + `scope_questions[]` for GATE#1 |
| P2 — scope correction | (advisor) | Locked AC-contract |
| P3 — plan | (advisor / Atlas) | `plan.md` |
| P4 — spec | (advisor) | `spec.md` with locked acceptance criteria |
| P5 — generate | Atlas (×N candidates) | `execute-manifest.yaml` |
| P6 rank | Ranker | `rank-<slug>-<ts>.yaml` (3-stage: diversity guard → ORM prune → PRM step-score) |
| P6 floor | Iris | `oracle-signal.yaml` (deterministic; sycophancy-immune) |
| P6 critic | Socra (concurrent with floor) | `critic-refutation.yaml` (5 red-team techniques, one-way) |
| P6 verdict | Themis (Judge) | `verdict-<slug>.yaml` (calibrated; citation-grounded) |
| P7 — lesson | Forge | Nominated mutation candidate → human-gated evolve run |

**Key design invariants:**

- Judge ≠ producer (D18.1): same model-run cannot both generate and judge an artifact.
- Critic is one-way (D35): Socra writes `critic-refutation.yaml` and exits; never messages
  Judge directly. Prevents debate collapse (ColMAD finding: collaborative one-way +19% vs
  competitive interactive).
- Iris as floor: deterministic pipeline output is structurally independent of the LLM judge;
  provides a falsification surface that cannot be argued away.
- Wrong lessons are demoted, never silent-deleted. Reversal path: `re-occurred →
  lesson-failed → revise/retire` with provenance on every automated action.

**Lesson promotion gating (learning loop):**

A pattern from the closing loop (C-006) reaches the oracle only when it recurs across N items
with sufficient `hit_count`. The oracle then either confirms it holds (→ nominate for
Forge evolve) or falsifies it (→ demote, keep in index with `lesson-failed` status).
Human approval is required before any skill or contract is mutated. This is the confidence-
graduated authority principle: deterministic signal → auto-act; oracle-confirmed recurring
pattern → propose; skill/contract edit → always human-gated.

---

## 10. Corkboard Room and Data Stickers

**What it does:** Each advisor has a board of notes, and the project has a shared one. The
Corkboard Room shows them in a local web page, where the operator reads, comments, reacts and
hangs notes. A **data sticker** is a card with a `source`: its value is read by the engine and
kept fresh, so nobody types a number that goes stale.

**Turning scripts on.** The built-in stickers need nothing. An agent's own script runs only inside
a sandbox, and until that is installed its sticker says why it did not run:

```
npm i -g @anthropic-ai/sandbox-runtime@0.0.84      # this version and no other; Node 22.12 or newer
engine room sandbox-check                          # every line must say ok
```

It works on macOS and Linux. Linux also needs `bubblewrap`, `socat` and `ripgrep` (on Ubuntu
`sudo apt-get install bubblewrap socat ripgrep`), and a system that lets an ordinary program create
user namespaces: Ubuntu 24.04 and later block that through AppArmor until it is allowed. Ubuntu
26.04 also loads a profile for bubblewrap, `bwrap-userns-restrict`, that stops the sandbox tool even
then; `sandbox-check` shows it as `nested userns is capability-restricted`. Lifting either one
applies to the whole computer, so the engine never does it for you.

**What stays unprotected.** The sandbox and the permissions stop code that arrives through git and
mistakes in scripts. They do not stop the following:

- An agent already running on your computer with your rights can edit `grants.json` and give itself
  access.
- A script you allowed to reach a host can send that host anything it reads.
- A project the room has never registered, outside your home folder and the temporary folders, can
  be read by a script.
- On macOS, ending what a run leaves behind relies on a private system call (`sandbox_check`),
  which a macOS release may change. `sandbox-check` then turns red and scripts are refused.

The built-in stickers are engine code and run outside the sandbox.

**Skill:** `conclave:advisor-board`

**Invocation:**

```
engine room serve                                  # the page, on the loopback address
engine board data list                             # the built-in sources
engine board data suggest --advisor <advisor>      # a starter set for the role
engine board data add --advisor <advisor> --builtin <name> [--title T] [--every 15m]
engine board data run <item-id> --advisor <advisor>   # run once and print the result
engine room sandbox-check                          # does the script sandbox hold on this machine
```

The nine built-ins, with the interval each starts with:

| Name | Shows | Shape | Every |
|------|-------|-------|-------|
| `hot` | Newest live entries of `hot.md` | list | 5m |
| `queue` | Open issues by priority, from the GitHub snapshot | number | 15m |
| `context` | Size of the context in the newest session that has a transcript here | number | 5m |
| `rhythm` | Sessions per week, last 8 weeks | series | 6h |
| `unfinished` | Handoffs and sessions never closed | list | 1h |
| `feedback` | Feedback items resolved | progress | 1h |
| `specs` | Specs by status | table | 6h |
| `audits` | Failing engine checks | list | 6h |
| `ci` | Latest runs on the default branch (needs `gh`); red when the newest finished run of any workflow failed | list | 15m |

A result has one of six shapes: number, progress, series, list, table, or `absent` with a
reason. What could not be measured is `absent`, never zero.

**When a source runs:**

- The room server refreshes what is due, two at a time, and only while a page is open. Only one
  `audits` runs at a time, so it cannot hold the other stickers up. The interval is `1m` to `24h`; after three failures in a row it stretches to at least an hour.
- `audits` runs at most every hour and `ci` every five minutes, whatever a board file asks; the
  page shows the interval in force and `data add` refuses a shorter one.
- The event stream that says a page is open refuses requests from another site.
- The **Refresh** button of an opened sticker runs it at once.
- A failed run keeps the last good value, dimmed, and says why. A value older than two intervals
  is marked as out of date. A value is as old as what it was read from: the context size carries
  the time of the transcript entry that gave it.
- `unfinished` leaves out the sessions that are running now (those that have an id).
- An audit that could not look (skipped, unrunnable, crashed or over its 10 seconds) is listed as
  "not measured", a warning at most, and the sticker does not say that all checks pass. These
  runs write no run-log rows.
- The page says the built-ins' own words (units, headings, fixed reasons, ages) in its language;
  stored results and what an agent reads stay in English.
- A result that looks like it holds a secret is refused.

**Which code folder is measured:** the one the registry recorded (session start records
`CLAUDE_PROJECT_DIR`), else the parent of a DATA folder named `.conclave`. A recorded folder that
is gone counts as not recorded. A script that asks for nothing is given this folder, so it is taken
only when it is no wider than the project:

- the DATA folder, or a link to it, is directly in it under the name `.conclave` or `.ai`, or under
  any name if the folder is a git checkout (`.git` as a folder or a file); or it is a git checkout
  beside the DATA folder, with no `.conclave` of its own;
- it is a git checkout itself, or holds fewer than two git checkouts directly, the DATA folder not
  counted: a workspace of clones is never taken;
- it is not the home folder or above it, the root of the disk, or a folder of the system or of
  temporary files;
- it holds neither the DATA nor the code of another project the room knows.

This is judged when the folder is recorded and again at every use, so a project registered inside
it counts from the next run. A folder that is not taken counts as unknown: a script runs with the
DATA folder alone and without `CONCLAVE_CODE`, `audits` is absent and says why, and `unfinished`
reads the DATA folder alone. A git worktree elsewhere with no link to the DATA folder is not taken. `audits` runs `architecture-doc`, which reads the
engine's own document, only when the code folder is the engine's checkout.

**Where results live:** `agent-memory/advisors/boards/.runtime/live/`, one file per board, outside
git. It holds the last result, up to 60 history points of a number, and the failures. The board
file in git holds only the sticker and its source.

**What an agent sees:** no run is started by reading.

- `engine board read` prints the value, its age and what went wrong with the last run.
- Session start prints one `own-data:` line when the advisor has data stickers: how many, and how
  many are bad, failed, blocked or unreadable.
- A comment made in the page keeps the value the sticker showed at that moment.
- Session start says in one `own-data:` line when an advisor has no data sticker at all, unless
  the room does not know the project and the advisor's board is empty.
- `engine board pin` suggests a data sticker when a note carries two or more typed numbers
  (dates, times of day, issue numbers like `#12` and releases like `1.9.3` do not count); never on
  `pin --project`. It does not refuse the note.
- `engine board pin --replace` with other words makes a data sticker a plain note; `engine board
  edit` changes the words and keeps the source.
- The board shows data and work. It carries no questions, requests or tasks: questions go to chat
  and unfinished work to a handoff. The states `waiting`, `stuck`, `objecting` and `handoff` are
  poses; the page points out only an `error`. The operator's notes and comments reach the advisor
  as context and are not offered as tasks by themselves.
- `engine advisor rename` takes the board along: the tracked file, `scripts/<id>/`, the local
  session, event and value files, the `source.file` of its stickers and its name as author on
  every board; text stays as written. A sticker that asks for access has to be allowed again. It
  refuses when the new id has a board already.

**Scripts of an agent's own** (`source.type: script`) run in a sandbox. One that asks for nothing
beyond the default runs at once. One with `needs` (hosts, secret names, files to read) shows
**needs access** with the button **Review access**. The dialog names who hung the sticker, lists
the hosts it may reach, the secrets it is given and the files of yours it may read (as written and
where each leads), warns that the script can send what it reads to those hosts, and shows the whole
script with numbered lines, with every character that would not be seen (control, zero-width and direction marks, private-use
and unassigned ones, unusual spaces) written out as its code, and what changed since you allowed it. **Allow this access** holds for that project, that file, its
exact contents and that set of needs: change any of them and the sticker asks again. It also holds only
for the project's DATA folder it was given at: a project moved or cloned elsewhere asks again, though it
carries the same id, and two folders with one id keep a permission each. **Withdraw
access**, also reached from the opened sticker by **Its access**, blocks it at once; it stays
possible when the script is gone, is no longer text or asks for nothing. A withdrawal names the script
the dialog showed: when the sticker runs another by then, nothing is withdrawn and the dialog shows the
new one. Access is given
only in the room, on the operator's press; there is no command for it, and an agent must not call
the room to give it. Permissions are kept in `grants.json` in the room's folder of your home; secret
values are never stored.

**What a script cannot see:** home folders and temporary files, and the DATA and code folders of every
project the room has registered, its own included, except what it may read. A project inside a folder
the script may read is read with it. A folder that holds the system or the interpreter (the disk root,
`/usr`) is not hidden, since no script would start: what lies there stays readable. A project the room
has never registered, outside home and temporary folders, is not hidden either; one registered later
counts from the next run. When the registry cannot be read, no script runs.

**Network from Node:** the only way out of the sandbox is a proxy. Python and `curl` find it by
themselves; Node's `fetch` and `http`/`https` do only when told, which the engine does
(`NODE_USE_ENV_PROXY=1`, only for a run with network). Node understands that from 22.21 on the 22
line and from 24.5 on (`fetch` alone from 24.0). An older Node passes the proxy by, and a `.js` script
fails there with `getaddrinfo EAI_AGAIN`. On Linux Node is also given the system's certificates
(`NODE_USE_SYSTEM_CA=1`), which `curl` and Python use already, so that a proxy which signs with one of
them does not fail Node alone.

**A blocked sticker** is tried again when the room starts and when its permission changes, and else at
its interval. `board data run` shows why a run is blocked in the caller's shell and leaves the room's
stored result as it was.

A script is a UTF-8 text file without NUL bytes, or it is not run. What runs is that text: Python is
given it by a fixed line rather than the file, so a coding line or an archive in the same file cannot
make something else run. A script may also start Python again on its own file (`multiprocessing`
does), and that start does obey a coding line: so a `.py` whose first three lines name a coding other
than UTF-8 is not run, shown or added. A `.sh` with a CR anywhere is refused too, since bash reads
such a line end otherwise than it looks: save it with LF ends. A `read` path may not pass through a link, neither when the sticker is added
nor at any run: write the real path.

**The sandbox check:** `engine room sandbox-check` makes a throwaway project, tries from inside the
sandbox to get at what a script must not have, and prints one line per property: `ok`, `FAILED`
with the reason, or `not checked` where the way to try the property does not work on this system.
One line, `nothing outlives the time limit`, starts a child in a session of its own and looks for it
after the run. Linux ends it with the sandbox. On macOS the engine ends it: after every run it asks
the system (`sandbox_check`, private to macOS) which of your processes may read a folder made for that
run and not the folder beside it, and kills those. Only that run's sandbox answers so. The line also
starts an ordinary process first, which must survive. If the system cannot be asked, nothing is
killed, the line is red with a `seen:` line of counts and answers, and scripts are refused.
It exits 1 unless every line says `ok`, and scripts are refused on the same condition. It needs `srt`
on `PATH` (see **Turning scripts on**).

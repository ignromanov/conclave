---
title: Loop Discipline — query → script → result → decide
last-reviewed: 2026-05-16
covers-as-of-commit: 87d9975
---

# Loop Discipline

> Scripts are append-on-exit + cache-tiered; the LLM controller treats them as transactional black boxes. This is the full grammar that `team.processing/SKILL.md` references (T13); keep the skill subsection to ≤20 lines.

## 1. The Loop

The controller invokes a producer script, consumes the result (stdout for transient; snapshot file for persistent), and decides the next action from the exit code.

Example, session start: `gh-fetch.sh --advisor kai-cto` checks the cached snapshot `<advisor-vault>/snapshots/gh/kai-cto.md` (TTL 900s via `snapshot_is_stale`). Fresh → exit 0. Stale → it takes the lock, fetches via `gh issue list`, writes atomically via `snapshot_write`, exit 2. Then `briefing-build.sh kai-cto` reads the snapshot file from disk (it never calls `gh`; see `read_gh_cache`) and writes `briefings/kai-cto.md`.

## 2. Exit Code Contract

Spec 076 acceptance criterion B8. **All producer scripts MUST follow this table.**

| Code | Meaning | Caller action |
|------|---------|---------------|
| `0` | Success — cache hit, no work done | Proceed with cached data |
| `2` | Success — refreshed, work was done | Proceed with fresh data |
| `3` | Stale + refresh failed (external dep unreachable, or TTL exhausted and caller forced refresh) | Log + defer or use stale data with warning |
| `1` | Error — invalid input, IO failure, lock timeout, schema mismatch | Abort or escalate |

Refresh is 2, not 0, so callers can invalidate downstream caches. `run_log_append` is called on **every** exit path via the EXIT trap and records the exit code in the JSONL row.

## 3. Refresh-and-Retry Branch (exit 3)

When a producer exits 3 the consumer picks a policy. Check the upstream exit code before consuming its output file.

| Policy | When to apply |
|--------|--------------|
| **(a) Use stale data with warning** | Non-blocking step; stale data beats nothing. E.g. `read_gh_cache` logs `INFO: gh-cache stale … — consider rerunning gh-fetch.sh` to stderr and returns cached rows |
| **(b) Defer the operation** | The step is gating and stale data would silently corrupt output: abort the action, retry next session |
| **(c) Escalate** | P0-level data dependency: surface to user immediately, refuse to proceed |

## 4. p0 Blocking Semantics

`audit-finding` entries (written by `resolve-finding.sh`) carry a `priority` field in YAML frontmatter.

| Priority | Behavior |
|----------|---------|
| `p0` | **Blocks progress.** The calling skill MUST surface the finding and refuse to proceed past the next mutation step. Unblock only with an explicit `--ack-finding <id>`, or resolve the finding (move file to `closed/`). |
| `p1` | Surface + warn. May proceed but must note the finding in its response. |
| `p2` | Surface only; no gate. |

Lifecycle skills grep open findings' frontmatter for `priority: p0` before any mutating step. `--ack-finding <id>` records an acknowledgment timestamp in the finding file without closing it.

## 5. Composition Rules (Teaser)

Scripts chain producer → consumer (`gh-fetch.sh → briefing-build.sh → output`), each enforcing its own exit-code contract. Callers MAY short-circuit on upstream exit 1; upstream exit 3 is handled by policy (a/b/c) at each consumer. Full composition grammar (pipelines, branches, parallel dispatch) is deferred to **spec 078**.

## 6. Per-Session Namespacing

When two sessions overlap on one advisor's vault (parallel dispatches, worktrees), the optional `query`/`result` envelopes carry `session_id` in YAML frontmatter (e.g. `kai-cto-20260516T163000Z`) so neither overwrites the other's intermediate results. Envelopes live in a per-session temp path derived from it; they are not committed and are cleaned up at session end. Persistent snapshots are session-agnostic: `snapshot_write` uses atomic `mv -f`, last writer wins.

## 7. Flowchart

```mermaid
flowchart TD
    invoke[Invoke producer] -->|IO / arg error| err[exit 1]
    invoke --> fresh{snapshot_is_stale?}
    fresh -->|no| hit[exit 0: use cache]
    fresh -->|yes| lock[with_lock, bounded 5–10s timeout]
    lock -->|timeout| err
    lock --> recheck{Still stale?}
    recheck -->|no| hit
    recheck -->|yes| fetch[Fetch external dep]
    fetch -->|ok| done2[snapshot_write, exit 2]
    fetch -->|failed| exit3[exit 3: consumer policy a / b / c]
```

## 8. Verification Checklist

**Producer (e.g. gh-fetch.sh, git-fetch.sh):**

- [ ] Sources `lib/snapshot.sh` and `lib/run-log.sh`
- [ ] Sets `exit_code` before any early-exit path; EXIT trap calls `run_log_append` with `"$exit_code"`
- [ ] Returns only `{0, 1, 2, 3}`
- [ ] Cache-hit path exits 0 without acquiring the lock
- [ ] Double-checks after lock acquisition before fetching
- [ ] Uses `snapshot_write` (atomic `mv -f`), never writes the final path directly
- [ ] Takes the lock via `with_lock(lock_path_for(target), timeout=N)`, which releases on every path including exceptions

**Consumer (e.g. briefing-build.sh):**

- [ ] Does NOT call `gh` or external deps directly — delegates to producer
- [ ] Distinguishes exit 0 from 2 when downstream invalidation is needed
- [ ] Implements an explicit policy for exit 3; never silently ignores it
- [ ] Checks for open p0 `audit-finding` entries before any mutating step
- [ ] Passes `session_id` in envelope frontmatter when running in parallel on the same vault

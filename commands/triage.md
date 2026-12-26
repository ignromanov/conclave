---
description: >-
  Works through the backlog of accumulated work reviews — groups duplicates, decides what is
  accepted, rejected or deferred, opens GitHub issues for the accepted items, and archives what
  is resolved. Use when /conclave:start reports that triage is due.
---

!`cat ${CLAUDE_PLUGIN_ROOT}/skills/advisor-contracts/references/feedback-protocol.md`

# /conclave:triage — Cadence Triage Pipeline

> **Run by the facilitator role + Forge**, when `/conclave:start` reports that triage is due. Pure
> cadence: no mid-week run for a single "urgent" item; tell the user about a live blocker directly.

The clock is the timestamp in `_index/last-triage`, which only Step 6 writes. An existing but empty
marker means no triage has ever completed.

Commands run from the engine's CODE root (the directory that holds `engine/`), with `CONCLAVE_AI_ROOT`
naming the DATA root. `TRIAGE` below stands for:

```bash
cd "${CLAUDE_PLUGIN_ROOT:-${CONCLAVE_ENGINE_ROOT%/engine}}" && export CONCLAVE_AI_ROOT="<DATA root>"
uv run --project engine/scripts/feedback python engine/scripts/feedback/feedback_triage.py
```

## Six-step triage pipeline

### Step 0 — Validation gate (automatic)

Every subcommand reads and validates all reviews first.

- `DROPPED N author-complete reviews (schema-invalid): <paths>` → those reviews are skipped, and every
  count printed after that line is short by N. Fix the files (`schema.py`), run
  `feedback_emit.py --finalize <path>` on each, re-run. Never edit the index.
- `ERROR: triage aborted` → something it could not account for (unreadable file, lock). Fix and re-run.

### Step 1 — Run the dedup digest

`TRIAGE --digest --status open` — without `--status open` it renders every row ever filed. `--json` adds
the `feedback_id` / `item_id` pairs Step 3 needs. Duplicates by `fingerprint` raise `hit_count`.

Columns: **WHAT** (`observation` + `location`), **WHY** (`category` + `layer`), **URGENCY**
(`severity` × `frequency` + `hit_count`). `critical` sorts first.

### Step 2 — Classify each cluster

| Decision | Meaning |
|----------|---------|
| `accepted` | Actionable, worth a fix. Assign an owner by `feedback-protocol.md` §Routing |
| `rejected` | Not actionable, or already covered elsewhere |
| `deferred` | Valid but not this sprint; re-surfaces next triage |
| `acknowledged` | Valid with nothing to fix: the only verdict for `positive` and `near-miss`. No owner, no issue, no predicate |

Do not accept everything to shorten the digest: the acceptance rate is the quality signal.

### Step 2.5 — Attach the closing condition BEFORE you accept

Step 3 refuses `accepted` for an item with neither a `verify:` predicate nor a `verify_waiver:`. The
Step 3.5 sweep can close only what this step attached.

```bash
PYTHONPATH=engine/scripts \
  uv run --project engine/scripts/feedback \
  python engine/scripts/feedback/feedback_verify.py \
  --set-verify <feedback_id> <item_id> <kind> --file <path> --pattern <regex> \
  [--root project|code]
```

| kind | resolved when | use for |
|------|---------------|---------|
| `file-contains` | `--file` exists and `--pattern` is **present** | the fix leaves a marker: a function, a flag, best of all the regression test's name |
| `grep-absent` | `--file` exists and `--pattern` is **gone** | the offending line is deleted or rewritten |
| `file-absent` | `--path` no longer exists | the whole file is the defect |

- **Write it against the fix, not the symptom**: `grep-absent` on a line any refactor would move closes
  the item with nothing fixed.
- **`--root code` for every engine target** (`engine/scripts/...`, `commands/...`, `skills/...`); the
  default `project` is for DATA paths and the instance's own source. In plugin mode the wrong root is
  refused as `cannot be evaluated`.
- Refused because it **already passes** → the predicate is wrong, or the item is resolved: use
  `--set ... resolved`, or `--force` to let the sweep close it on the record.
- Refused because it **cannot be evaluated** → fix the path or the root.

**No mechanical predicate possible** (a judgement call, a naming decision) → record why, on the
accepting call itself; never hand-edit finalized frontmatter:
`TRIAGE --set <feedback_id> <item_id> accepted --waiver "no file-readable oracle: <why>"`

**The deriver gives a shortlist, not predicates to attach.** It prints ready `--set-verify` lines for
the cheapest ~10% of the backlog, and most of them are wrong:

```bash
PYTHONPATH=engine/scripts:engine/scripts/feedback \
  python3 engine/scripts/feedback/predicate_derive.py
```

Reject a candidate and write the predicate by hand when:

- **Wrong file** — the fix will not put this exact literal into this exact file.
- **`<placeholder>`** — the literal has angle brackets; it never appears verbatim in real code.
- **Inverted verb** — the sentence says *remove / drop / replace*; that needs `grep-absent`.

### Step 3 — Write status + owner back to review files

`TRIAGE --set <feedback_id> <item_id> <accepted|rejected|deferred|acknowledged> [--owner <advisor-id>]`

One item per call; re-passing an item's current status is allowed. Batching in zsh: `status` is a
read-only variable and unquoted expansions do not split, so:

```bash
# every `accepted` row must already carry a predicate from Step 2.5
while read -r fb item state; do
  [ -z "$fb" ] && continue
  uv run --project engine/scripts/feedback \
    python engine/scripts/feedback/feedback_triage.py --set "$fb" "$item" "$state"
done <<'ROWS'
fb-1780599200-e77a3b it-1 accepted
ROWS
```

`resolved` stamps `resolved_at`; `resolved_at − created` is the loop's MTTR.

### Step 3.5 — Self-healing verify pass (spec 093)

From a **clean tree**: any modified file holds back every item whose predicate reads it. Dry-run, review,
then `--apply`:

```bash
PYTHONPATH=engine/scripts \
  uv run --project engine/scripts/feedback \
  python engine/scripts/feedback/feedback_verify.py [--apply]
```

- **auto-close** — the predicate passes and the evidence is in the shipped ref; `--apply` resolves it.
- **held-unshipped** — passes on disk, but the file differs from the ref. Not closed: it closes itself on
  the first sweep after the work ships.
- **candidates** (`_verify/verify-candidates-<date>.md`) — judge each: is the fix on disk? If confirmed,
  `TRIAGE --set <feedback_id> <item_id> resolved`.
- **nominations** (`ops/feedback/nominations/<slug>-<fingerprint>.md`) — recurring clusters for
  Forge-evolve; Forge assigns the target and the operator approves each. Existing files are never
  rewritten.
- **broken** — the predicate can no longer be evaluated: fix it.

### Step 4 — Open GH Issues for accepted items

**First, look for an existing issue:**

```bash
gh api "repos/<code-repo>/issues?state=open&per_page=100" --paginate \
  --jq '.[] | select(.pull_request | not) | {number, title, body, labels: [.labels[].name]}' \
  > /tmp/open-issues.jsonl
```

Always name `<code-repo>`: issues live in the **CODE** repo, and from `.conclave/` an unscoped query
returns an empty list that reads as "no duplicates". Match **by root cause, read from the issue body**,
not by title: would fixing that issue, as it describes the work, also fix this item? Yes → bind to it
and open nothing. Overlap only → open a new one and cross-reference.

```bash
gh api repos/<code-repo>/issues --jq .html_url \
  -f title="<observation, ≤ 72 chars>" \
  -f body="$(cat <<'EOF'
**Source:** ops/feedback/<date>/<agent>-<session>.md · item <item_id>
**Category / Layer:** <category> / <layer>
**Severity:** <severity> · **Frequency:** <frequency>
**Observation:** <observation>
**Suggested fix:** <suggested_fix>
**Evidence:** <evidence>
EOF
)" \
  -f "labels[]=feedback" -f "labels[]=agent-infra" -f "labels[]=<priority>" -f "labels[]=advisor:<owner>"
```

`<priority>` is `p1` for `high` or `critical` severity, else `p2`. A `layer` value is not a label.

**Bind the issue back to the item**, or the next triage re-accepts it as new:
`TRIAGE --set <feedback_id> <item_id> accepted --owner <owner> --issue <N>`

`--set` refuses to overwrite a legacy owner of the form `<name>:#<n>` while the item has no `issue:`;
migrate it in one write with `--owner <name> --issue <n>`.

### Step 5 — Archive resolved reviews

After all `--set` calls, never before:

```bash
uv run --project engine/scripts/feedback \
  python engine/scripts/feedback/feedback_archive.py [--note "triage YYYY-MM-DD"]
```

A fully closed review moves to `_archive/YYYY-MM.jsonl`, its `.md` is removed, and `hot.md` gets one
line. In a partly closed one, the closed items are archived individually and the file stays intact.

### Step 6 — Record that the triage completed

`TRIAGE --complete-triage` — last, once per session, never per item. Skipped, the notice stays due.

## Monthly: zombie pass

Forge runs it once a month. `TRIAGE --monthly` lists items `open` or `deferred` for over 90 days, plus every `accepted` item with
no predicate, waiver or issue link. It writes nothing. For each: advance, reject what is truly no longer
applicable (never to clear the backlog), or defer again with a note. After three monthly passes, promote
it to a spec or close it.

## Check triage status without running a triage

`TRIAGE --check` prints `triage_due`, `open_items`, `new_reviews` and `days_since`, and changes nothing.
Due means `days_since > 7` or `new_reviews >= 15`.

## Summary format

```
▍ {persona-emoji} {advisor} · feedback-triage · <date>
▍
▍ **reviews**       <N> reviewed · <N> clusters after dedup
▍ **accepted**      <N> items → GH Issues opened: AI#N, AI#N
▍ **rejected**      <N> items
▍ **deferred**      <N> items
▍ **archived**      <N> reviews moved to _archive/
▍ **mttr-signal**   oldest open item: <age> days (fb-<id>)   ← only when > 14 days
```

Omit rows with zero counts.

"""engine/cmd/status.py — adapter for `engine status` (GH#57).

The projection's I/O lives here, in the adapter, so `enginelib/status/` stays pure and
the sanctioned layering (briefing -> enginelib, never back) is not bent to reach a
data source. What this command PRINTS is fixed by `state-report.md` v1.0; this module
gathers and hands off, it does not decide the display.

**Scope defaults to the instance.** The question the issue was filed against — "what is
going on" — is an instance question, and an advisor default would reproduce at the CLI
the exact defect this projection exists to retire: `p0.py` is titled "Global p0
blockers" and reads one advisor's cache, so a p0 on another advisor renders as none.
`--advisor <id>` narrows; nothing widens by accident.

Unwired sources are declared `Absent` with a reason rather than counted as zero
(rule 6), which is what lets this ship incrementally without lying: a slot that is not
yet connected says so in words, and the operator can tell it from a real zero.
"""
from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta


def _freshness(axis, policy, last_movement, now):
    """One axis's freshness as EVIDENCE: its verdict and, when it has one, its age.

    Rule 7a, B3. Built here rather than in the printer because the age is a measurement
    and the printer may only word it; built here rather than inside `Staleness` because
    that type is pure policy and has no business holding a clock reading. The invariant
    `age is present iff the axis could be evaluated` is enforced by `Freshness` itself,
    so a caller that assesses one timestamp and reports another cannot construct it.
    """
    from enginelib.status.model import Freshness

    verdict = policy.assess(last_movement, now)
    return Freshness(
        axis=axis,
        verdict=verdict,
        age=None if last_movement is None else now - last_movement,
    )


def _handoffs_section(repo_root):
    """Open handoffs, instance-wide, with staleness from the newest MOVEMENT."""
    from briefing.scans import interrupted
    from enginelib.status.model import Absent, Count, Phrase, SectionResult, Staleness

    handoffs_dir = repo_root / "ops" / "handoffs"
    if not handoffs_dir.is_dir():
        return SectionResult(
            name=Phrase("slot.handoffs"),
            measurement=Absent(
                reason=Phrase("absent.handoffs_dir", {"dir": handoffs_dir.name})
            ),
            verdict="unknown",
        )

    ctx = _stub_ctx(repo_root)
    rows = interrupted.collect(ctx)
    newest = None
    if rows:
        newest = max(
            datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC) for _, day, _ in rows
        )
    policy = Staleness(warn_after=timedelta(days=7), error_after=timedelta(days=30))
    fresh = _freshness("movement", policy, newest, datetime.now(UTC))
    return SectionResult(
        name=Phrase("slot.handoffs"),
        measurement=Count(
            value=len(rows),
            noun=Phrase("noun.handoffs"),
            proof=Phrase("proof.handoffs"),
        ),
        verdict=fresh.verdict,
        # No `severity`: how many handoffs are open is not a number this projection has
        # a threshold for, and rule 7a's escape hatch is for exactly that. What the slot
        # DOES know is how long the queue has sat, and that now travels as words.
        freshness=(fresh,),
        rows=tuple(rows),
    )


def _feedback_section(repo_root):
    """Feedback notebook: how much of the intake is resolved.

    The population is the union of both registers, not the index alone (GH#294).
    `feedback_archive` takes every terminal item OUT of the index — by `archived_at`
    stamp, and for a wholly-closed review by unlinking its markdown — so counting
    `resolved` inside the index asks for the one status that register cannot hold.
    `feedback.census` owns the ledger's three row shapes; this adapter only renders.
    """
    from enginelib.status.model import Absent, Count, Phrase, SectionResult
    from feedback.census import PROOF, read_intake

    feedback_root = repo_root / "ops" / "feedback"
    if not (feedback_root / "_index" / "index.jsonl").is_file():
        return SectionResult(
            name=Phrase("slot.feedback"),
            measurement=Absent(reason=Phrase("absent.feedback_index")),
            verdict="unknown",
        )

    intake = read_intake(feedback_root)
    return SectionResult(
        name=Phrase("slot.feedback"),
        measurement=Count(
            value=intake.resolved, of=intake.total,
            noun=Phrase("noun.feedback"),
            # `census.PROOF` is two paths and a set operator — nothing to translate,
            # and copying it into each catalog is how it would drift from its producer.
            proof=Phrase("proof.literal", {"text": PROOF}),
        ),
        # A real zero over a real population is news; the old `resolved == 0` trigger
        # fired on the defect itself and so warned every single run.
        #
        # This condition has always been about the CONTENT — nothing resolved, out of a
        # real population — and it was expressed as `stale_warn` only because until
        # rules 7a/7b there was one enum for both axes. Moving it is a re-typing of an
        # existing, already-defended judgment, not a new threshold: what `131 of 489`
        # should be is genuinely unknown and stays `None`, per the ruling's own
        # "add thresholds one at a time with evidence; do not backfill".
        severity="warn" if intake.total and intake.resolved == 0 else None,
    )


# gh-cache snapshots are written per advisor on a 900s TTL. Two thresholds over the
# OLDEST snapshot in the union: one TTL is "the picture is due a refresh", four is
# "this is no longer a current view of GitHub". Both derived from the producer's own
# constant rather than chosen, so they move when it moves.
_SNAPSHOT_WARN = timedelta(seconds=900)
_SNAPSHOT_ERROR = timedelta(seconds=900 * 4)

# Rule 7's axis: how long since the queue itself MOVED. A queue read every session
# and touched by nobody is fresh by snapshot age and dead by this one.
_MOVEMENT_WARN = timedelta(days=7)
_MOVEMENT_ERROR = timedelta(days=30)


def _gh_sections(repo_root):
    """The two gh-cache sections, assembled instance-wide by walking the roster.

    Instance scope here is an ITERATION over advisors, not a widened read, and the
    difference is the whole of plan 057 T7. A widened read returns one number and
    can say nothing about the caches behind it; walking the roster yields one shard
    per advisor, each carrying its own capture time, so the union can report that it
    is a mosaic of five different moments — and refuse to look authoritative when one
    of them never reported at all.

    The roster is `lifecycle_advisors`, NOT `known_advisors`. The neighbouring
    docstring in `enginelib.advisors` says to enumerate on `known_advisors`, and that
    advice is right for its question ("who was hired") and wrong for this one ("whose
    work is in the pool"): `known_advisors` excludes forge-chro as META, and measured
    on this instance 2026-09-09 forge-chro holds 73 of the 137 cached issues. A
    projection built on it would print 64 and call itself instance-wide, which is the
    §2 defect one layer up.
    """
    from briefing.scans import p0, queue
    from briefing.scans._gh_cache import captured_at
    from enginelib.advisors import lifecycle_advisors
    from enginelib.status.model import Phrase
    from enginelib.status.reduce import MissingShard, Shard

    queue_shards: list = []
    p0_shards: list = []
    newest_move: datetime | None = None

    for advisor in sorted(lifecycle_advisors(repo_root)):
        ctx = _stub_ctx(repo_root, advisor=advisor)
        stamp = captured_at(ctx.gh_cache_dir / f"{advisor}.md")
        if stamp is None:
            # No snapshot is not an empty queue. `queue.collect` returns [] for both a
            # missing cache and a cache holding zero items, so the file's own stamp is
            # what separates them — which is why this branch reads the stamp first and
            # does not call collect() at all.
            reason = Phrase("shard.no_snapshot", {"advisor": advisor})
            queue_shards.append(MissingShard(key=advisor, reason=reason))
            p0_shards.append(MissingShard(key=advisor, reason=reason))
            continue

        items = queue.collect(ctx)
        queue_shards.append(
            Shard(
                key=advisor, captured_at=stamp,
                identities=tuple(queue.issue_identity(i) for i in items),
            )
        )
        p0_shards.append(
            Shard(
                key=advisor, captured_at=stamp,
                identities=tuple(queue.issue_identity(i) for i in p0.select(items)),
            )
        )
        for item in items:
            moved = _parse_gh_time(item.get("updatedAt", ""))
            if moved is not None and (newest_move is None or moved > newest_move):
                newest_move = moved

    return (
        _mosaic_section(
            name=Phrase("slot.queue"), noun=Phrase("noun.queue", {"floor": ""}),
            shards=queue_shards, newest_move=newest_move,
            # No threshold. How many issues are open is a number, not a judgment, and
            # inventing a line above which it becomes a warning would be the same error
            # one layer up from the one rules 7a/7b were written against.
            judge=lambda _total: None,
        ),
        _mosaic_section(
            name=Phrase("slot.p0"), noun=Phrase("noun.p0", {"floor": ""}),
            shards=p0_shards, newest_move=newest_move,
            # The one threshold this slot self-evidently has: a p0 is by definition a
            # blocker, so any is `error` and none is `ok`. Stating the zero rather than
            # leaving it `None` is rule 3 — success in words — and it is the row that
            # rendered `✗ 0 p0 blockers` for as long as freshness owned the glyph.
            judge=lambda total: "error" if total else "ok",
        ),
    )


def _parse_gh_time(value: str) -> datetime | None:
    """gh's ISO-8601 with a Z suffix, or None on anything unparsable."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _mosaic_section(*, name, noun, shards, newest_move, judge):
    """One section over a mosaic, judged on both of its axes — separately (rule 7a).

    `judge` takes the mosaic's total and returns this slot's content severity, or
    `None` where the slot has no threshold it can defend. It is a parameter rather than
    a branch on `name` because the two mosaics differ in exactly this and in nothing
    else, and a `if name == "p0"` here would put a display judgment inside the
    assembler where no printer could see it.
    """
    from enginelib.status.model import Absent, Count, Phrase, SectionResult, Staleness
    from enginelib.status.reduce import combine_shards, worst_verdict

    mosaic = combine_shards(shards)
    if mosaic.nothing_reported:
        keys: object = ", ".join(s.key for s in mosaic.missing)
        if not keys:
            keys = Phrase("absent.roster_empty")
        return SectionResult(
            name=name,
            measurement=Absent(reason=Phrase("absent.mosaic_none", {"keys": keys})),
            verdict="unknown",
        )

    now = datetime.now(UTC)
    # Both axes, kept as evidence rather than collapsed into the glyph. This is the pair
    # that produced `✗ p0 — 0 p0 blockers`: `worst_verdict` over two STALENESS readings,
    # mapped onto a glyph set that means content severity.
    freshness = (
        _freshness(
            "snapshot",
            Staleness(warn_after=_SNAPSHOT_WARN, error_after=_SNAPSHOT_ERROR),
            mosaic.oldest, now,
        ),
        _freshness(
            "movement",
            Staleness(warn_after=_MOVEMENT_WARN, error_after=_MOVEMENT_ERROR),
            newest_move, now,
        ),
    )
    verdicts = [f.verdict for f in freshness]
    if mosaic.is_floor:
        # An incomplete union is uncertainty, not a smaller number. Rule 2 ranks
        # uncertainty above known-bad, and `worst_verdict` makes that the outcome.
        # It stays on the ORDERING axis: the floor is already stated in the noun, so
        # the glyph would be saying it a second time, and it is not a content verdict.
        verdicts.append("unknown")

    # The floor is stated where the number is READ, so it is a parameter of the noun
    # rather than a string concatenated onto it: a catalog that needs the clause
    # elsewhere in the cell — or a different clause entirely — moves it in `suffix.floor`.
    noun = Phrase(
        noun.key,
        {**noun.params, "floor": Phrase("suffix.floor") if mosaic.is_floor else ""},
    )
    stamp = mosaic.oldest.strftime("%H:%MZ") if mosaic.oldest else "—"
    tail: object = ""
    if mosaic.missing:
        tail = Phrase(
            "proof.mosaic_missing",
            {"keys": ", ".join(s.key for s in mosaic.missing)},
        )
    proof = Phrase(
        "proof.mosaic",
        {
            "keys": ",".join(mosaic.reporting),
            "count": len(mosaic.reporting),
            "stamp": stamp,
            "tail": tail,
        },
    )

    return SectionResult(
        name=name,
        measurement=Count(value=mosaic.total, noun=noun, proof=proof),
        verdict=worst_verdict(*verdicts),
        severity=judge(mosaic.total),
        freshness=freshness,
    )


def _stub_ctx(repo_root, advisor: str | None = None):
    """A ScanCtx for this projection: instance-wide by default, one advisor on request.

    Two callers, two scopes. The advisor-blind sections are read once with
    `scope="instance"`; the advisor-KEYED ones (the gh-cache mosaics) are read once per
    roster member, because no file holds their union — see plan 057 §11.

    Until T3 this function took `advisor: str = ""` and relied on the empty string being
    inert for the sections it fed. That was a property of those two sections, not of the
    layer: the scans that DO read the field answer `advisor=""` by matching nothing, so
    the same call widens for some sections and empties for others, indistinguishably.
    `scope` is now explicit and the contradictions are rejected at construction.
    """
    from pathlib import Path

    from briefing.scans import ScanCtx

    return ScanCtx(
        advisor=advisor,
        short_name=advisor.split("-")[0] if advisor else "",
        scope="advisor" if advisor else "instance",
        repo_root=repo_root,
        decisions_dir=repo_root / "agent-memory" / "advisors" / "decisions",
        sessions_dir=repo_root / "agent-memory" / "advisors" / "sessions",
        mentions_dir=repo_root / "agent-memory" / "advisors" / "mentions",
        gh_cache_dir=repo_root / "agent-memory" / "gh-cache",
        personality_path=Path("/dev/null"),
        project_root=repo_root, plans_dir=repo_root / ".claude" / "plans",
    )


# ---------------------------------------------------------------------------
# Branches × PR state (plan 057 T9)
# ---------------------------------------------------------------------------
#
# The gathering half of the join. Every signal below is measured here and handed to
# `enginelib.status.branches`, which rules on it and imports nothing — GH#106's edge
# runs briefing -> enginelib and never back, and a subprocess call in the pure core
# would bend it for a data source.
#
# Read-only by construction. Step 4 opens with `git fetch --prune origin`, which is
# right for a session-start audit and wrong here: a projection that writes refs in
# order to measure them is not a read-model, and the `--prune` is exactly what would
# hide the stale-tracking-ref finding by repairing it unannounced.

_GH_PR_LIMIT = 300


def _git(root, *args, timeout: int = 15) -> str | None:
    """git in `root`; `None` on any failure, the output otherwise.

    `None` and `""` are different answers and both occur: `for-each-ref` over a repo
    with no branches succeeds and prints nothing, while the same call in a directory
    that is not a repository fails. Collapsing them renders "not a git repository" as
    "no branches" — rule 6, one layer below the printer.
    """
    import subprocess

    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(root), capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def _default_branch(root) -> str | None:
    """The default branch, derived the way Step 4 and `doctor._default_branch` derive it."""
    out = _git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if out and out.strip():
        return out.strip().split("/", 1)[-1]
    for candidate in ("master", "main"):
        if _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{candidate}") is not None:
            return candidate
    return None


def _gh_pull_requests(root):
    """Every PR of the CODE repo as `(head branch, PullRequest)`, or None if gh cannot say.

    ONE bounded call, for Step 4's own reason: "a `gh pr list` per branch is N
    round-trips at every session start, and the audit that is slow is the audit that
    gets skipped." `--limit` is separately required of every gh call site by
    `tests/test_gh_query_bounds.py`, because an unbounded list silently truncates.

    `headRefOid` is the field this whole task turns on: GitHub freezes it at the merged
    commit, so it survives anything pushed to the branch afterwards.
    """
    import json
    import subprocess

    from enginelib.gh import REST_PR_ROW
    from enginelib.status.branches import PullRequest

    def run(args: list[str]) -> str | None:
        try:
            proc = subprocess.run(
                ["gh", *args], cwd=str(root), capture_output=True, text=True, timeout=60,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return proc.stdout if proc.returncode == 0 else None

    try:
        listed = run([
            "pr", "list", "--state", "all", "--limit", str(_GH_PR_LIMIT),
            "--json", "number,state,headRefName,headRefOid",
        ])
        if listed is not None:
            payload = json.loads(listed or "[]")
        else:
            # `gh pr list` is GraphQL, which a cloud session refuses. gh fills {owner}/{repo}
            # from the checkout's remote.
            listed = run([
                "api", "repos/{owner}/{repo}/pulls", "--method", "GET", "--paginate",
                "-f", "state=all", "-f", "per_page=100", "--jq", REST_PR_ROW,
            ])
            if listed is None:
                return None
            payload = [json.loads(line) for line in listed.splitlines() if line][:_GH_PR_LIMIT]
    except json.JSONDecodeError:
        return None

    out = []
    for row in payload:
        state = row.get("state")
        if state not in ("OPEN", "MERGED", "CLOSED"):
            continue
        out.append((
            row.get("headRefName", ""),
            PullRequest(
                number=int(row.get("number", 0)),
                state=state,
                head_oid=row.get("headRefOid", "") or "",
            ),
        ))
    return out


def _remote_heads(root) -> set[str] | None:
    """Branch names the SERVER holds right now, or None when it could not be asked.

    `ls-remote` and not `refs/remotes/origin/*`: the latter is a cache written by the
    last fetch, and it outlives the branch it names. Measured 2026-09-14 on this
    instance — a tracking ref survived its branch's deletion, `git status` reported
    "ahead 8" against it, and the push that followed recreated the branch on the server.
    """
    out = _git(root, "ls-remote", "--heads", "origin", timeout=30)
    if out is None:
        return None
    names = set()
    for line in out.splitlines():
        _, sep, ref = line.partition("refs/heads/")
        if sep:
            names.add(ref.strip())
    return names


def _worktree_branches(root) -> set[str]:
    """Branches with a worktree checked out — Step 4's "second join", the cleanup half."""
    out = _git(root, "worktree", "list", "--porcelain") or ""
    return {
        line.split("refs/heads/", 1)[1].strip()
        for line in out.splitlines()
        if line.startswith("branch ") and "refs/heads/" in line
    }


def _cached_remote_refs(root) -> set[str]:
    """What this repository BELIEVES the server has. The belief is what can be stale."""
    out = _git(root, "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin") or ""
    names = set()
    for line in out.splitlines():
        short = line.strip()
        if short.startswith("origin/") and short != "origin/HEAD":
            names.add(short.split("/", 1)[1])
    return names


def _branch_facts(root, prs, remote_heads):
    """One `BranchFact` per local branch that could be residue. None if `root` is no repo."""
    from datetime import datetime

    from enginelib.status.branches import LONG_LIVED, BranchFact

    default = _default_branch(root)
    listing = _git(
        root, "for-each-ref",
        "--format=%(refname:short)\t%(committerdate:iso-strict)", "refs/heads",
    )
    if default is None or listing is None:
        return None

    # Compare against the ref that RECEIVED the merge. Step 4: `git fetch` advances
    # origin/<default> and not the local branch of the same name, so comparing against
    # the local one reports every branch merged since as unshipped — precisely the
    # branches most likely to be removable.
    base = f"origin/{default}"
    if _git(root, "rev-parse", "--verify", "--quiet", base) is None:
        base = default

    kept = LONG_LIVED | {default}
    worktrees = _worktree_branches(root)
    cached = _cached_remote_refs(root)
    by_ref: dict[str, list] = {}
    for ref, pr in prs:
        by_ref.setdefault(ref, []).append(pr)

    facts = []
    for line in listing.splitlines():
        name, _, stamp = line.partition("\t")
        name = name.strip()
        if not name or name in kept:
            continue
        try:
            last_commit = datetime.fromisoformat(stamp.strip())
        except ValueError:
            continue

        cherry = _git(root, "cherry", base, name)
        unshipped = (
            None if cherry is None
            else sum(1 for ln in cherry.splitlines() if ln.startswith("+"))
        )

        branch_prs = tuple(sorted(by_ref.get(name, ()), key=lambda p: p.number))
        merged = next((p for p in branch_prs if p.state == "MERGED"), None)
        beyond = None
        if merged is not None and merged.head_oid:
            counted = _git(root, "rev-list", "--count", f"{merged.head_oid}..{name}")
            if counted is not None and counted.strip().isdigit():
                beyond = int(counted.strip())

        if remote_heads is None:
            remote = None
        elif name in remote_heads:
            remote = "present"
        elif name in cached:
            remote = "gone"
        else:
            remote = "never_pushed"

        facts.append(
            BranchFact(
                name=name, unshipped=unshipped, last_commit=last_commit,
                has_worktree=name in worktrees, prs=branch_prs,
                beyond_merge=beyond, remote=remote,
            )
        )
    return facts


def _branches_section(root):
    """The branch slot: local branches joined against PR state, ruled on, counted."""
    from enginelib.status.branches import join, needs_action, section_severity, section_verdict
    from enginelib.status.model import Absent, Count, Phrase, SectionResult

    name = Phrase("slot.branches")
    prs = _gh_pull_requests(root)
    if prs is None:
        return SectionResult(
            name=name,
            measurement=Absent(reason=Phrase("absent.branches_gh")),
            verdict="unknown",
        )

    remote_heads = _remote_heads(root)
    facts = _branch_facts(root, prs, remote_heads)
    if facts is None:
        return SectionResult(
            name=name,
            measurement=Absent(reason=Phrase("absent.branches_git", {"root": root})),
            verdict="unknown",
        )

    rows = join(facts, datetime.now(UTC))
    proof = Phrase(
        "proof.branches",
        {
            "limit": _GH_PR_LIMIT,
            "tail": "" if remote_heads is not None else Phrase("proof.branches_no_remote"),
        },
    )

    return SectionResult(
        name=name,
        measurement=Count(
            value=len(needs_action(rows)), of=len(rows),
            noun=Phrase("noun.branches"), proof=proof,
        ),
        verdict=section_verdict(rows),
        # The slot rule 7a names as having a defensible threshold: a branch requiring
        # action IS a deviation. No freshness axis — `git for-each-ref` and `ls-remote`
        # are read live, so there is no snapshot whose age a reader would discount.
        severity=section_severity(rows),
        rows=tuple(rows),
    )


# ---------------------------------------------------------------------------
# Spec acceptance (plan 057 T10)
# ---------------------------------------------------------------------------


def _specs_section(repo_root):
    """The specs slot: how much of the corpus the acceptance instrument can read at all.

    The number this row carries is deliberately NOT "specs done". Measured here
    2026-09-15: of 31 specs, 8 carry a countable acceptance block, 11 declare
    acceptance and list nothing under it, 9 declare no acceptance heading, and 3 carry
    no ownership field — so 23 of 31 have no computable state, and twelve of those
    appear in no spec projection at all. A row reading "3 of 8 done" would be a true
    sentence about a quarter of the corpus rendered as a sentence about the corpus.

    That is spec 109's failure at instance scale: its plan declared no predicate, the
    scan could say only `unverifiable`, and two advisors read `unverifiable` as
    not-done for 37 days while the work was finished. So the fraction on the glance
    line is *reach* — how much the instrument can speak about — and the classes are
    one hop away in the proof, per rule 5.

    **The denominator is measured independently of the scan it reports on.** Counting
    `spec.md` on disk and comparing against the partition is what makes the acceptance
    criterion reachable: delete the scan's call site and this renders `—` with a
    reason naming the gap, never a `0` that reads like an empty corpus.
    """
    from briefing.scans import spec_progress
    from enginelib.status.model import Absent, Count, Phrase, SectionResult
    from enginelib.status.specs import tally

    name = Phrase("slot.specs")
    specs_root = repo_root / "ops" / "specs"
    if not specs_root.is_dir():
        return SectionResult(
            name=name,
            measurement=Absent(reason=Phrase("absent.specs_dir", {"dir": specs_root.name})),
            verdict="unknown",
        )

    on_disk = len(list(specs_root.glob("*/spec.md")))
    rows = spec_progress.collect(_stub_ctx(repo_root))
    counted = tally(rows)

    if counted.total != on_disk:
        # Not a smaller number — a different question answered. The scan reached fewer
        # specs than the directory holds, so every ratio built on it is over an
        # unstated subset, and rule 2 ranks that uncertainty above any known-bad count.
        return SectionResult(
            name=name,
            measurement=Absent(
                reason=Phrase(
                    "absent.specs_short_scan",
                    {"scanned": counted.total, "on_disk": on_disk},
                )
            ),
            verdict="unknown",
        )

    return SectionResult(
        name=name,
        measurement=Count(
            value=counted.measured,
            of=counted.total,
            noun=Phrase("noun.specs"),
            # The partition arrives as counts; `proof.specs` is where it becomes a
            # clause, so its wording, separators and order are the surface's to choose.
            proof=Phrase("proof.specs", counted.proof_breakdown()),
        ),
        # No staleness axis, on purpose. Rule 7's thresholds are for a QUEUE, and a
        # spec that has not moved in a month is usually one that is finished; a
        # movement threshold here would warn on every run, which is the trigger
        # `_feedback_section` above already records having had to retire.
        verdict="unknown" if counted.uncomputable else "fresh",
        rows=tuple(rows),
    )


# Slots the projection owes and does not yet gather. Named, with the reason a human
# can act on — an unwired slot that renders `0` is the lie rule 6 forbids, and one
# that renders nothing at all is worse.
_NOT_YET_WIRED: tuple[tuple[str, str], ...] = (
    ("slot.ci", "absent.ci"),
)


# Dispositions whose cleanup command is safe to show as a command: nothing on the branch is
# missing upstream. `unproposed` also carries one, and printing `branch -D` beside work that
# exists nowhere else would invite exactly the loss this listing is read to prevent.
_CLEANUP_SHOWN = frozenset({"shipped", "landed_elsewhere"})


def _print_branches(code_root, data_root) -> int:
    """`--branches`: the rows behind the branch count, plus the DATA repo's dirty paths.

    `/conclave:start` Step 4 used to carry this join as a 45-line bash program in the prompt.
    """
    from enginelib.status.model import Absent
    from enginelib.status.words import say

    section = _branches_section(code_root)
    unmeasured = isinstance(section.measurement, Absent)
    if unmeasured:
        print(f"branches: not measured — {say(section.measurement.reason)}")
    else:
        print(f"branches: {section.measurement.value} of {section.measurement.of} need action")
        for row in section.rows:
            print(f"  {row.disposition:<16} {row.name} — {row.reason}")
            if row.cleanup and row.disposition in _CLEANUP_SHOWN:
                print(f"  {'':<16} cleanup: {row.cleanup}")

    dirty = _git(data_root, "status", "--short")
    if dirty is None:
        print(f"data repo: not a git repository: {data_root}")
    else:
        lines = dirty.splitlines()
        print(f"data repo: {len(lines)} uncommitted path(s) in {data_root}")
        for line in lines:
            print(f"  {line}")
    return 1 if unmeasured else 0


def _status(args) -> int:
    from pathlib import Path

    from enginelib.paths import consumer_git_cwd, project_root
    from enginelib.paths import repo_root as data_root
    from enginelib.roster import roster_get
    from enginelib.status.model import Absent, Phrase, SectionResult
    from enginelib.status.reduce import MAX_DEVIATION_CLUSTERS, deviations, over_cluster_budget
    from enginelib.status.render_terminal import glance, glance_overflows, work
    from enginelib.status.words import catalog_for, say

    # Rule 10: the language is instance configuration, and English is what an instance
    # that has not configured one gets. The read happens HERE, in the adapter, because
    # it is a file read — and it happens once, so every printed phrase in one run comes
    # from one catalog rather than from wherever each builder happened to look.
    words = catalog_for(roster_get("project.language", "English"))

    args._runlog_verb = "status"
    args._runlog_args = f"scope={'advisor' if args.advisor else 'instance'}"

    root = data_root()
    if args.branches:
        return _print_branches(Path(consumer_git_cwd() or project_root()), root)
    # The branch slot reads the CODE repository, not the DATA one, and it uses the
    # resolver already sanctioned for "git subprocesses that must read the CONSUMER's
    # repository" rather than adding an eighth root resolver to the seven GH#107 counts.
    sections = [
        _handoffs_section(root),
        _feedback_section(root),
        _specs_section(root),
        *_gh_sections(root),
        _branches_section(Path(consumer_git_cwd() or project_root())),
    ]
    sections += [
        SectionResult(
            name=Phrase(slot), measurement=Absent(reason=Phrase(reason)), verdict="unknown"
        )
        for slot, reason in _NOT_YET_WIRED
    ]

    today = datetime.now().strftime("%d.%m")
    print(glance("engine", "🦉", Phrase("surface.state"), today, sections, words))
    if glance_overflows(sections):
        print(
            say(Phrase("warn.glance_overflow", {"count": len(sections)}), words),
            file=sys.stderr,
        )
    if over_cluster_budget(sections):
        # reduce.over_cluster_budget existed with no call site anywhere but its own
        # test — a rule that is computed and never consulted is not a rule, and this
        # projection is the surface it was written for. Wiring it reports a violation
        # that predates T7: five deviations were already over the cap of four.
        print(
            say(
                Phrase(
                    "warn.cluster_budget",
                    {"count": len(deviations(sections)), "cap": MAX_DEVIATION_CLUSTERS},
                ),
                words,
            ),
            file=sys.stderr,
        )
    if not args.glance:
        print()
        print(work(sections, words))
    return 0


def register(sub) -> None:
    p = sub.add_parser("status", help="Aggregate projection of the work pool (GH#57).")
    p.add_argument(
        "--advisor", default="",
        help="Narrow to one advisor. Default is instance-wide — see module docstring.",
    )
    p.add_argument(
        "--glance", action="store_true",
        help="Print only the glance block, without the work layer.",
    )
    p.add_argument(
        "--branches", action="store_true",
        help="List every local branch with its verdict and cleanup, and the DATA repo's "
             "uncommitted paths. Exit 1 when gh or git could not answer.",
    )
    p.set_defaults(func=_status)

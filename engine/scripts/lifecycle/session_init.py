"""session-init.py — session initialization helper (Phase 4, spec 085 / plugin 098).

Absorbs team.start Steps 1/1b/1c + Overlay loading:
  Step 1a:  first-launch detection — has this advisor a session record yet? (GH#169)
  Step 1:   gh-fetch + briefing build-and-compare (#14)
  Step 1b:  resume-scan (ops/specs/*/resume-prompt.md + handoffs addressed to <advisor>)
  Step 1c:  reflexion extract — last-3 sessions' `reflexion:` frontmatter
  Overlays: scan agent-memory/advisors/<advisor>/contracts/*.md

Arg: --advisor <slug>

Exit codes (mirror gh-fetch contract):
  0  = success, nothing regenerated (cache-hit / briefing unchanged)
  2  = success, briefing regenerated
  1  = error (the briefing itself could not be built)

A failed gh-fetch or git-fetch is NOT an error (#76): both are advisory inputs to
the briefing, so they log a FAILED line plus a `degraded:` marker and the run
continues. Exit 3 ("stale-fail") is no longer emitted — it returned BEFORE the
briefing was built at all, which starved no-GitHub instances of a briefing
entirely, and its documented meaning ("regen attempted but gh-fetch unavailable")
never matched that behaviour because regen had not yet been attempted.

Output: one compact summary block on stdout.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple

# Interpreter floor, enforced before the first thing that can fail below it — here, the lazy
# `enginelib` imports further down, whose module-level PEP 604 annotations are evaluated on
# import. Measured, not declared; see engine/__main__.py for the full note.
if sys.version_info < (3, 11):  # noqa: UP036 — see engine/__main__.py
    sys.stderr.write(
        f"Conclave requires Python 3.11 or newer.\n"
        f"This is Python {sys.version.split()[0]} at {sys.executable}.\n"
        f"Install a newer interpreter (e.g. `uv python install 3.13`) and re-run.\n"
    )
    sys.exit(1)

# Reach the enginelib package when run as a standalone lifecycle script
# (`python3 lifecycle/session_init.py`): sys.path[0] is lifecycle/, so add scripts/.
# Matches gh_board_query.py (GH#1 it-8).
_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

# Forge is a META-advisor: a valid explicit invocation/lifecycle target, but not a
# domain advisor — excluded from dashboard auto-enumeration (Forge invariant #7:
# inventory is discovered, not hardcoded). See spec 2026-07-01 §3.3. Sourced from
# enginelib.advisors — the shared roster|META seam other call sites route through
# too (doctor.py, briefing/__main__.py) — rather than redeclared here.
from enginelib.advisors import (  # noqa: E402 (follows the sys.path bootstrap above)
    handoffs_for_advisor,
    known_advisors,
    with_meta,
)
from enginelib.age import written_at  # noqa: E402
from enginelib.frontmatter import fm_get_block  # noqa: E402
from enginelib.paths import (  # noqa: E402
    check_legacy_data_root_env,
    walk_for_data_root,
)


def _project_dir(root: Path) -> Path:
    """The CONSUMER project directory this session belongs to.

    CLAUDE_PROJECT_DIR when set; otherwise, a `.conclave` DATA root's project is its parent, and
    any other root is already project-like (in-repo / test use)."""
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if project:
        return Path(project)
    if root.name == ".conclave":
        return root.parent
    return root


#: `enginelib.advisors.known_advisors` under its local name. The function that used to
#: stand here was line-for-line identical to it, down to the exec-/META exclusions, and
#: `known_advisors`'s own docstring says it follows "the pattern session_init already
#: uses" — the promotion happened in #47 and the original was never removed, so the
#: duplicate outlived its replacement by two months (#69). Executed across all three
#: root layouts before deletion, the two resolvers behind them agreed on every one.
_known_advisors = known_advisors


def _repo_root() -> Path:
    check_legacy_data_root_env()
    env = os.environ.get("CONCLAVE_AI_ROOT")
    if env:
        return Path(env).resolve()
    # Intentional divergence from enginelib.paths.repo_root(): that function adds a
    # CLAUDE_PROJECT_DIR → <dir>/.conclave branch for plugin mode (D-5).  Here we omit
    # it because session_init is always invoked from the SessionStart hook after
    # conclave_init has already persisted CONCLAVE_AI_ROOT — the shortcut is never
    # needed and adding it would silently mask a missing CONCLAVE_AI_ROOT.
    #
    # The env POLICY is this function's own; the marker is not. The walk it used to
    # carry started from __file__ and asked only for ops/ + .claude/, which the engine
    # checkout satisfies — so with no env set it answered with the CODE tree, the same
    # self-confirming match as GH#29. It now shares the one walk.
    found = walk_for_data_root()
    if found is not None:
        return found
    raise RuntimeError("session-init: cannot locate .ai root (set CONCLAVE_AI_ROOT)")


def _engine_root() -> Path:
    """engine/ CODE root — forge scripts/contracts are CODE, in the FLAT layout
    (engine/scripts, engine/contracts), never under a DATA-root `.claude/`.
    Derived from this file and from nothing else
    (engine/scripts/lifecycle/session_init.py -> engine/).

    CONCLAVE_ENGINE_ROOT is deliberately NOT honoured here (GH#187). What this function
    answers is where to find the SIBLING HELPERS this script dispatches — it is the `cwd`
    of every `python -m engine ...` child below and the path of feedback_triage.py — so the
    only correct answer is the tree the running file lives in. The variable is baked into
    `.claude/settings.json` by the initialiser and inherited by every process on the
    machine, which made it win over `__file__` in exactly the case the fallback existed
    for: a worktree's session_init.py ran the main checkout's engine, measured. That is the
    mechanism behind #171 — a stale copy answered a real triage with older semantics and
    left a diverged index. A copy that errors costs a turn; one that silently answers costs
    a wrong conclusion.

    A deliberate override still has its seam: point it at a tree and run THAT tree's script.
    """
    return Path(__file__).resolve().parents[2]


def _pin_engine_root_to_own_copy() -> list[str]:
    """Make the inherited CONCLAVE_ENGINE_ROOT agree with the copy that is executing.

    Returns the warning lines to print when it had to be corrected, empty otherwise.

    `_engine_root()` above fixes where THIS process looks for helpers, but the children it
    spawns re-read the variable for their own path resolution — so without this the fix
    would only half-land: code from the copy that is running, contracts and skills from
    whichever copy the environment names. That split is worse than either tree alone.

    Silent when the two agree, which is the healthy case the initialiser produces.
    """
    own = _engine_root()
    inherited = os.environ.get("CONCLAVE_ENGINE_ROOT")
    os.environ["CONCLAVE_ENGINE_ROOT"] = str(own)
    if inherited and Path(inherited).resolve() != own:
        return [
            f"  WARNING: CONCLAVE_ENGINE_ROOT points at {inherited}",
            f"  but this script lives in {own} — using its own copy (GH#187).",
        ]
    return []


def _scripts_dir() -> Path:
    return _engine_root() / "scripts"


# ---------------------------------------------------------------------------
# Step 1 — gh-fetch + briefing build-and-compare
# ---------------------------------------------------------------------------

def _step1_load_briefing(advisor: str, root: Path) -> tuple[int, list[str]]:
    """Returns (exit_code, summary_lines)."""
    scripts = _scripts_dir()
    lines: list[str] = []

    # Pin every git-reading child to the CONSUMER project. Both verbs below run with
    # cwd=engine/scripts, and both shell out to git: gh-fetch for the repo-scope fallback
    # (`git remote get-url origin`), git-fetch for the session snapshot (status / worktree
    # list / symbolic-ref). Unpinned they read the ENGINE checkout — which on a dev machine
    # is a real repo, so a consumer's DATA tree got the engine's branch, a stranger's issue
    # board, and the maintainer's absolute worktree paths.
    #
    # Overwrite only a falsy value: the var is an existing test/ops seam and a deliberate
    # one must survive, but `setdefault` also preserved an EMPTY one — and the resolver
    # reads empty as unset, so `export CONCLAVE_GIT_REMOTE_CWD=` silently restored the
    # pre-fix behaviour. Resolve before handing it over: the child runs in engine/scripts,
    # so a relative CLAUDE_PROJECT_DIR (`.`) would re-open the same leak from the other end.
    git_env = os.environ.copy()
    if not git_env.get("CONCLAVE_GIT_REMOTE_CWD"):
        git_env["CONCLAVE_GIT_REMOTE_CWD"] = str(_project_dir(root).resolve())

    # git-fetch (non-blocking — writes git-cache/state.md for briefing-build consumers)
    t0 = time.monotonic()
    git_result = subprocess.run(
        [sys.executable, "-m", "engine", "lifecycle", "git-fetch"],
        capture_output=True,
        text=True,
        cwd=str(scripts),
        env=git_env,
    )
    git_ms = int((time.monotonic() - t0) * 1000)
    git_code = git_result.returncode
    if git_code == 0:
        lines.append(f"  git-fetch: cache-hit ({git_ms}ms)")
    elif git_code == 2:
        lines.append(f"  git-fetch: refreshed ({git_ms}ms)")
    else:
        # Non-fatal: log and continue — git state is advisory context only.
        lines.append(f"  git-fetch: FAILED exit={git_code} ({git_ms}ms) — continuing")
        if git_result.stderr.strip():
            lines.append(f"    stderr: {git_result.stderr.strip()[:120]}")

    # gh-fetch — the advisor's own issue queue, for every advisor.
    #
    # This used to skip META_ADVISORS on the premise that "meta-advisors have no domain
    # board". Having no *board* is not having no *queue*: issues carrying `advisor:<id>`
    # accumulate for a meta-advisor exactly as for anyone else — 74 of them on the
    # authoring instance — and gh-fetch queries that label, not a project board. Worse,
    # nothing else in the lifecycle calls gh-fetch, so the skip left the cache with no
    # refresh path at all: it could only get older. Measured at filing time, 23 days old,
    # rendering 5 closed issues as open work and hiding 45 live ones, while the staleness
    # INFO printed the correct remedy on the line above and this branch declined it (#204).
    #
    # An advisor with no matching issues gets an empty snapshot, which is the right
    # answer and costs one query. The board/tier machinery stays carved out — that is
    # `/conclave:processing` §1, and it is a different question.
    # Same pin as git-fetch above (see the note there): resolve_repos() layers
    # roster → local git remote → refuse, and the middle layer must read the CONSUMER's
    # origin or a null-roster instance pulls a stranger's issue board into the briefing.
    t0 = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-m", "engine", "lifecycle", "gh-fetch", "--advisor", advisor],
        capture_output=True,
        text=True,
        cwd=str(scripts),
        env=git_env,
    )
    gh_ms = int((time.monotonic() - t0) * 1000)
    gh_code = result.returncode

    if gh_code == 0:
        lines.append(f"  gh-fetch: cache-hit ({gh_ms}ms)")
    elif gh_code == 2:
        lines.append(f"  gh-fetch: refreshed ({gh_ms}ms)")
    else:
        # #76: non-fatal, mirroring git-fetch above. Returning here short-circuited
        # the mtime-guard and briefing build, so an instance whose roster declares no
        # repos — where gh-fetch fails on EVERY run — never got a briefing at all for
        # any advisor not carved out as a meta-advisor. The GH board is one section of
        # the briefing; losing it must not cost the whole briefing.
        #
        # This is loop-discipline policy (a) — use stale data with a warning. Non-fatal
        # must not mean silent, so the failure carries an explicit degraded marker
        # rather than being inferable only from the absence of a line.
        lines.append(f"  gh-fetch: FAILED exit={gh_code} ({gh_ms}ms) — continuing")
        if result.stderr.strip():
            lines.append(f"    stderr: {result.stderr.strip()[:120]}")
        lines.append("  degraded: gh-data-unavailable (board sections built from stale cache)")

    # Build-and-compare (#14): mtime cannot tell freshness — the build's 18 scans
    # read git state and the specs tree, which can move without touching the
    # briefing file, and vice versa. So always build; the build itself writes only
    # when the rendered content actually differs from what's on disk, and reports
    # that in its stdout via wrote=/unchanged=.
    briefing_path = root / "agent-memory" / "advisors" / "briefings" / f"{advisor}.md"

    t0 = time.monotonic()
    bb_result = subprocess.run(
        [sys.executable, "-m", "engine", "briefing", "build", advisor],
        cwd=str(scripts),
        capture_output=True,
        text=True,
    )
    bb_ms = int((time.monotonic() - t0) * 1000)

    if bb_result.returncode != 0:
        lines.append(f"  briefing-build: FAILED exit={bb_result.returncode} ({bb_ms}ms)")
        if bb_result.stderr.strip():
            lines.append(f"    stderr: {bb_result.stderr.strip()[:120]}")
        return 1, lines

    if "unchanged=" in bb_result.stdout:
        lines.append(f"  briefing: unchanged ({bb_ms}ms)")
        lines.append(f"  briefing-path: {briefing_path}")
        # Briefing did not regenerate; gh-refresh (exit 2) is orthogonal and already
        # surfaced in the gh-fetch line. Reserve exit 2 strictly for a real regen.
        return 0, lines

    lines.append(f"  briefing-build: regenerated ({bb_ms}ms)")
    lines.append(f"  briefing-path: {briefing_path}")
    return 2, lines


# ---------------------------------------------------------------------------
# Step 1a — first-launch detection (GH#169)
# ---------------------------------------------------------------------------

def _detect_first_launch(advisor: str, root: Path) -> tuple[bool, str]:
    """(is_first_launch, reason) — has this advisor ever closed a session?

    The hire writes an `AWAITING_FIRST_LAUNCH` sentinel into the advisor's briefing and
    three shipped documents said team.start detects it. Nothing did: the sentinel had a
    writer, a test asserting the write, and no reader anywhere in the engine, so every
    hire since #75 skipped First Launch in silence.

    Reading the sentinel here would not fix it either. The briefing is a CACHE (spec 051 —
    auto-generated, never hand-edited) and Step 1 below rebuilds it unconditionally on
    every start, so a durable flag kept there is erased before any agent can act on it.
    The truth is in the ledger: an advisor is on its first launch exactly while
    `agent-memory/advisors/sessions/` holds no record of its own. Records are added there
    and never rewritten, so the fact survives any number of briefing rebuilds and needs no
    guard around briefing-build.

    (The obvious word for that property is one of the charter norms the 104 eval fixture
    holds out, and a `.py` hit is a hard build failure rather than a strippable one — hence
    the paraphrase. Same trap as the `.md` carriers, minus the silent removal.)

    Ownership comes from each record's `advisor:` frontmatter via files_for_advisor(), not
    from the filename — a renamed advisor must not read as freshly hired.

    An advisor hired long ago whose First Launch was skipped has session records and is
    therefore NOT on first launch. That is deliberate: introducing an advisor with twenty
    sessions behind it is not a bootstrap, and backfilling those is a separate decision.
    """
    sessions_dir = root / "agent-memory" / "advisors" / "sessions"
    if not sessions_dir.is_dir():
        return True, "no session ledger yet (fresh instance)"

    from enginelib.advisors import files_for_advisor

    records = files_for_advisor(sessions_dir, advisor, field="advisor")
    if records:
        return False, f"{len(records)} session record(s) on file"
    return True, "no session record for this advisor"


# ---------------------------------------------------------------------------
# Step 1b — resume-scan
# ---------------------------------------------------------------------------

# A handoff whose whole purpose is "pick this up next session" and that nothing has
# touched in two weeks is not interrupted work — it is residue. Handoffs have no terminal
# state (#55): the scan ranks by age and never learns that the work shipped, so an
# exhausted one resurfaces forever. Two observed at 1374h and 1226h; both tracked PRs that
# merged in July. Age is a proxy for the consumed-state the format still lacks, so this
# demotes rather than hides: the lines are still printed, under a heading that says what
# they are. Raise the bar for a genuinely long-running thread via the env var.
_HANDOFF_STALE_HOURS = 336


def _handoff_stale_hours() -> int:
    raw = os.environ.get("CONCLAVE_HANDOFF_STALE_HOURS", "")
    try:
        return int(raw) if raw else _HANDOFF_STALE_HOURS
    except ValueError:
        return _HANDOFF_STALE_HOURS


def _step1b_resume_scan(advisor: str, root: Path) -> tuple[list[str], list[str]]:
    """Return (live, stale) lines describing interrupted work; both empty if none found."""
    from enginelib import frontmatter
    from enginelib.advisors import files_for_advisor
    from enginelib.checkpoint import record
    from enginelib.memory.hot import session_token

    found: list[str] = []
    stale: list[str] = []

    # The in-flight checkpoint records left by this advisor's EARLIER sessions (spec 117
    # R8/L4). This replaces a glob of `ops/specs/*/resume-prompt.md` that had no producer:
    # zero such files in the working tree and zero ever added across DATA's entire history
    # (measured 2026-09-15, `git log --all --diff-filter=A`), while 108's loop-map graded
    # the consumer as working. R8 says such a glob gets a producer or is deleted in the same
    # change; this one gets a replacement that is accurate by construction, because the
    # close empties `checkpoints/` (T6) and an entry therefore survives only when a session
    # ended without one.
    #
    # **Fenced by the session token, and not optionally.** main() creates THIS session's own
    # record before `_advisor_summary` reaches this scan, so an unfenced scan would hand
    # every session its own empty record back as interrupted work, on every single start.
    # Same fence, same reason, as `hot.supersede_stale_session`.
    #
    # Ownership comes from the record's `owner:` frontmatter, not from its filename —
    # `_detect_first_launch` took that lesson already: a renamed advisor whose files still
    # carry the old name in the filename must not read as having no history.
    #
    # The directory is derived from `root`, this function's own parameter, as everything
    # else here is. The writer resolves through `paths.checkpoints_dir()`, and the two
    # agreeing is a real precondition rather than an obvious one — pinned by a test that
    # runs main() end to end and asserts this scan sees the record `store.record_path()`
    # produced, because no hermetic fixture can make the two roots differ.
    checkpoints_dir = root / "agent-memory" / "advisors" / "checkpoints"
    own_token = session_token(os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    for path in files_for_advisor(checkpoints_dir, advisor, field="owner"):
        if frontmatter.fm_get(path, "session") == own_token:
            continue
        try:
            age_h = int(time.time() - written_at(path, stamp=frontmatter.fm_get(path, "created"))) // 3600
        except OSError:
            age_h = -1
        reading = record.read(path.read_bytes().decode("utf-8", errors="replace"))
        # A record holding only torn lines is a session killed mid-write: the case it exists for.
        if not reading.entries and not reading.discarded:
            continue
        counts = record.tally(reading.entries)
        torn = f" · torn {len(reading.discarded)}" if reading.discarded else ""
        found.append(
            f"  checkpoint: {path.name} age={age_h}h — "
            f"requested {counts.requested} · shipped {counts.shipped} "
            f"· lost {len(counts.lost)}{torn}"
        )

    # Handoffs addressed to this advisor. The recipient is read from the document's own
    # `**To**:` header, not from the filename — the filename carries the AUTHOR, so a
    # name-keyed scan delivered every cross-advisor handoff back to whoever wrote it
    # (#202). A handoff whose header names nobody hired keeps the old filename match.
    handoffs_dir = root / "ops" / "handoffs"
    if handoffs_dir.is_dir():
        roster = with_meta(_known_advisors(root))
        for handoff in handoffs_for_advisor(handoffs_dir, advisor, roster):
            try:
                age_h = int(time.time() - written_at(handoff)) // 3600
            except OSError:
                age_h = -1
            line = f"  handoff: {handoff.name} age={age_h}h"
            if 0 <= age_h < _handoff_stale_hours():
                found.append(line)
            else:
                stale.append(line)

    return found, stale


# ---------------------------------------------------------------------------
# Step 1c — reflexion extract (last-3 sessions)
# ---------------------------------------------------------------------------

def _extract_reflexion(path: Path) -> str:
    """Read the `reflexion:` value from YAML frontmatter of a session file.

    Two shapes are live. `reflexion: some text` is what every record before #256
    carries. `reflexion: |-` plus an indented block is what the writer emits since,
    so that a value containing ": " no longer breaks the frontmatter -- and the
    remainder of that line is the block indicator, not the value. Reading it as one
    handed the next session the literal "|-" as its prior.

    fm_get_block already distinguishes the two; this used to reimplement the flat
    half of it and so never learned about the other. Joined with spaces because
    session-init renders one bullet per reflexion.
    """
    text = fm_get_block(path, "reflexion")
    if not text:
        return ""
    joined = " ".join(part.strip() for part in text.splitlines() if part.strip())
    # `reflexion: "text"` is a quoted plain scalar and the quotes are syntax; a
    # reflexion that merely opens with one ("'quoted' and \"double\" both appear")
    # keeps it. Only a matching pair is an envelope.
    if len(joined) > 1 and joined[0] == joined[-1] and joined[0] in "\"'":
        joined = joined[1:-1]
    return joined


def _step1c_reflexion(advisor: str, root: Path) -> list[str]:
    """Return up to 3 non-empty reflexion lines, empty list if all blank."""
    sessions_dir = root / "agent-memory" / "advisors" / "sessions"
    if not sessions_dir.is_dir():
        return []

    from enginelib.advisors import files_for_advisor

    session_files = sorted(
        files_for_advisor(sessions_dir, advisor, field="advisor"),
        key=lambda p: (written_at(p), p.name),
        reverse=True,
    )[:3]

    reflexions: list[str] = []
    for f in session_files:
        val = _extract_reflexion(f)
        if val and val != "—":
            reflexions.append(f"  - [{f.name}] {val}")

    return reflexions


# ---------------------------------------------------------------------------
# Overlay loading
# ---------------------------------------------------------------------------

def _scan_overlays(advisor: str, root: Path) -> list[str]:
    """Return list of overlay paths that exist (contract overrides).

    Base contracts: <plugin-root>/skills/advisor-contracts/references/ (D-4 home: plugin top-level).
    Advisor overlay dir: root/agent-memory/advisors/<advisor>/contracts/ (DATA-side).
    """
    forge_contracts = _engine_root().parent / "skills" / "advisor-contracts" / "references"
    advisor_contracts = root / "agent-memory" / "advisors" / advisor / "contracts"

    if not advisor_contracts.is_dir():
        return []

    overlays: list[str] = []
    if forge_contracts.is_dir():
        for base in sorted(forge_contracts.glob("*.md")):
            candidate = advisor_contracts / base.name
            if candidate.is_file():
                overlays.append(f"  overlay: {candidate.relative_to(root)}")

    return overlays


# ---------------------------------------------------------------------------
# Resolved findings surface (G2)
# ---------------------------------------------------------------------------

def _load_resolved_findings(advisor: str, root: Path, top_n: int = 3) -> list[str]:
    """Read agent-memory/hot.md; return up to top_n lines matching the advisor domain."""
    hot = root / "agent-memory" / "hot.md"
    if not hot.is_file():
        return []
    # feedback_archive writes "[RESOLVED <id>] <slug>:" where <slug> is the item's
    # location.skill (a "team.<adv>" slug) or, when absent, the bare agent slug.
    # Real hot.md lines are bare ("] forge:"), so match both forms — matching only
    # "team.<adv>" silently missed every bare-slug finding (feedback 66f71b/it-2).
    slugs = (f"] {advisor}:", f"] team.{advisor}:")
    matches: list[str] = []
    for line in hot.read_text(encoding="utf-8").splitlines():
        # #49b: archive now writes findings via the section-aware writer, so the
        # RESOLVED marker is embedded in a "- [ts] advisor: [RESOLVED …]" bullet
        # rather than at the line start — match by substring, not startswith.
        if "[RESOLVED " in line and any(s in line for s in slugs):
            matches.append(line)
    return matches[:top_n]


# ---------------------------------------------------------------------------
# Critical feedback pending check (G6)
# ---------------------------------------------------------------------------

def _check_critical_feedback_pending(root: Path) -> int:
    """Count open critical items in ops/feedback/_index/index.jsonl."""
    import json
    index_file = root / "ops" / "feedback" / "_index" / "index.jsonl"
    if not index_file.is_file():
        return 0
    count = 0
    for line in index_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
            if row.get("severity") == "critical" and row.get("status") == "open":
                count += 1
        except (json.JSONDecodeError, AttributeError):
            pass
    return count


# ---------------------------------------------------------------------------
# Cadence guard (feedback triage check)
# ---------------------------------------------------------------------------

# How much of a failed `--check`'s stderr the banner carries. The whole of it would be
# unbounded — feedback_index names every rejected file and every field — and this prints
# before anything else in a session. Three lines reach the first REJECT and its first
# field, which is what tells branch skew apart from a real schema violation.
_CADENCE_DETAIL_LINES = 3


class CadenceGuard(NamedTuple):
    """What one `--check` run tells the dashboard — both of the things it tells it.

    `critical_open` is here rather than re-derived because until #102 the G6 row below
    read it out of `_index/index.jsonl`, and that file was current only because this
    guard's subprocess had rebuilt it moments earlier. Neither step named the other; the
    coupling was the write. Now the guard runs once and hands the count over, and the
    only command that rebuilds the index is one that was going to write anyway.

    None means the run could not measure it — an older engine whose `--check` predates
    the key, or a run that failed before printing. It is NOT zero: a count nobody took
    and a count that came back empty are different facts, and the caller keeps them
    apart rather than rendering the first as the second.
    """

    lines: list[str]
    critical_open: int | None = None


def _step_cadence_guard() -> CadenceGuard:
    """Run feedback_triage.py --check; return lines to print if triage is due.

    Returns a list with one 'feedback:' line when triage is due, empty list
    otherwise. Missing script → returns a warning line; subprocess error → same.
    A non-zero exit is also a failed check: its stdout is not trusted (a crash can
    print a partial/stale triage_due= line before dying), so it must warn rather
    than silently collapse to "nothing due" — this function feeds render_dashboard(),
    printed at the top of every session, so a swallowed failure is invisible by
    construction.
    """
    triage_script = _engine_root() / "scripts" / "feedback" / "feedback_triage.py"
    if not triage_script.is_file():
        return CadenceGuard(["  feedback: warning — feedback_triage.py not found, "
                             "skipping cadence check"])

    try:
        result = subprocess.run(
            [sys.executable, str(triage_script), "--check"],
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        return CadenceGuard([f"  feedback: warning — could not run feedback_triage.py: {exc}"])

    if result.returncode != 0:
        # `capture_output=True` holds BOTH streams, and until 2026-09-15 this branch
        # referenced neither (#266). Every diagnosis a failing run produces goes to
        # stderr — feedback_index's `REJECT <path>: N validation error(s)` and
        # `DROPPED N author-complete reviews`, and triage's own "Fix the errors shown
        # above, then re-run" — so the banner was instructing the reader to act on
        # lines it had just discarded. Measured 2026-09-14: five advisor session-inits
        # printed this one line and nothing else; run by hand, the same command named
        # six rejected files and the field each failed on.
        #
        # Echoed bounded rather than whole. This renders at the top of every session,
        # and an unbounded stderr is exactly the noise that made the old warning
        # invisible. The cut is deliberately shallow and the wording provisional —
        # what a human-facing surface shows is kosmos-cxo's contract, not this
        # function's; what is fixed here is only that the diagnosis stops being
        # captured and dropped.
        detail = [ln.rstrip() for ln in result.stderr.splitlines() if ln.strip()]
        shown, hidden = detail[:_CADENCE_DETAIL_LINES], detail[_CADENCE_DETAIL_LINES:]
        return CadenceGuard([
            f"  feedback: warning — feedback_triage.py --check exited {result.returncode}, "
            f"skipping cadence check",
            *(f"    {ln}" for ln in shown),
            *([f"    … and {len(hidden)} more line(s) — re-run the command to see them"]
              if hidden else []),
        ])

    # Parse triage_due=<true|false>, open_items=<n>, new_reviews=<n> and
    # unreachable_accepted=<n> from stdout. new_reviews and unreachable_accepted are
    # absent on an engine older than the one that started measuring them; the clause
    # each feeds is dropped rather than rendered as 0, which would assert a fact this
    # run did not measure.
    triage_due = False
    open_items = 0
    new_reviews: int | None = None
    unreachable: int | None = None
    skipped_invalid: int | None = None
    critical_open: int | None = None
    for line in result.stdout.splitlines():
        if line.startswith("triage_due="):
            triage_due = line.split("=", 1)[1].strip().lower() == "true"
        elif line.startswith("open_items="):
            try:
                open_items = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("new_reviews="):
            try:
                new_reviews = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("unreachable_accepted="):
            try:
                unreachable = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("skipped_invalid_reviews="):
            try:
                skipped_invalid = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("critical_open="):
            try:
                critical_open = int(line.split("=", 1)[1].strip())
            except ValueError:
                pass

    lines: list[str] = []
    if triage_due:
        # "open reviews" named the wrong unit: the value is an ITEM count, and it printed
        # "27 open reviews" for 27 items spread across 4 reviews (#89).
        why = (f", {new_reviews} new reviews since the last triage"
               if new_reviews is not None else "")
        lines.append(f"  feedback: triage due — {open_items} open items{why}, "
                      f"run /conclave:triage")
    # Independent of whether triage is due: these items are reachable by no other
    # mechanism (the zombie pass above scopes to open/deferred), so an operator needs
    # this line even on a session where nothing else fires.
    if unreachable:
        lines.append(f"  feedback: {unreachable} accepted items reachable by nothing "
                      f"(no predicate, waiver or issue) — run /conclave:triage")
    # Same rule as the clause above, for the opposite reason: every figure on the two
    # lines above was computed WITHOUT these reviews, so without this line the banner
    # reports a corpus it could not fully read and says nothing about the gap.
    #
    # Until 2026-09-15 triage aborted on such a review and this function rendered
    # "exited 1, skipping cadence check" — which is where one hand-flipped `_draft:
    # false` review hid for ~34 hours while the cadence was down for three advisors.
    # Continuing past it is only an improvement if the skip is stated here; printing
    # nothing would be the same silence with a green exit code in front of it.
    #
    # Conditional on non-zero, unlike the `--check` key that feeds it: that key is
    # machine-read and prints 0 unconditionally because an absent key cannot be told
    # from a zero, while a banner that says "0 skipped" every session manufactures the
    # noise that made the old warning invisible.
    if skipped_invalid:
        lines.append(f"  feedback: {skipped_invalid} author-complete review(s) skipped as "
                      f"schema-invalid and absent from the figures above — re-run "
                      f"`feedback_emit.py --finalize <path>` on each")
    return CadenceGuard(lines, critical_open)


def _step_memory_size() -> list[str]:
    """GH#191: report an auto-loaded memory file that has passed its declared ceiling.

    The ceiling lives in roster.yaml (`knowledge.autoload_ceilings`, bytes, paths relative to
    the project root) because the file it guards is auto-loaded: a trigger written inside the
    file, with the command that measures it, is read every session and run by nothing. That is
    the shape the feedback cadence had before `_step_cadence_guard` existed.

    Best-effort by contract. Every failure is a `memory: warning` line; nothing here may block
    or crash a session start. No ceiling declared => no line, since no claim was made.
    """
    try:
        from enginelib import paths, roster
        from enginelib.knowledge import autoload

        raw = roster.roster_get_mapping("knowledge.autoload_ceilings")
        if not raw:
            return []
        ceilings, errors = autoload.parse_ceilings(raw)
        root = paths.project_root()
        breaches = autoload.check_ceilings(autoload.autoload_set(root), root, ceilings)
    except Exception as exc:  # noqa: BLE001 — a size check must never cost a session start
        return [f"  memory: warning — size check could not run ({exc})"]

    def num(n: int) -> str:
        return f"{n:,}".replace(",", " ")

    lines = [f"  memory: warning — {e}" for e in errors]
    for b in breaches:
        if b.kind == "not-loaded":
            lines.append(f"  memory: warning — a ceiling is set for {b.rel}, but no session "
                         f"loads it (renamed or un-imported?)")
        else:
            assert b.size is not None
            pct = round((b.size - b.ceiling) * 100 / b.ceiling)
            lines.append(f"  memory: {b.rel} is {num(b.size)} B, {pct}% over its "
                         f"{num(b.ceiling)} B ceiling — rotate it "
                         f"(worklist: engine knowledge rotation-worklist {b.rel})")
    return lines


def _step_damaged_records(root: Path) -> list[str]:
    """#374: name the memory records whose frontmatter no longer reads back.

    The close reports the same thing, but a record edited by hand after it is seen first
    here. Instance-wide, so the callers print it once and not per advisor.
    """
    try:
        from enginelib.audit import records

        base = root / "agent-memory" / "advisors"
        crit = records.run([base / d for d in ("sessions", "decisions", "mentions")]).crit
    except Exception as exc:  # noqa: BLE001 — a record check must never cost a session start
        return [f"  records: warning — check could not run ({exc})"]
    if not crit:
        return []
    return [f"  records: {len(crit)} damaged — first: {crit[0]} (all: engine audit records)"]


_NOTES_SHOWN = 5
_NOTE_CHARS = 300


def _step_project_board(root: Path, advisors: list[str], *, overview: bool = False) -> list[str]:
    """What is new on the board the project shares, with the operator's own words.

    The text and not only a count: three sessions in a row read "0 user stickies", true of their
    own board, as "the operator wrote nothing". Marks nothing as read; `board read --project` does.
    `overview` is the hook's form: one line for the whole roster, and none when all is read.
    """
    try:
        from enginelib.board.project_store import ProjectBoardStore, project_news
        from enginelib.board.registry import read_project_meta

        meta = read_project_meta(root)
        if meta is None:
            return []
        items = ProjectBoardStore(root, meta.project_id).list_items(meta.project_id)
        news = {a: project_news(root, a, items) for a in advisors}
    except Exception as exc:  # noqa: BLE001 — a board must never cost a session start
        return [f"  project-board: warning — could not be read ({exc})"]

    unread = {it.id: it for n in news.values() for it in n.from_operator}
    if overview:
        if not unread:
            return []
        who = ", ".join(a for a, n in news.items() if n.from_operator)
        lines = [f"  project-board: {len(unread)} from the operator, unread by {who}"]
    else:
        n = news[advisors[0]]
        lines = [
            f"  project-board: {n.total} notes · {len(n.from_operator)} new from the operator · "
            f"{len(n.from_advisors)} new from advisors · {len(n.comments)} new comments"
        ]
    notes = sorted(unread.values(), key=lambda it: it.updated_at, reverse=True)
    for it in notes[:_NOTES_SHOWN]:
        parts = [it.title, it.body if it.kind != "sketch_svg" else "(a drawing)"]
        parts += [entry.text for entry in it.checklist or []]
        text = " ".join(" ".join(p for p in parts if p).split())  # one line: no forged rows
        if len(text) > _NOTE_CHARS:
            text = text[:_NOTE_CHARS] + "…"
        lines.append(f"    - {it.id}, {it.updated_at[:10]}: {text}")
    if len(notes) > _NOTES_SHOWN:
        lines.append(f"    - and {len(notes) - _NOTES_SHOWN} more")
    return lines


def _critical_lines(cadence: CadenceGuard, root: Path) -> list[str]:
    count = (cadence.critical_open if cadence.critical_open is not None
             else _check_critical_feedback_pending(root))
    return [f"  feedback_critical: {count} items pending"] if count > 0 else []


# ---------------------------------------------------------------------------
# Per-advisor summary builder
# ---------------------------------------------------------------------------

def _advisor_summary(advisor: str, root: Path) -> tuple[int, list[str]]:
    """Build the summary lines for one advisor. No side effects (no print).

    Returns (exit_code, lines) where exit_code mirrors _step1_load_briefing's contract.
    """
    lines: list[str] = [f"[session-init] advisor={advisor}"]

    # Step 1a — before the briefing rows, because the protocol's first-launch branch
    # supersedes ordinary tier detection and the reader must meet it first. Always
    # emitted, `yes` or `no`, with its reason: an absent line means the detector did
    # not run, and that must not be readable as "not a first launch" (#169).
    is_first, why = _detect_first_launch(advisor, root)
    lines.append(f"  first-launch: {'yes' if is_first else 'no'} — {why}")

    # Step 1
    step1_code, step1_lines = _step1_load_briefing(advisor, root)
    lines.extend(step1_lines)

    # Step 1b
    resume_items, stale_handoffs = _step1b_resume_scan(advisor, root)
    if resume_items:
        lines.append("  resume: interrupted work found:")
        lines.extend(resume_items)
    else:
        lines.append("  resume: none")
    if stale_handoffs:
        # Demoted, not hidden: the operator is the only one who can tell an abandoned
        # handoff from a slow one, and retiring it is a decision, not a side effect of
        # reading the board.
        lines.append(f"  stale handoffs (untouched >{_handoff_stale_hours()}h — "
                     f"archive to ops/handoffs/archive/ or delete):")
        lines.extend(stale_handoffs)

    # Step 1c
    reflexions = _step1c_reflexion(advisor, root)
    if reflexions:
        lines.append("  reflexion (last 3 sessions):")
        lines.extend(reflexions)
    else:
        lines.append("  reflexion: none")

    # Overlays
    overlays = _scan_overlays(advisor, root)
    if overlays:
        lines.append("  overlays:")
        lines.extend(overlays)
    else:
        lines.append("  overlays: none")

    # Cadence guard
    cadence = _step_cadence_guard()
    lines.extend(cadence.lines)

    # Auto-loaded memory past its declared ceiling (GH#191)
    lines.extend(_step_memory_size())

    # Resolved findings (G2)
    resolved = _load_resolved_findings(advisor, root)
    if resolved:
        lines.append(f"  reflexion-resolved: {len(resolved)}")
        for line in resolved:
            lines.append(f"    - [{line}]")

    # Critical feedback pending (G6)
    #
    # Counted by the cadence guard above, from the reviews it already walked. Reading
    # `_index/index.jsonl` here instead was correct only because that guard's subprocess
    # rebuilt the file first — a dashboard row standing on a neighbouring row's side
    # effect (#102). The fallback below is not dead: on an engine whose `--check`
    # predates the `critical_open` key, that older triage still rebuilds the index, so
    # the file IS current in exactly the case the key is missing.
    lines.extend(_critical_lines(cadence, root))

    lines.append(f"[session-init] done exit={step1_code}")
    return step1_code, lines


# ---------------------------------------------------------------------------
# render_dashboard — advisor-agnostic importable entrypoint
# ---------------------------------------------------------------------------

def _overview_line(advisor: str, root: Path) -> str:
    """One advisor, one line: hired and never used, or what is unfinished."""
    live, stale = _step1b_resume_scan(advisor, root)
    found = [
        f"{what} {n}" for what, n in (
            ("unclosed sessions", sum("  checkpoint:" in ln for ln in live)),
            ("handoffs", sum("  handoff:" in ln for ln in live)),
            ("stale handoffs", len(stale)),
        ) if n
    ]
    says = ["no session yet"] if _detect_first_launch(advisor, root)[0] else []
    if found:
        says.append(f"unfinished: {' · '.join(found)}")
    return f"  {advisor} — {', '.join(says) or 'nothing unfinished'}"


def render_dashboard(data_root: Path) -> str:
    """Return the roster overview the SessionStart hook prints: one line per advisor.

    Local files only. The per-advisor fetches and the briefing build belong to the session that
    binds an advisor; running them here cost four sets of them before one was chosen (#141, #321).

    Advisor-agnostic: iterates advisors discovered by _known_advisors(data_root).
    For an empty/uninitialized data root (no advisors, missing dirs) returns a
    minimal non-crashing string. Never raises.
    """
    try:
        advisors = _known_advisors(data_root)
    except Exception:
        advisors = set()

    if not advisors:
        return "session-init: no advisors hired\n"

    parts = [
        "[session-init] roster overview, no session was opened: "
        "/conclave:start runs session_init.py --advisor <id>"
    ]
    for advisor in sorted(advisors):
        try:
            parts.append(_overview_line(advisor, data_root))
        except Exception as exc:
            parts.append(f"  {advisor} — ERROR: {exc}")
    cadence = _step_cadence_guard()
    parts.extend(cadence.lines + _step_memory_size() + _critical_lines(cadence, data_root))
    parts.extend(_step_damaged_records(data_root))
    parts.extend(_step_project_board(data_root, sorted(advisors), overview=True))
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="session-init",
        description=(
            "Session initialization: gh-fetch + briefing + resume-scan + reflexion + overlays."
        ),
    )
    parser.add_argument("--advisor", required=True, help="Canonical advisor slug (e.g. kai-cto)")
    args = parser.parse_args(argv)

    # Before anything dispatches a child: this script runs its own copy's helpers (GH#187).
    for warning in _pin_engine_root_to_own_copy():
        print(warning, file=sys.stderr)

    advisor = args.advisor
    try:
        root = _repo_root()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    known = _known_advisors(root)
    if advisor not in with_meta(known):
        listing = ", ".join(sorted(known)) or "(none hired — run /conclave:forge to hire)"
        print(
            f"session-init: advisor '{advisor}' not in instance registry.\nKnown: {listing}",
            file=sys.stderr,
        )
        return 1

    # Seed a well-formed hot.md skeleton if missing (#49b) so the first
    # `engine file decision` this session can't crash on an absent section header.
    # Best-effort: never block session start. Explicit path avoids the repo_root
    # divergence between session_init and enginelib.paths.
    try:
        from enginelib.memory import hot
        hot.init(hot_path=root / "agent-memory" / "hot.md")
    except OSError as exc:
        print(f"  hot: skeleton seed skipped ({exc})", file=sys.stderr)

    # Register this session in hot.md's Now — the section's only producer (#149).
    # Remove-then-append rather than a bare append: re-running session-init for an
    # advisor that is already open must refresh its line, not stack a second one.
    #
    # The remove is fenced by this session's token, and an entry carrying someone
    # else's is superseded into Open threads instead of dropped (#229, spec 117 R9):
    # an unclosed session is the only evidence that a session was abandoned, and the
    # unconditional drain that used to stand here is where 4 of this instance's 9
    # recorded sessions went. The fence matters because session-init runs twice per
    # Claude session — the SessionStart hook for every advisor, then the bound
    # advisor's own skill — so an unfenced check would cry abandonment every start.
    #
    # Best-effort, exactly like the seed above: Now is a convenience, never a gate.
    try:
        from enginelib.memory import hot
        token = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
        for stale in hot.supersede_stale_session(advisor, token):
            print(f"  hot: a previous session never closed — {stale}", file=sys.stderr)
        entry = hot.session_open_line(token)
        hot.remove("now", advisor, entry)
        hot.append("now", advisor, entry)
    except (OSError, ValueError) as exc:
        print(f"  hot: Now registration skipped ({exc})", file=sys.stderr)

    # The session's checkpoint record, created here because R1 says it exists from the
    # moment the session starts. A record the agent creates on its first checkpoint
    # cannot show the session that shipped nothing and never wrote one — and that is the
    # case the ledger exists to expose, so the empty record has to be the default state
    # rather than a state you have to opt into.
    #
    # No `directory=` here, deliberately, and it is the one line in this block worth
    # arguing about. The hot.md seed two blocks up IS handed an explicit path from this
    # file's own _repo_root(), which omits the plugin-mode CLAUDE_PROJECT_DIR branch that
    # enginelib.paths carries — so the two can answer differently. hot.md survives that:
    # `hot.append()` resolves through enginelib.paths anyway, and a seed in the wrong tree
    # costs one stray skeleton. The checkpoint record cannot survive it. It has three
    # writers — this, `engine session checkpoint`, and the close that folds it — and the
    # other two resolve through paths.checkpoints_dir(). A record created under a
    # different root is not a misplaced file; it is an empty one that every reader agrees
    # on, and the close reports `requested 0` for a session that did work.
    #
    # Best-effort like both blocks above: a record mechanism that can refuse a session
    # start is worse than the problem it solves.
    try:
        from enginelib.checkpoint import store
        store.ensure(advisor, os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    except OSError as exc:
        # `degraded:`, not `checkpoint:`. T7 makes `  checkpoint:` a protocol key meaning
        # "a previous session never closed", and an agent told to act on that line would
        # read this failure as an unclosed session. `degraded:` is already the established
        # key for an advisory step that could not run (gh-fetch uses it).
        print(f"  degraded: checkpoint-record-not-created ({exc})", file=sys.stderr)

    step1_code, lines = _advisor_summary(advisor, root)
    for line in lines + _step_damaged_records(root):
        print(line)
    board_line = _sync_board_on_start(advisor, root, step1_code)
    if board_line:
        print(board_line)
    data_line = _step_own_data(advisor, root)
    if data_line:
        print(data_line)
    for line in _step_project_board(root, [advisor]):
        print(line)
    return step1_code


def _step_own_data(advisor: str, root: Path) -> str | None:
    """One line on the advisor's data stickers (spec 126). Reads the cache and runs nothing."""
    try:
        from enginelib.board import BoardStore
        from enginelib.board.live import read_source
        from enginelib.board.live_cache import LiveCache, current_entry
        from enginelib.board.registry import RoomRegistry

        store = BoardStore(root)
        view = store.load_merged(advisor)
        stickers = [it for it in view.items if it.source is not None]
        if view.damaged:
            return None  # a damaged board is reported by `own-board`
        if not stickers:
            # Silent where the room is not used: not connected to it, and nothing hung.
            if not view.items and all(
                p.data_root != str(root.resolve()) for p in RoomRegistry().list_projects()
            ):
                return None
            return "  own-data: no data sticker yet — show your work live (skill advisor-board, section 1)"
        live = LiveCache(store, advisor).load()
        bad = failed = blocked = unreadable = 0
        for item in stickers:
            try:
                source = read_source(item)
            except ValueError:
                unreadable += 1
                continue
            entry = current_entry(live, item.id, source) if source else None
            if entry is None:
                continue
            failed += entry.status == "failed"
            blocked += entry.status == "blocked"
            result = entry.result or {}
            levels = [result.get("level"), *(row.get("level") for row in result.get("items", []))]
            bad += "bad" in levels
        parts = [f"{len(stickers)} sticker{'s' if len(stickers) > 1 else ''}"]
        for count, word in ((bad, "bad"), (failed, "failed"), (blocked, "blocked"), (unreadable, "unreadable")):
            if count:
                parts.append(f"{count} {word}")
        return f"  own-data: {' · '.join(parts)}"
    except Exception as exc:  # advisory: no board or cache may stop a session from starting
        print(f"  degraded: data-stickers-unreadable ({type(exc).__name__})", file=sys.stderr)
        return None


def _session_code_root(data_root: Path) -> Path | None:
    """The code folder the harness opened this session on, when it says so."""
    named = os.environ.get("CLAUDE_PROJECT_DIR", "").strip()
    if not named:
        return None
    code = Path(named).resolve()
    return code if code.is_dir() and code != data_root.resolve() else None


def _sync_board_on_start(advisor: str, root: Path, step1_code: int) -> str | None:
    """Best-effort Spec 123 board sync strictly inside main() (never _advisor_summary()).

    Exit code 2 from briefing rebuild means normal regeneration (`working`); ONLY 1 is `error`.
    The session is registered before the board is touched, so a damaged board does not make a
    working advisor look offline.
    """
    try:
        from enginelib.board import BoardDamagedError, BoardStore
        from enginelib.board.look import unmade_parts
        from enginelib.board.project_store import new_comments
        from enginelib.board.registry import RoomRegistry, ensure_project_meta

        session_id = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
        meta = ensure_project_meta(root)
        others: set[str] = set()
        if meta.room_visible and (root / "roster.yaml").is_file():
            reg = RoomRegistry()
            entry = reg.register_project(root, code_root=_session_code_root(root))
            reg.record_session(
                entry.project_id, advisor, session_id,
                auto_state="error" if step1_code == 1 else "working",
            )
            others = reg.active_sessions(entry.project_id, advisor) - {session_id or "default"}

        store = BoardStore(root)
        try:
            unmade = unmade_parts(advisor, root, store.load_merged(advisor).theme)
        except BoardDamagedError as exc:
            print(f"  degraded: avatar-unreadable ({exc})", file=sys.stderr)
        else:
            if unmade:
                how = "yours to make: skill advisor-board, section 5"
                if "no avatar" in unmade:
                    how += "; the operator picks from 3 options first"
                print(f"  look: {' · '.join(unmade)} — {how}")

        try:
            store.ensure_board(advisor)
            store.prune_expired(advisor)
            store.clear_expressive_state(
                advisor, session_id=session_id or None, active_sessions=others
            )
            fresh = len(new_comments(root, advisor))
        except BoardDamagedError as exc:
            return f"  own-board: DAMAGED — {exc}"

        view = store.load_merged(advisor)
        n_perm = sum(1 for it in view.items if it.scope == "permanent")
        n_sess = sum(1 for it in view.items if it.scope == "session")
        return (
            f"  own-board: {n_perm} permanent · {n_sess} session · "
            f"{view.user_sticky_count} user stickies · {fresh} new comments · "
            f"{view.expired_unread_count} expired unread"
        )
    except (OSError, ValueError) as exc:
        print(f"  degraded: board-sync-skipped ({exc})", file=sys.stderr)
        return None


if __name__ == "__main__":
    sys.exit(main())

"""rename.py — change an advisor's id across an instance without losing its memory.

An advisor id is written down in four kinds of place, and each kind wants a
different treatment:

  config      live wiring (agent-def, router skill dir, roster surfaces, hot.md).
              Path renamed AND every whole-token occurrence in the text rewritten
              — these files describe the advisor as it is NOW.
  history     the record (sessions, decisions, mentions, feedback, handoffs).
              Path renamed and STRUCTURAL FRONTMATTER FIELDS rewritten, prose left
              alone: an old session that says "I was called X" stays true.
              The boards are history too; `enginelib.board.rename` says what moves
              there and which fields are rewritten.
  regen       derived caches (briefings, gh-cache, git-cache). Deleted, never
              carried forward — a renamed stale briefing is a lie with a fresh
              mtime; the next session rebuilds it.
  protected   dated evidence (ops/archive/, ops/proof/). Untouched by construction.
              These name the id that existed at the time, and that is the point.

Anything else that mentions the id is reported as `unclassified` and left alone.
That bucket is the completeness assertion: a class nobody thought of shows up in
the plan instead of silently failing to move.

I/O-free core: reads and writes files; no print, no argparse, no process exit.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from enginelib import advisors, paths
from enginelib.board.files import atomic_write_text
from enginelib.board.rename import BoardRename, board_locks, plan_boards, refuse_links
from enginelib.duties.ledger import LEDGER_NAME
from enginelib.duties.project import PROJECTION_NAME

# Classes, in report order.
CONFIG = "config"
HISTORY = "history"
REGEN = "regen"
PROTECTED = "protected"
UNCLASSIFIED = "unclassified"

_SLUG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

# Frontmatter keys whose ENTIRE value is one advisor id. Rewritten in history files.
_ID_FIELDS = ("advisor", "by", "from", "to", "agent", "resolved_by", "resolved-by",
              "hired-by", "owner", "requested_by")

# The subset of _ID_FIELDS that names a record's OWNER — who wrote it, not who it
# is about or who it was sent to. A record carrying one of these has already
# answered "whose is this?", and the answer outranks anything the filename implies.
_OWNER_FIELDS = ("advisor", "by", "owner", "agent", "from")

# Ids that are also the engine's own vocabulary. For these, a whole-token rewrite
# of CONFIG is wrong by construction: `--advisor sage-cto`, "the sage-cto advisor"
# and `engine advisor create` all contain the word without naming this advisor, and
# no token rule separates them from the one occurrence that does.
#
# This is not a stylistic worry. `advisor` is the id `/conclave:init` scaffolds every
# fresh instance with, so the first rename a consumer ever runs is the one that
# rewrites the session_init invocation of every OTHER advisor they have hired.
# Identity is therefore taken from the places that prove it — a `conclave-<id>` path,
# an id-valued frontmatter key, the value after a CLI flag — and every remaining
# occurrence is reported for review instead of guessed at.
_COMMON_NOUN_IDS = frozenset({
    "advisor", "executor", "agent", "session", "decision",
    "handoff", "mention", "feedback", "briefing", "roster",
})

# Frontmatter keys that EMBED an id inside a derived identifier. Left as-is by
# policy (they are the record's own past identity), but reported so the operator
# sees what will no longer match its filename.
_DERIVED_FIELDS = ("id", "ref_session", "ref_handoff", "session_ref", "ref_decision")

# `agent-memory/advisors/<id>/` is the one directory under `advisors/` whose NAME is an
# advisor id rather than a record class, and these are the two artifacts the duty model
# writes into it (spec 091 §3-§4). Both are HISTORY, for two different reasons:
#
#   duty-ledger.yaml   only ever extended, derivable from nothing. Its ONLY statement of
#                      ownership is the directory it sits in — no frontmatter, no
#                      `advisor:` key — so the path rewrite IS the whole carry.
#   COMPUTED-DUTIES.md a projection, and REGEN is still the wrong class: it is rebuilt
#                      by `engine duty project`, a verb no command, hook or lifecycle
#                      step invokes (`done.md` calls `duty record` and `duty discharge`
#                      and nothing else). Dropping it deletes what nothing restores —
#                      a silent delete wearing a cache's clothes. Carried instead, and
#                      its stale title REPORTED, since HISTORY leaves prose alone.
#
# Named, not inferred from the directory. An advisor id is validated by SHAPE, and
# `plan()` deliberately accepts a non-conforming `--from` because "the ids that most
# need renaming are precisely the ones that never conformed" — a shape gate here would
# skip the legacy migration this command exists for. Anything ELSE in that directory
# stays unclassified, which is the completeness assertion doing its job: a third duty
# artifact gets reported rather than guessed at.
#
# The two names are IMPORTED from the modules that write them, not spelled here: a
# literal in two files is a fact nobody can check, and this carrier set has already
# missed a category twice.
_DUTY_ARTIFACTS = frozenset({LEDGER_NAME, PROJECTION_NAME})

_SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", ".pytest_cache"})


def token_re(word: str) -> re.Pattern[str]:
    """Match *word* only as a whole slug token.

    `-` must count as a boundary or `2026-08-06-<id>-slug.md` would never match;
    the cost is that a shorter id matches inside a longer one sharing a hyphen
    boundary (`growth` inside `growth-monetization`). `_check_ambiguous` refuses
    the rename in exactly that case rather than letting it corrupt filenames.
    """
    return re.compile(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])")


# A history filename is not a bag of tokens — it has POSITIONS. The shapes:
#   <date>-<owner>-<slug>.md              sessions, decisions, handoffs
#   <date>-<time>-<from>-to-<to>-<slug>.md  mentions
#   <owner>-<slug>.md                     feedback records
# Only the owner / sender / recipient segments are an identity. Everything after
# them is prose that happens to be hyphenated, and a whole-token replace rewrites
# it too: on this instance `2026-07-06-sage-cto-sage-forge-discovery-…` (owner
# `sage-cto`, topic `forge`) and `…-advisor-to-forge-forge-it-3-…` (recipient,
# then the same word as slug text) were both corrupted by it. The defect was
# invisible for a whole round because the first migration renamed
# `engineering-data` — long enough never to occur inside a slug.
_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}-")
_DATE_TIME_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}-\d{4}-")
_WORD_CHAR = re.compile(r"[a-z0-9]")


# Config names the advisor mid-token by design, so it is rewritten token-wise —
# with three exceptions. The first two are words that only LOOK like an id; the
# third is a real id inside a path this very plan refuses to move (#167).
_YAML_KEY_LEAD = re.compile(r"^[ \t-]*$")
_COMMAND_PREFIX = "/conclave:"
_PATH_CHAR = re.compile(r"[A-Za-z0-9._/-]")


def _frozen_pointer(text: str, start: int, end: int, frozen: frozenset[str]) -> bool:
    """Does the match at ``[start, end)`` sit inside a path the plan leaves in place?

    The planner deliberately freezes records it must not rewrite — another
    advisor's history, protected evidence, prose-only mentions — and then the
    token pass, which is path-agnostic, rewrites the *citations* of those
    records anyway. Frozen target, moved pointer: `hot.md` ends up naming a file
    that does not exist, produced by the one command whose whole contract is
    that nothing is silently lost.

    The guard widens the match to the surrounding run of path characters and
    asks whether that run is a path-suffix of a file the plan is leaving alone.
    Two deliberate narrowings:

    - A run identical to the match itself is NOT a pointer. A bare `forge-chro`
      in prose is the id, not a citation, and must still be rewritten.
    - The comparison is anchored at a path separator, so `decisions/x.md` can
      match `…/advisors/decisions/x.md` while `isions/x.md` cannot.

    Where it is wrong it is wrong conservatively: two frozen and moved files
    sharing a trailing path leave a pointer un-rewritten, which a reader can see
    and repair. The opposite error deletes the reader's only route back to the
    record.
    """
    if not frozen:
        return False
    i, j = start, end
    while i > 0 and _PATH_CHAR.match(text[i - 1]):
        i -= 1
    while j < len(text) and _PATH_CHAR.match(text[j]):
        j += 1
    run = text[i:j]
    if run == text[start:end]:
        return False
    run = run.lstrip("./")
    return any(fp == run or fp.endswith("/" + run) for fp in frozen)


def _rewrite_config(text: str, old: str, new: str,
                    frozen: frozenset[str] = frozenset()) -> tuple[str, int]:
    """Whole-token rewrite of *text*, skipping words that are not identities.

    A **YAML key** is a schema word: every router carries a `forge:` provenance
    block, and `forge` is also an advisor id, so a blind rewrite renamed the key
    that `engine model bump` looks the block up by.

    A **slash command** is a CODE-side name. `/conclave:forge` is the shipped
    meta-skill and keeps its name when the advisor's id moves; rewriting the
    reference points the reader at a command that does not exist. (The router
    skill `/conclave-<id>` is a different surface — it IS named for the advisor
    and does move, which is why the separator is what tells them apart.)

    A **pointer into a frozen record** is an id that is real but whose target
    does not move — see `_frozen_pointer`.
    """
    count = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal count
        start, end = m.span()
        line_start = text.rfind("\n", 0, start) + 1
        if text[end:end + 1] == ":" and _YAML_KEY_LEAD.fullmatch(text[line_start:start]):
            return m.group(0)
        if text[max(0, start - len(_COMMAND_PREFIX)):start] == _COMMAND_PREFIX:
            return m.group(0)
        if _frozen_pointer(text, start, end, frozen):
            return m.group(0)
        count += 1
        return new

    return token_re(old).sub(repl, text), count


# The three shapes in config that PROVE an occurrence is this advisor rather than
# the engine's word for one. Everything outside them is reported, never guessed.
_CONFIG_IDENTITY_PREFIX = re.compile(r"(?<![a-z0-9])(conclave-|team\.|exec-)$")
_CONFIG_IDENTITY_KEY = re.compile(r"^[ \t-]*([a-z][a-z0-9_-]*):[ \t]*$")
_CONFIG_FLAG_VALUE = re.compile(r"--[a-z][a-z0-9-]*[ \t]+$")


def _rewrite_config_narrow(text: str, old: str, new: str,
                           frozen: frozenset[str] = frozenset()) -> tuple[str, int]:
    """Rewrite only the occurrences of *old* that provably name this advisor.

    Used when the id is also the engine's own vocabulary (`_COMMON_NOUN_IDS`),
    where the blanket rewrite corrupts unrelated files. The three provable shapes:

      `conclave-<id>` / `team.<id>` / `exec-<id>`   a router or agent-def name
      `<key>: <id>`                                 an id-valued key
      `--<flag> <id>`                               the VALUE after a CLI flag,
                                                    never the flag's own name
    """
    count = 0

    def repl(m: re.Match[str]) -> str:
        nonlocal count
        start, end = m.span()
        line_start = text.rfind("\n", 0, start) + 1
        before = text[line_start:start]
        after = text[end:]
        provable = (
            _CONFIG_IDENTITY_PREFIX.search(before) is not None
            or (_CONFIG_IDENTITY_KEY.fullmatch(before) is not None
                and after[:after.find("\n") if "\n" in after else len(after)].strip() == "")
            or _CONFIG_FLAG_VALUE.search(before) is not None
        )
        if not provable:
            return m.group(0)
        if _frozen_pointer(text, start, end, frozen):
            return m.group(0)
        count += 1
        return new

    return token_re(old).sub(repl, text), count


def _config_rewriter(old: str, frozen: frozenset[str] = frozenset()):
    """The config rewrite appropriate to *old* — narrow for a common-noun id.

    *frozen* travels with the rewriter rather than being read from a module
    global: `plan` and `apply` are separate calls over the same tree, and a
    rewrite whose exemptions differed between them would make the applied result
    disagree with the plan the operator approved.
    """
    base = _rewrite_config_narrow if old in _COMMON_NOUN_IDS else _rewrite_config

    def rewrite(text: str, o: str, n: str) -> tuple[str, int]:
        return base(text, o, n, frozen)

    return rewrite


def _config_review_lines(text: str, old: str, new: str,
                         frozen: frozenset[str] = frozenset()) -> list[str]:
    """`line-number: text` for every config occurrence the narrow rewrite left alone."""
    kept, _ = _config_rewriter(old, frozen)(text, old, new)
    rx = token_re(old)
    return [
        f"L{i}: {line.strip()[:100]}"
        for i, line in enumerate(kept.splitlines(), start=1)
        if rx.search(line)
    ]


def _id_positions(part: str, old: str, *, is_name: bool, owner_is_other: bool = False) -> list[int]:
    """Offsets in *part* where *old* stands in an identity position.

    A directory is an identity only when it IS the id (`mentions/<id>/`), so a
    topic directory never moves.

    *owner_is_other* drops the OWNER offsets — leading, and just past a date
    prefix — because the record's own frontmatter names a different author. The
    recipient offset after `-to-` survives it: in a mention the sender and the
    recipient are two identities, and only the sender is the owner.
    """
    if not is_name:
        return [0] if part == old else []
    starts: set[int] = set()
    if not owner_is_other:
        starts.add(0)
        for rx in (_DATE_PREFIX, _DATE_TIME_PREFIX):
            m = rx.match(part)
            if m:
                starts.add(m.end())
    starts.update(m.end() for m in re.finditer("-to-", part))
    return sorted(
        i for i in starts
        if part.startswith(old, i) and not _WORD_CHAR.match(part, i + len(old))
    )


def _rewrite_positions(part: str, old: str, new: str, *, is_name: bool,
                       owner_is_other: bool = False) -> str:
    out = part
    for i in reversed(_id_positions(part, old, is_name=is_name,
                                    owner_is_other=owner_is_other)):
        out = out[:i] + new + out[i + len(old):]
    return out


@dataclass(frozen=True)
class Move:
    src: Path
    dst: Path
    cls: str


@dataclass(frozen=True)
class Edit:
    path: Path          # the path AFTER its move, i.e. where the edit lands
    cls: str
    kind: str           # "token" | "field" | "jsonl" | "board"
    detail: str


@dataclass(frozen=True)
class Drop:
    path: Path
    reason: str


@dataclass(frozen=True)
class Note:
    path: Path
    detail: str


@dataclass
class RenamePlan:
    old: str
    new: str
    data_root: Path
    moves: list[Move] = field(default_factory=list)
    edits: list[Edit] = field(default_factory=list)
    drops: list[Drop] = field(default_factory=list)
    skipped: list[tuple[str, Path]] = field(default_factory=list)   # (class, path)
    inert: list[Path] = field(default_factory=list)   # matched, no action earned
    notes: list[Note] = field(default_factory=list)
    reviews: list[Note] = field(default_factory=list)  # common-noun config, by hand
    # Absolute posix paths of every matched file whose LOCATION this plan does not
    # change — frozen history, protected evidence, prose-only records. Carried on
    # the plan so `apply` exempts exactly what `plan` exempted (#167).
    frozen: frozenset[str] = frozenset()
    # New content of board files, by where they are BEFORE the move.
    board_writes: dict[Path, str] = field(default_factory=dict)
    access: list[str] = field(default_factory=list)   # scripts to be allowed again

    def counts(self) -> dict[str, int]:
        return {
            "moves": len(self.moves),
            "edits": len(self.edits),
            "deletes": len(self.drops),
            "protected": sum(1 for c, _ in self.skipped if c == PROTECTED),
            "unclassified": sum(1 for c, _ in self.skipped if c == UNCLASSIFIED),
            "prose-only": len(self.inert),
            "review": len(self.reviews),
        }


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def _rel(path: Path, root: Path) -> Path | None:
    try:
        return path.relative_to(root)
    except ValueError:
        return None


def _classify(path: Path, data_root: Path, claude_dirs: list[Path]) -> str:
    """Return the handling class for *path*.

    `.claude/` is probed FIRST: in the in-repo layout it sits INSIDE the DATA root,
    and the data rules would otherwise swallow it as unclassified.

    There are TWO of them and both matter. The consumer project's `.claude/` holds
    the agent-defs and router skills; the DATA root has its own `.claude/CLAUDE.md`
    carrying the roster table. Probing only the first left that table — the file
    that tells the harness which agent to route to — reported as unclassified.
    """
    for claude_dir in claude_dirs:
        rel = _rel(path, claude_dir)
        if rel is None:
            continue
        head = rel.parts[0] if rel.parts else ""
        # `CLAUDE.md` is config only at the TOP of a claude dir, where it carries
        # the roster table. Matching it at any depth reached a git worktree of the
        # engine repo parked at `.claude/worktrees/…` and offered to edit that
        # checkout's own seed — a different repo, and one this rename cannot roll back.
        if head in ("agents", "skills") or rel.as_posix() == "CLAUDE.md":
            return CONFIG
        return UNCLASSIFIED

    rel = _rel(path, data_root)
    if rel is None:
        return UNCLASSIFIED
    parts = rel.parts

    if parts[:2] in (("ops", "archive"), ("ops", "proof")):
        return PROTECTED
    if parts[:3] == ("agent-memory", "advisors", "briefings"):
        return REGEN
    if parts[:2] in (("agent-memory", "gh-cache"), ("agent-memory", "git-cache")):
        return REGEN
    if parts[:3] in (
        ("agent-memory", "advisors", "sessions"),
        ("agent-memory", "advisors", "decisions"),
        ("agent-memory", "advisors", "mentions"),
        ("agent-memory", "advisors", "audits"),
        # retros/ is written by commands/retro.md and by nothing else, which is why it
        # was never here: it has no resolver in paths.py and no entry in the scaffolder,
        # so every enumeration that learns a directory by being edited alongside its
        # creator skipped it. Found by running plan() against the live instance —
        # agent-memory/advisors/retros/2026-09-08-retro.md sat in `skipped`.
        ("agent-memory", "advisors", "retros"),
        # checkpoints/ is registered AHEAD of its producer, on spec 117 §6's design
        # (ops/specs/117-session-ledger/design-sage-cto.md §6.1). A checkpoint is an
        # in-flight session record that close_session folds into sessions/; it is not
        # derivable, so REGEN would destroy work, and it names the advisor in its
        # frontmatter, so HISTORY is the class that carries it across a rename.
        ("agent-memory", "advisors", "checkpoints"),
        # avatars/<id>/ holds what an advisor drew by hand: not derivable, and
        # memory/avatar.yaml names the folder by id.
        ("agent-memory", "advisors", "avatars"),
        ("agent-memory", "advisors", "boards"),
    ):
        return HISTORY
    # The per-advisor duty directory (conclave#99). Reached only when the record-class
    # names above did not match, so `advisors/sessions/` keeps its own class.
    if (parts[:2] == ("agent-memory", "advisors") and len(parts) == 4
            and parts[3] in _DUTY_ARTIFACTS):
        return HISTORY
    # ops/decisions/ holds cross-cutting Y-statements keyed by `by:`, which the
    # briefing reads beside the advisor's own decisions (briefing/scans/decisions.py).
    # Knowing only agent-memory/advisors/decisions/ left them pointing at the retired
    # id. Found by the `unclassified` bucket on a real instance, not by design.
    if parts[:2] in (("ops", "feedback"), ("ops", "handoffs"), ("ops", "decisions")):
        return HISTORY
    # hot-archive.md holds hot.md's own evicted lines (#139), so it takes hot.md's
    # class and not HISTORY: HISTORY rewrites frontmatter _ID_FIELDS, the archive
    # has no frontmatter, and the ids it carries live in `] <advisor>: ` markers
    # that only the CONFIG token rewrite reaches. Left unclassified it would be
    # reported and skipped on every rename, keeping a retired id forever.
    # roster/norms.yaml is the third member of the roster-config family and the one
    # that was missed. Its norms are written inline-flow (`- {type: …, role: <id>}`),
    # so no frontmatter-field rule reaches them and HISTORY would be a silent no-op.
    # Leaving it behind does not fail: `duty discharge` matches norms to the agent by
    # `role:`, so the new id simply holds no obligations and the check the operator
    # installed reports CLEAN — spec 091 P2's own failure mode, re-entered by a rename.
    if rel.as_posix() in (
        "agent-memory/hot.md", "agent-memory/hot-archive.md", "roster/norms.yaml",
    ) or rel.name in ("role-manifest.yaml", "roster.yaml"):
        return CONFIG
    return UNCLASSIFIED


def _iter_files(root: Path, exclude: frozenset[Path] = frozenset()):
    if not root.is_dir():
        return
    stack = [root]
    while stack:
        d = stack.pop()
        if d.resolve() in exclude:
            continue
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_symlink():
                continue
            if e.is_dir():
                if e.name not in _SKIP_DIRS:
                    stack.append(e)
            elif e.is_file():
                yield e


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


# ---------------------------------------------------------------------------
# Content rewriting
# ---------------------------------------------------------------------------

def _frontmatter_span(lines: list[str]) -> tuple[int, int] | None:
    """(start, end) exclusive indices of the frontmatter body, or None.

    Finds the FIRST `---` fence anywhere — feedback files open with an HTML
    data-classification comment before their frontmatter.
    """
    start = None
    for i, ln in enumerate(lines):
        if ln.strip() == "---":
            if start is None:
                start = i
            else:
                return (start + 1, i)
    return None


def _rewrite_fields(text: str, old: str, new: str) -> tuple[str, list[str]]:
    """Rewrite structural id fields in frontmatter only. Returns (text, details)."""
    lines = text.splitlines(keepends=True)
    span = _frontmatter_span([ln.rstrip("\r\n") for ln in lines])
    if span is None:
        return text, []
    details: list[str] = []
    for i in range(span[0], span[1]):
        raw = lines[i]
        stripped = raw.rstrip("\r\n")
        for key in _ID_FIELDS:
            prefix = f"{key}:"
            if not stripped.startswith(prefix):
                continue
            if stripped[len(prefix):].strip() != old:
                continue
            eol = raw[len(stripped):]
            lines[i] = f"{key}: {new}{eol}"
            details.append(f"{key}: {old} → {new}")
            break
    return "".join(lines), details


def _derived_notes(text: str, old: str) -> list[str]:
    """Frontmatter values that embed the old id in a derived identifier."""
    lines = [ln.rstrip("\r\n") for ln in text.splitlines()]
    span = _frontmatter_span(lines)
    if span is None:
        return []
    rx = token_re(old)
    out: list[str] = []
    for i in range(span[0], span[1]):
        for key in _DERIVED_FIELDS:
            if lines[i].startswith(f"{key}:") and rx.search(lines[i][len(key) + 1:]):
                out.append(lines[i].strip())
                break
    return out


def _rewrite_jsonl(text: str, old: str, new: str) -> tuple[str, list[str]]:
    """Rewrite top-level id fields in a JSONL index. Non-JSON lines pass through."""
    out: list[str] = []
    details: list[str] = []
    changed = 0
    for line in text.splitlines():
        if not line.strip():
            out.append(line)
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            out.append(line)
            continue
        if isinstance(row, dict):
            hit = False
            for key in _ID_FIELDS:
                if row.get(key) == old:
                    row[key] = new
                    hit = True
            if hit:
                changed += 1
                out.append(json.dumps(row))
                continue
        out.append(line)
    if changed:
        details.append(f"agent: {old} → {new} in {changed} row(s)")
    return "\n".join(out) + "\n", details


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------

def _check_ambiguous(old: str, new: str, roster: list[str]) -> None:
    others = [a for a in roster if a not in (old, new)]
    for word in (old, new):
        rx = token_re(word)
        for other in others:
            if rx.search(other):
                raise ValueError(
                    f"ambiguous rename: {word!r} matches as a token inside the live advisor id "
                    f"{other!r}. A whole-token rewrite cannot tell the two apart in a filename "
                    f"like 2026-01-01-{other}-slug.md. Rename {other!r} first, or pick a "
                    f"non-overlapping id."
                )


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

def plan(old: str, new: str) -> RenamePlan:
    """Build the complete rename plan. Writes nothing.

    Raises ValueError on a guard failure the operator must fix (adapter → exit 1)
    and FileExistsError on a collision (adapter → exit 2).
    """
    if not old or not _SLUG_RE.fullmatch(old):
        raise ValueError(f"invalid --from: must match ^[a-z0-9]+(-[a-z0-9]+)*$ (got: {old!r})")
    # --to must conform to the naming standard; --from deliberately does NOT, because
    # the ids that most need renaming are precisely the ones that never conformed.
    try:
        advisors.validate_advisor_id(new)
    except ValueError as e:
        raise ValueError(f"invalid --to: {e}") from e
    if old == new:
        raise ValueError("invalid --to: --from and --to are the same id")

    roster = advisors.canonical_advisors()
    # `old` is verified below, AFTER the scan, not here. The guard's purpose is to
    # catch a typo, and roster membership is the wrong proxy for that: a CODE-side
    # identity change retires the old id from the roster BEFORE its data catches up
    # (forge → forge-chro left 130 artifacts naming an id the roster no longer knew),
    # so a membership test refuses precisely the migration this command exists for.
    # An id that owns artifacts on disk is not a typo, whether or not it is still hired.
    #
    # `--to` is judged the same way, and for the mirror-image reason: a CODE-side
    # rename creates the NEW agent-def before the data moves, so the target is
    # already in the roster while owning nothing. Refusing on roster membership
    # blocks the completion of the very rename that created it. What must never
    # happen is folding two identities together, so occupancy is judged by MEMORY.
    # Config clashes are caught precisely by `_check_collisions`, which names the
    # two paths rather than the id.
    data_root = paths.repo_root()
    if _owns_memory(new, data_root):
        # A finished rename leaves the target with memory. What an open room wrote back under
        # the old id since then can still be cleared.
        if old not in roster and not _owns_memory(old, data_root):
            leftover = _plan_board_files(data_root, old, new)
            if leftover.only_leftovers:
                p = RenamePlan(old=old, new=new, data_root=data_root)
                _add_boards(p, leftover)
                return p
        raise FileExistsError(
            f'--to "{new}" already exists and owns memory of its own — renaming onto it '
            f"would merge two advisors' histories, which cannot be undone."
        )

    _check_ambiguous(old, new, roster)

    claude_dirs = [paths.project_claude_dir(), data_root / ".claude"]
    p = RenamePlan(old=old, new=new, data_root=data_root)

    rx = token_re(old)
    roots = [data_root]
    roots += [d for d in claude_dirs if _rel(d, data_root) is None]

    # The run-log is engine observability, not instance data — and this very
    # invocation appends to it. Scanning it would make the plan a function of the
    # planning, so a dry-run and the apply that follows would report different
    # totals. Excluded, never counted, never rewritten.
    #
    # BOTH the canonical location and the CONCLAVE_RUN_LOG_DIR override are
    # excluded. Pinning only the override is how this protection disabled itself:
    # a run with the override set left the instance's real run-log unguarded, and
    # it duly turned up in the plan as unclassified.
    exclude = frozenset({
        paths.run_log_dir().resolve(),
        (paths.agent_memory_dir() / "run-log").resolve(),
    })

    seen: set[Path] = set()
    # CONFIG is settled in a second pass. Its token rewrite has to know which
    # records the plan is freezing, and that set is only complete once the walk
    # is: a file classified late can freeze a pointer read early. Everything
    # else is decided per-file and stays inline.
    config_pending: list[tuple[Path, Path, str, bool]] = []
    frozen: set[str] = set()

    # The boards first: their names and fields follow rules of their own.
    boards_dir = _boards_dir(data_root)
    refuse_links(boards_dir, data_root)
    board_files = _board_files(boards_dir)
    boards = plan_boards(boards_dir, board_files, old, new)
    _add_boards(p, boards)
    changed = {change.src for change in boards.changes} | set(boards.drops)
    for f, text in board_files.items():
        seen.add(f)
        if f not in changed and (rx.search(f.as_posix()) or (text and rx.search(text))):
            p.inert.append(f)
        if all(change.src != f or change.dst == f for change in boards.changes):
            frozen.add(f.as_posix())

    for root in roots:
        for f in _iter_files(root, exclude):
            if f in seen:
                continue
            seen.add(f)
            text = _read(f)
            path_hit = bool(rx.search(f.as_posix()))
            if not path_hit and (text is None or not rx.search(text)):
                continue
            cls = _classify(f, data_root, claude_dirs)
            if cls in (PROTECTED, UNCLASSIFIED):
                p.skipped.append((cls, f))
                frozen.add(f.as_posix())
                continue
            owner = _owner_field(text) if (cls == HISTORY and text is not None) else None
            dst = _renamed_path(f, root, rx, new, cls, old, owner=owner)
            if cls == REGEN:
                # Not frozen: a regenerated artifact is deleted here and rebuilt
                # under the new id, so a pointer to it SHOULD follow the rename.
                p.drops.append(Drop(f, "auto-generated — regenerated on next session"))
                continue
            if dst != f:
                p.moves.append(Move(f, dst, cls))
            else:
                frozen.add(f.as_posix())
            if text is None:
                continue
            acted = dst != f
            if cls == CONFIG:
                config_pending.append((f, dst, text, acted))
                continue
            elif f.name.endswith(".jsonl"):
                _, details = _rewrite_jsonl(text, old, new)
                for d in details:
                    p.edits.append(Edit(dst, cls, "jsonl", d))
                acted = acted or bool(details)
            else:
                _, details = _rewrite_fields(text, old, new)
                for d in details:
                    p.edits.append(Edit(dst, cls, "field", d))
                acted = acted or bool(details)
                for d in _derived_notes(text, old):
                    p.notes.append(Note(dst, d))
                if f.name == PROJECTION_NAME and dst != f:
                    # Carried, and said to be carried stale. The projection's own title
                    # names the retired id and HISTORY does not touch prose, so without
                    # this line the rename hands back a lie with a fresh path and no
                    # hint that one command fixes it.
                    p.notes.append(Note(
                        dst,
                        f"derived projection still names {old} — rebuild with "
                        f"`engine duty project --advisor {new}`",
                    ))
            if not acted:
                # Matched the old id but earned no move, edit or delete — a history
                # record that names the advisor only in its prose. Left alone by
                # policy, and SAID so: a file that vanishes from the report is
                # indistinguishable from one the planner never saw.
                p.inert.append(f)

    # ---- pass 2: CONFIG, now that the frozen set is closed -------------------
    p.frozen = frozenset(frozen)
    rewrite = _config_rewriter(old, p.frozen)
    for f, dst, text, moved in config_pending:
        acted = moved
        _, n = rewrite(text, old, new)
        if n:
            p.edits.append(Edit(dst, CONFIG, "token", f"{old} → {new} ×{n}"))
            acted = True
        if old in _COMMON_NOUN_IDS:
            for detail in _config_review_lines(text, old, new, p.frozen):
                p.reviews.append(Note(dst, detail))
                acted = True
        if not acted:
            p.inert.append(f)

    if old not in roster and not (p.moves or p.edits or p.drops or p.skipped or p.inert):
        raise ValueError(
            f'--from "{old}" is not a canonical advisor, and nothing on disk names it.\n'
            f"Known advisors: {', '.join(roster)}"
        )

    _check_collisions(p)
    return p


def _boards_dir(data_root: Path) -> Path:
    return data_root / "agent-memory" / "advisors" / "boards"


def _board_files(boards_dir: Path) -> dict[Path, str | None]:
    return {f: _read(f) for f in _iter_files(boards_dir)}


def _plan_board_files(data_root: Path, old: str, new: str) -> BoardRename:
    boards_dir = _boards_dir(data_root)
    refuse_links(boards_dir, data_root)
    return plan_boards(boards_dir, _board_files(boards_dir), old, new)


def _add_boards(p: RenamePlan, boards: BoardRename) -> None:
    """Put the boards' part into the plan, ahead of the other moves, in place of an earlier one."""
    boards_dir = _boards_dir(p.data_root)
    p.moves = [
        *(Move(c.src, c.dst, HISTORY) for c in boards.changes if c.src != c.dst),
        *(m for m in p.moves if not m.src.is_relative_to(boards_dir)),
    ]
    p.edits = [e for e in p.edits if e.kind != "board"] + [
        Edit(c.dst, HISTORY, "board", d) for c in boards.changes for d in c.details
    ]
    p.drops = [d for d in p.drops if not d.path.is_relative_to(boards_dir)] + [
        Drop(path, "cache an open room wrote back under the old id") for path in boards.drops
    ]
    p.board_writes = {c.src: c.text for c in boards.changes if c.text is not None}
    p.access = boards.access


def _owns_memory(advisor_id: str, data_root: Path) -> bool:
    """Does *advisor_id* already hold a record of its own?

    Only the HISTORY tree is consulted — sessions, decisions, mentions, feedback,
    handoffs. Live config (an agent-def, a router, a briefing stub) is what a
    freshly-created-or-renamed identity has and nothing more, so counting it would
    make every target look occupied. Memory is what cannot be merged.
    """
    roots = [
        data_root / "agent-memory" / "advisors" / d
        for d in ("sessions", "decisions", "mentions", "audits")
    ] + [data_root / "ops" / "feedback", data_root / "ops" / "handoffs"]
    for root in roots:
        for f in _iter_files(root):
            # Positional, for the same reason the rename is: a record whose TOPIC
            # is the target id does not make that id an owner of memory, and
            # reading it as one would refuse a legitimate migration.
            if _renamed_path(f, root, token_re(advisor_id), "", HISTORY, advisor_id) != f:
                return True
            text = _read(f)
            if text is None:
                continue
            if any(d.endswith(f"{advisor_id}") for d in _field_values(text)):
                return True
    return False


def _field_values(text: str) -> list[str]:
    """Values of the structural id fields in *text*'s frontmatter."""
    lines = [ln.rstrip("\r\n") for ln in text.splitlines()]
    span = _frontmatter_span(lines)
    if span is None:
        return []
    out = []
    for i in range(span[0], span[1]):
        for key in _ID_FIELDS:
            if lines[i].startswith(f"{key}:"):
                out.append(lines[i][len(key) + 1:].strip())
                break
    return out


def _renamed_path(f: Path, root: Path, rx: re.Pattern[str], new: str, cls: str, old: str,
                  *, owner: str | None = None) -> Path:
    """Where *f* lands after the rename.

    CONFIG keeps the whole-token replace: it names the advisor mid-token on
    purpose (`conclave-<id>/`, `exec-<id>.md`), and there every occurrence IS the
    identity. HISTORY is position-aware — see `_id_positions`.

    *owner* is the record's declared author, when it has one. A decision BY
    another advisor ABOUT this one opens the id in owner position
    (`2026-08-07-advisor-identity-registry.md`) and is not this advisor's record;
    position alone moves it and rewrites someone else's history.
    """
    rel = f.relative_to(root)
    if cls != HISTORY:
        return root.joinpath(*(rx.sub(new, part) for part in rel.parts))
    last = len(rel.parts) - 1
    owner_is_other = owner is not None and owner != old
    return root.joinpath(*(
        _rewrite_positions(part, old, new, is_name=(i == last),
                           owner_is_other=owner_is_other)
        for i, part in enumerate(rel.parts)
    ))


def _owner_field(text: str) -> str | None:
    """The record's declared author, or None when it declares no owner.

    None means "fall back to the filename", which is what records written before
    these fields existed rely on. A field, when present, always wins — the rule
    `advisors.files_for_advisor` already applies on the read side, and the two
    disagreeing is how a rename moved a record it did not own.
    """
    lines = [ln.rstrip("\r\n") for ln in text.splitlines()]
    span = _frontmatter_span(lines)
    if span is None:
        return None
    for i in range(span[0], span[1]):
        for key in _OWNER_FIELDS:
            if lines[i].startswith(f"{key}:"):
                return lines[i][len(key) + 1:].strip().strip('"').strip("'") or None
    return None


def _check_collisions(p: RenamePlan) -> None:
    sources = {m.src for m in p.moves}
    clashes = [m for m in p.moves if m.dst.exists() and m.dst not in sources]
    dsts: dict[Path, Move] = {}
    for m in p.moves:
        if m.dst in dsts:
            clashes.append(m)
        dsts[m.dst] = m
    if clashes:
        lines = "\n".join(f"  {m.src} → {m.dst}" for m in clashes)
        raise FileExistsError(
            f"collision: {len(clashes)} planned move(s) would overwrite an existing path.\n"
            f"Nothing was written.\n{lines}"
        )


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------

def apply(p: RenamePlan) -> dict[str, int]:
    """Execute *p*. Validation already happened in `plan`; the boards, which an open room may have
    written since, are planned again under their locks and can still refuse, before any write."""
    # The boards first, content before names, each write whole: a run cut off here has moved
    # nothing else, so running the command again finishes it.
    boards_dir = _boards_dir(p.data_root)
    pruned: set[Path] = set()

    def move(m: Move) -> None:
        m.dst.parent.mkdir(parents=True, exist_ok=True)
        m.src.rename(m.dst)
        pruned.add(m.src.parent)

    with board_locks(boards_dir, _board_files(boards_dir), p.old, p.new):
        _add_boards(p, _plan_board_files(p.data_root, p.old, p.new))
        on_boards = [m for m in p.moves if m.src.is_relative_to(boards_dir)]
        _check_collisions(RenamePlan(p.old, p.new, p.data_root, moves=on_boards))
        for src, content in p.board_writes.items():
            atomic_write_text(src, content)
        for m in on_boards:
            move(m)

    for m in p.moves:
        if not m.src.is_relative_to(boards_dir):
            move(m)

    for drop in p.drops:
        drop.path.unlink(missing_ok=True)

    for path in {e.path for e in p.edits if e.kind != "board"}:
        text = _read(path)
        if text is None:
            continue
        if path.name.endswith(".jsonl"):
            new_text, _ = _rewrite_jsonl(text, p.old, p.new)
        elif any(e.kind == "token" for e in p.edits if e.path == path):
            new_text, _ = _config_rewriter(p.old, p.frozen)(text, p.old, p.new)
        else:
            new_text, _ = _rewrite_fields(text, p.old, p.new)
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")

    _prune_empty(pruned, p.data_root)
    return p.counts()


def _prune_empty(dirs: set[Path], data_root: Path) -> None:
    """Remove directories emptied by the moves, walking up to (never past) the root."""
    for d in sorted(dirs, key=lambda x: len(x.parts), reverse=True):
        cur = d
        while cur != data_root and cur != cur.parent:
            try:
                next(cur.iterdir())
                break
            except StopIteration:
                pass
            except OSError:
                break
            parent = cur.parent
            try:
                cur.rmdir()
            except OSError:
                break
            cur = parent


# ---------------------------------------------------------------------------
# Rendering (pure — returns lines, prints nothing)
# ---------------------------------------------------------------------------

def render(p: RenamePlan, *, applied: bool) -> list[str]:
    def show(path: Path) -> str:
        rel = _rel(path, p.data_root)
        return rel.as_posix() if rel is not None else path.as_posix()

    mode = "APPLIED" if applied else "dry-run — nothing written"
    out = [f"PLAN {p.old} → {p.new}   ({mode})", ""]

    for cls in (CONFIG, HISTORY, REGEN):
        moves = [m for m in p.moves if m.cls == cls]
        edits = [e for e in p.edits if e.cls == cls]
        drops = p.drops if cls == REGEN else []
        if not (moves or edits or drops):
            continue
        out.append(f"{cls} ({len(moves) + len(edits) + len(drops)})")
        for m in moves:
            out.append(f"  MOVE   {show(m.src)} → {show(m.dst)}")
        for e in edits:
            out.append(f"  EDIT   {show(e.path)}  [{e.kind}] {e.detail}")
        for d in drops:
            out.append(f"  DELETE {show(d.path)}  ({d.reason})")
        out.append("")

    for cls, label in ((PROTECTED, "protected — dated evidence, untouched"),
                       (UNCLASSIFIED, "unclassified — untouched, review by hand")):
        rows = [path for c, path in p.skipped if c == cls]
        if not rows:
            continue
        out.append(f"{label} ({len(rows)})")
        out += [f"  SKIP   {show(r)}" for r in rows]
        out.append("")

    if p.inert:
        out.append(f"prose-only ({len(p.inert)}) — names the id in body text, untouched")
        out += [f"  KEEP   {show(i)}" for i in p.inert]
        out.append("")

    if p.reviews:
        out.append(
            f"review-by-hand ({len(p.reviews)}) — {p.old!r} is also the engine's own word; "
            f"these occurrences are not provably this advisor"
        )
        out += [f"  REVIEW {show(n.path)}  {n.detail}" for n in p.reviews]
        out.append("")

    boards_dir = _boards_dir(p.data_root)
    if any(m.src.is_relative_to(boards_dir) for m in p.moves) or p.board_writes:
        out.append(
            "boards — close the room first: an open one writes files back under the old id; "
            "running this again clears them"
        )
        out.append("")

    if p.access:
        out.append(
            f"access to allow again ({len(p.access)}) — a permission names the script file; the "
            "operator has to allow again in the room, unless it was already given to the same "
            "text under the new name"
        )
        out += [f"  GRANT  {name}" for name in p.access]
        out.append("")

    if p.notes:
        out.append(f"stale-after-rename ({len(p.notes)}) — derived ids kept by policy")
        out += [f"  NOTE   {show(n.path)}  {n.detail}" for n in p.notes]
        out.append("")

    out.append(f"SUMMARY {json.dumps(p.counts(), sort_keys=True)}")
    return out

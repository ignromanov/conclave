"""engine.live.builtins — the nine data stickers that ship with the engine (Spec 126).

One room server serves several projects, so everything here comes from the `Subject`: no root,
roster or advisor is read from the process. A source that has nothing to measure answers
`absent`, never zero; a damaged file or a failed child process is a `ValueError` whose text is
what the operator reads.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from enginelib.advisors import (
    files_for_advisor,
    registry_advisors,
    with_meta,
)
from enginelib.age import written_at
from enginelib.board.duration import format_iso, parse_iso
from enginelib.board.live import (
    AbsentResult,
    BuiltinSource,
    Level,
    ListItem,
    ListResult,
    NumberResult,
    ProgressResult,
    Result,
    SeriesPoint,
    SeriesResult,
    Source,
    TableResult,
    every_seconds,
)
from enginelib.board.registry import RoomRegistry, transcripts_home
from enginelib.checkpoint import record
from enginelib.checkpoint.store import token_for

if TYPE_CHECKING:
    from briefing.scans import ScanCtx

# `briefing` and `feedback` are imported by the sources that need them: an installed engine holds
# `engine` and `enginelib` alone, and its board and room commands load this module.
_OPTIONAL = ("briefing", "feedback")
_TEXT_MAX = 200
_LIST_MAX = 20
_TABLE_MAX = 20
_TIMEOUT_S = 10
_SCRIPTS_DIR = Path(__file__).resolve().parents[2]
_DATED = re.compile(r"(\d{4}-\d{2}-\d{2})-")
_REPO_SLUG = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_TOKEN = re.compile(r"\b(?:gh[pousr]_|github_pat_)\w+")
_SECRET_NAME = re.compile(r"TOKEN|SECRET|KEY|PASS|PAT$")
_URL_USER = re.compile(r"(?<=://)[^/\s'\"]+@")
_CI_FAILED = {"failure", "timed_out", "startup_failure"}


@dataclass(frozen=True)
class Subject:
    """Whose sticker this is: the only source of roots and names for a built-in."""

    project_id: str
    data_root: Path
    code_root: Path | None  # `None`: nothing says where this project's code is
    advisor: str
    code_why: str = ""  # why the folder that was named is not taken


@dataclass(frozen=True)
class Builtin:
    name: str
    title: str
    about: str
    every: str
    run: Callable[[Subject, Mapping[str, str]], Result]
    min_every: str = "1m"  # the room runs it no more often, whatever a board file asks


def interval_s(source: Source) -> int:
    """How often the room runs a source: what it asks, never below its built-in's shortest."""
    builtin = BUILTINS.get(source.name) if isinstance(source, BuiltinSource) else None
    asked = every_seconds(source.every)
    return max(asked, every_seconds(builtin.min_every)) if builtin else asked


def _cut(text: str) -> str:
    return text if len(text) <= _TEXT_MAX else text[: _TEXT_MAX - 1] + "…"


def _absent(reason: str) -> AbsentResult:
    return AbsentResult(show="absent", reason=_cut(reason))


def _item(text: str, note: str = "", level: Level = "ok") -> ListItem:
    return ListItem(text=_cut(text), note=_cut(note), level=level)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _json(raw: str) -> object:
    """The parsed value, or `None` for text that is not JSON: the caller names what was damaged."""
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        return None


_NO_ADVISOR = "this sticker needs an advisor's board"
_NO_CODE_ROOT = "the code folder of this project is not known"


# ── hot ───────────────────────────────────────────────────────────────────

_HOT_LINE = re.compile(r"- \[([^\]]+)\] (.+)")


def _hot(subject: Subject, args: Mapping[str, str]) -> Result:
    path = subject.data_root / "agent-memory" / "hot.md"
    if not path.is_file():
        return _absent("no hot.md in this project")
    found: list[tuple[datetime, str]] = []
    section = ""
    for line in _read(path).splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        match = _HOT_LINE.match(line) if section in ("Now", "Open threads") else None
        if not match:
            continue
        try:
            stamp = parse_iso(match[1])
        except (ValueError, OverflowError):
            continue
        found.append((stamp, match[2].strip()))
    found.sort(key=lambda pair: pair[0], reverse=True)
    # No `as_of`: an old newest entry would mark a file that was just read as out of date.
    return ListResult(
        show="list",
        items=[_item(text) for _, text in found[:10]],
        note=f"newest {format_iso(found[0][0])}" if found else "",
    )


# ── queue ─────────────────────────────────────────────────────────────────

_SNAPSHOT_FENCE = re.compile(r"^```json\s*\n(.*?)\n```", re.DOTALL | re.MULTILINE)


def _queue(subject: Subject, args: Mapping[str, str]) -> Result:
    if not subject.advisor:
        return _absent(_NO_ADVISOR)
    path = subject.data_root / "agent-memory" / "gh-cache" / f"{subject.advisor}.md"
    if not path.is_file():
        return _absent("no GitHub snapshot yet")
    from briefing.scans import queue
    from briefing.scans._gh_cache import captured_at

    # `queue.collect` reads a damaged snapshot as an empty one, which here would print a zero.
    match = _SNAPSHOT_FENCE.search(_read(path))
    items = _json(match[1]) if match else None
    taken = captured_at(path)
    if not isinstance(items, list) or taken is None:
        raise ValueError(f"damaged GitHub snapshot: {path.name}")
    try:
        items = [it for it in queue.collect(_scan_ctx(subject)) if queue.format_row(it)]
        counts = Counter(queue._priority(it) for it in items)
    except (AttributeError, KeyError, TypeError):
        raise ValueError(f"damaged GitHub snapshot: {path.name}") from None
    parts = [f"{counts[p]} {p}" for p in ("p0", "p1", "p2") if counts[p]]
    if counts[""]:
        parts.append(f"{counts['']} without a priority")
    if queue._snapshot_truncated(path):
        parts.append("snapshot truncated")
    return NumberResult(
        show="number",
        value=len(items),
        unit="open",
        note=_cut(", ".join(parts)),
        level="bad" if counts["p0"] else "ok",
        as_of=format_iso(taken),
    )


def _scan_ctx(subject: Subject) -> ScanCtx:
    """A briefing scan context built from the subject alone."""
    from briefing.scans import ScanCtx

    memory = subject.data_root / "agent-memory"
    return ScanCtx(
        advisor=subject.advisor,
        short_name=subject.advisor.split("-")[0],
        repo_root=subject.data_root,
        decisions_dir=memory / "advisors" / "decisions",
        sessions_dir=memory / "advisors" / "sessions",
        mentions_dir=memory / "advisors" / "mentions",
        gh_cache_dir=memory / "gh-cache",
        personality_path=Path(os.devnull),
        project_root=subject.code_root or Path(os.devnull),
        plans_dir=(subject.code_root or Path(os.devnull)) / ".claude" / "plans",
    )


# ── context ───────────────────────────────────────────────────────────────


def _context(subject: Subject, args: Mapping[str, str]) -> Result:
    if not subject.advisor:
        return _absent(_NO_ADVISOR)
    sessions = [
        s
        for s in RoomRegistry().load().sessions
        if s.project_id == subject.project_id and s.advisor == subject.advisor
    ]
    # A session that has just started has no transcript here yet: the one before it has.
    newest_first = sorted(sessions, key=lambda s: parse_iso(s.started_at), reverse=True)
    found = next(filter(None, (_last_context(s.session_id) for s in newest_first)), None)
    if found is None:
        return _absent("no transcript on this machine")
    tokens, as_of = found
    briefing = (
        subject.data_root / "agent-memory" / "advisors" / "briefings" / f"{subject.advisor}.md"
    )
    note = f"briefing {round(briefing.stat().st_size / 1024)} KB" if briefing.is_file() else ""
    return NumberResult(show="number", value=tokens, unit="tokens", note=note, as_of=as_of)


def _last_context(session_id: str) -> tuple[int, str] | None:
    """What the model was given on the last turn of the session's own thread, and when."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id):
        return None  # it becomes part of a glob
    paths = list(transcripts_home().glob(f"*/{session_id}.jsonl"))
    if not paths:
        return None
    path = max(paths, key=lambda p: p.stat().st_mtime)
    last = None
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"usage"' not in line:
                continue
            try:
                entry = json.loads(line)
                if entry["type"] != "assistant" or entry.get("isSidechain"):
                    continue
                usage = entry["message"]["usage"]
                size = sum(
                    int(usage.get(key) or 0)
                    for key in (
                        "input_tokens",
                        "cache_creation_input_tokens",
                        "cache_read_input_tokens",
                    )
                )
            except (
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
                RecursionError,
            ):
                continue  # a line cut mid-write, or one of another shape
            if size > 0:  # the harness writes zeros for messages no model produced
                last = size, entry.get("timestamp")
    if last is None:
        return None
    try:
        as_of = format_iso(parse_iso(last[1]))
    except (AttributeError, TypeError, ValueError, OverflowError):
        as_of = format_iso(datetime.fromtimestamp(path.stat().st_mtime, UTC))
    return last[0], as_of


# ── rhythm ────────────────────────────────────────────────────────────────


def _rhythm(subject: Subject, args: Mapping[str, str]) -> Result:
    if not subject.advisor:
        return _absent(_NO_ADVISOR)
    directory = subject.data_root / "agent-memory" / "advisors" / "sessions"
    days = [
        day
        for path in files_for_advisor(directory, subject.advisor, field="advisor")
        if (day := _date_in(path.name))
    ]
    if not days:
        return _absent("no session records yet")
    today = date.today()
    weeks = Counter((today - day).days // 7 for day in days)
    return SeriesResult(
        show="series",
        unit="sessions",
        points=[
            SeriesPoint(at=str(today - timedelta(days=7 * back + 6)), value=weeks[back])
            for back in range(7, -1, -1)
        ],
    )


def _date_in(name: str) -> date | None:
    match = _DATED.match(name)
    if not match:
        return None
    try:
        return date.fromisoformat(match[1])
    except ValueError:
        return None


# ── unfinished ────────────────────────────────────────────────────────────


def _unfinished(subject: Subject, args: Mapping[str, str]) -> Result:
    from briefing.scans import interrupted  # it imports `frontmatter`

    if not subject.advisor:
        return _absent(_NO_ADVISOR)
    handoffs = subject.data_root / "ops" / "handoffs"
    checkpoints = subject.data_root / "agent-memory" / "advisors" / "checkpoints"
    if not handoffs.is_dir() and not checkpoints.is_dir():
        return _absent("no handoffs or session records yet")

    # Not `known_advisors`: it follows CLAUDE_PROJECT_DIR, which names the server's project.
    roster: set[str] = set()
    for root in filter(None, (subject.data_root, subject.code_root)):
        roster |= registry_advisors(root / ".claude" / "skills")
        roster |= {
            p.stem
            for p in (root / ".claude" / "agents").glob("*.md")
            if not p.stem.startswith("exec-")
        }

    found: list[tuple[date, str]] = []
    for path, _, _ in interrupted.mine(_scan_ctx(subject), with_meta(roster)):
        found.append((_started(path), _title(path)))
    # The record of a session that is running now is not one that was never closed.
    # Sessions without an id share one token, so it cannot tell a running one from an old one.
    running = tuple(
        f"-{subject.advisor}-{token_for(sid)}.md"
        for sid in RoomRegistry().active_sessions(subject.project_id, subject.advisor)
        if sid != "default"
    )
    for path in files_for_advisor(checkpoints, subject.advisor, field="owner"):
        if path.name.endswith(running):
            continue
        reading = record.read(_read(path))
        # An empty record is a session that did nothing, as at session start.
        if reading.entries or reading.discarded:
            intents = [e.text for e in reading.entries if e.kind == "intent"]
            found.append((_started(path), intents[-1] if intents else path.stem))

    found.sort(key=lambda pair: pair[0], reverse=True)
    today = date.today()
    items = []
    for day, title in found[:_LIST_MAX]:
        age = max((today - day).days, 0)
        items.append(_item(title, f"{age}d", "warn" if age > 30 else "ok"))
    more = len(found) - len(items)
    return ListResult(show="list", items=items, note=f"{more} more not shown" if more else "")


def _started(path: Path) -> date:
    """The day the record was written: its name says so, a fresh clone's mtime does not."""
    return date.fromtimestamp(written_at(path))


def _title(path: Path) -> str:
    import frontmatter  # the board and room commands load this module, on a bare Python too

    try:
        post = frontmatter.load(str(path))
    except Exception:  # any malformed frontmatter: the name still identifies the file
        return path.stem
    if title := str(post.metadata.get("title") or "").strip():
        return title
    for line in post.content.splitlines():
        if line.startswith("# "):
            return line[2:].strip() or path.stem
    return path.stem


# ── feedback ──────────────────────────────────────────────────────────────


def _feedback(subject: Subject, args: Mapping[str, str]) -> Result:
    root = subject.data_root / "ops" / "feedback"
    if not (root / "_index" / "index.jsonl").is_file():
        return _absent("no feedback index yet")
    from feedback.census import read_intake

    try:
        intake = read_intake(root)
    except (AttributeError, TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError(_cut(f"damaged feedback records: {exc}")) from None
    return ProgressResult(show="progress", done=intake.resolved, total=intake.total, unit="resolved")


# ── specs ─────────────────────────────────────────────────────────────────


def _specs(subject: Subject, args: Mapping[str, str]) -> Result:
    from briefing.scans._specfm import parse_frontmatter

    counts: Counter[str] = Counter()
    for path in (subject.data_root / "ops" / "specs").glob("*/spec.md"):
        words = parse_frontmatter(_read(path)).get("status", "").split()
        word = words[0].strip(".,;:()").lower().replace("_", "-") if words else ""
        counts[word or "no status"] += 1
    if not counts:
        return _absent("no specs yet")
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    if len(ranked) > _TABLE_MAX:
        rest = sum(n for _, n in ranked[_TABLE_MAX - 1 :])
        ranked = [*ranked[: _TABLE_MAX - 1], ("other", rest)]
    return TableResult(
        show="table",
        columns=["status", "count"],
        rows=[[_cut(status), str(n)] for status, n in ranked],
    )


# ── child processes ───────────────────────────────────────────────────────


def _redact(text: str) -> str:
    for name, value in os.environ.items():
        if len(value) >= 8 and _SECRET_NAME.search(name.upper()):
            text = text.replace(value, "***")
    return _TOKEN.sub("***", _URL_USER.sub("", text))


def _last_line(*streams: str) -> str:
    for stream in streams:
        if lines := [line.strip() for line in stream.splitlines() if line.strip()]:
            return _redact(lines[-1])
    return ""


class _TimedOut(ValueError):
    pass


def _child(
    label: str, args: list[str], cwd: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise _TimedOut(f"{label}: timed out after {_TIMEOUT_S} s") from None
    except OSError as exc:
        raise ValueError(f"{label}: could not start ({exc.strerror})") from None


# ── audits ────────────────────────────────────────────────────────────────


def _audit_names() -> list[str]:
    from engine.cmd.audit import _AUDITS

    return list(_AUDITS)


def _audit_env(subject: Subject) -> dict[str, str]:
    """The server's environment, with everything that names a project replaced."""
    env = dict(os.environ)
    for name in ("ROSTER_FILE", "VOIDPAY_AI_ROOT", "CONCLAVE_GIT_REMOTE_CWD"):
        env.pop(name, None)
    env["CONCLAVE_NO_RUN_LOG"] = "1"  # a sticker's checks are not work done on the project
    env["CONCLAVE_AI_ROOT"] = str(subject.data_root)
    env["CLAUDE_PROJECT_DIR"] = str(subject.code_root)
    env["CONCLAVE_ENGINE_ROOT"] = str(_SCRIPTS_DIR.parent)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(_SCRIPTS_DIR), env.get("PYTHONPATH")]))
    return env


_SUMMARY = re.compile(r"=== Summary: (\d+) CRIT, (\d+) WARN ===")
# The words by which an audit's finding says that it did not look.
_DID_NOT_LOOK = re.compile(r"measured nothing|NOT measured|unrunnable:")


def _measured_nothing(done: subprocess.CompletedProcess[str]) -> bool:
    """Whether a failed audit says it could not look, as opposed to having found something."""
    errors = done.stderr.splitlines()
    if any(
        _DID_NOT_LOOK.search(line)
        or line.startswith(("ERROR: no ", "engine audit: ", "Traceback"))
        for line in errors
    ):
        return True
    crit = [line for line in done.stdout.splitlines() if line.startswith("CRIT: ")]
    warn = [line for line in done.stdout.splitlines() if line.startswith("WARN: ")]
    found = crit or warn
    return bool(found) and all(_DID_NOT_LOOK.search(line) for line in found)


def _audit_row(name: str, done: subprocess.CompletedProcess[str]) -> ListItem | None:
    """The row of one audit, `None` when it found nothing."""
    summary = _SUMMARY.search(done.stdout)
    # The frame of the Summary line and its zeros would take the row from the audit's name.
    counts = ""
    if summary:
        found = zip(summary.groups(), ("CRIT", "WARN"), strict=True)
        counts = ", ".join(f"{n} {word}" for n, word in found if int(n))
    if done.returncode == 0:
        # Some audits exit 0 whatever they warn about.
        warned = (
            int(summary[2])
            if summary
            else sum(line.startswith("WARN: ") for line in done.stdout.splitlines())
        )
        if not warned:
            return None
        said = counts or f"{warned} warning{'s' if warned > 1 else ''}"
        return _item(name, said, "warn")
    if _measured_nothing(done):
        return _item(name, "not measured", "warn")
    # Without a Summary, only `versions` uses exit 2 for "warnings only"; for
    # advisor-labels and stale-refs it means nothing was measured.
    warnings_only = summary[1] == "0" if summary else (name, done.returncode) == ("versions", 2)
    note = counts or _last_line(done.stderr, done.stdout)
    return _item(name, note or f"exit {done.returncode}", "warn" if warnings_only else "bad")


def _audits(subject: Subject, args: Mapping[str, str]) -> Result:
    if subject.code_root is None:
        return _absent(subject.code_why or _NO_CODE_ROOT)
    if not subject.code_root.is_dir():
        return _absent("no code checkout on this machine")
    env = _audit_env(subject)
    # `architecture-doc` reads the engine's own document, so it says nothing of another project.
    own = subject.code_root.resolve() == _SCRIPTS_DIR.parents[1]
    names = [n for n in _audit_names() if own or n != "architecture-doc"]
    rows: list[ListItem] = []
    for name in names:
        # -P: the project's own folder must not shadow the engine on the import path.
        try:
            done = _child(
                f"python -m engine audit {name}",
                [sys.executable, "-P", "-m", "engine", "audit", name],
                subject.code_root,
                env,
            )
        except _TimedOut:
            said = f"not measured: timed out after {_TIMEOUT_S} s"
            rows.append(_item(name, said, "warn"))
            continue
        if row := _audit_row(name, done):
            rows.append(row)
    # A folded sticker shows three rows: what failed, then what warns, then what did not look.
    rows.sort(key=lambda row: (row.level != "bad", row.note.startswith("not measured")))
    return ListResult(
        show="list",
        items=rows[:_LIST_MAX] or [_item(f"all {len(names)} checks pass")],
    )


# ── ci ────────────────────────────────────────────────────────────────────


def _main_repo(subject: Subject) -> str | None:
    path = subject.data_root / "roster.yaml"
    if not path.is_file():
        return None
    try:
        roster = yaml.safe_load(_read(path))
    except (yaml.YAMLError, RecursionError):
        raise ValueError("damaged roster.yaml: not valid YAML") from None
    github = roster.get("github") if isinstance(roster, dict) else None
    if not isinstance(github, dict) or not github.get("main_repo"):
        return None
    repo = str(github["main_repo"]).strip()
    if "/" not in repo:
        if not github.get("owner"):
            return None
        repo = f"{str(github['owner']).strip()}/{repo}"
    if not _REPO_SLUG.fullmatch(repo) or ".." in repo:
        raise ValueError("damaged roster.yaml: github.owner/main_repo is not a repository name")
    return repo


def _gh_api(subject: Subject, endpoint: str) -> dict:
    label = f"gh api {endpoint}"
    done = _child(label, ["gh", "api", endpoint], subject.data_root)
    if done.returncode != 0:
        said = _last_line(done.stderr)
        raise ValueError(_cut(f"{label}: exit {done.returncode}" + (f": {said}" if said else "")))
    data = _json(done.stdout)
    if not isinstance(data, dict):
        raise ValueError(f"{label}: unexpected answer")
    return data


def _ci(subject: Subject, args: Mapping[str, str]) -> Result:
    repo = _main_repo(subject)
    if repo is None:
        return _absent("no code repository declared in roster.yaml")
    branch = str(_gh_api(subject, f"repos/{repo}").get("default_branch") or "")
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", branch):
        raise ValueError(f"gh api repos/{repo}: no default branch in the answer")
    answer = _gh_api(subject, f"repos/{repo}/actions/runs?branch={branch}&per_page=20")
    runs = answer.get("workflow_runs")
    if not isinstance(runs, list) or not all(isinstance(r, dict) for r in runs):
        raise ValueError(f"gh api repos/{repo}/actions/runs: unexpected answer")
    if not runs:
        return _absent(f"no CI runs on {branch}")
    states: list[str] = []
    deciding: dict[object, int] = {}  # workflow -> its newest finished run
    for index, run_ in enumerate(runs):
        finished = run_.get("status") == "completed"
        states.append(str((run_.get("conclusion") if finished else run_.get("status")) or "unknown"))
        if finished:
            deciding.setdefault(str(run_.get("workflow_id") or run_.get("name")), index)
    red = [i for i in deciding.values() if states[i] in _CI_FAILED]
    # What made the sticker red is shown, however many newer green runs there are.
    others = [i for i in range(len(runs)) if i not in red]
    items = []
    for index in sorted(red[:5] + others[: max(5 - len(red), 0)]):
        run_, state = runs[index], states[index]
        level: Level = "bad" if state in _CI_FAILED else "warn" if state == "cancelled" else "ok"
        items.append(
            _item(
                f"{run_.get('name') or 'run'} #{run_.get('run_number')}: {state}",
                str(run_.get("created_at") or "")[:10],
                level,
            )
        )
    return ListResult(show="list", items=items, level="bad" if red else "ok")


# ── registry ──────────────────────────────────────────────────────────────


def _readable(
    run: Callable[[Subject, Mapping[str, str]], Result],
) -> Callable[[Subject, Mapping[str, str]], Result]:
    """A file that cannot be read is a failed run with a reason, like any other."""

    def wrapped(subject: Subject, args: Mapping[str, str]) -> Result:
        try:
            return run(subject, args)
        except ModuleNotFoundError as exc:
            folder = (exc.name or "").partition(".")[0]
            if folder not in _OPTIONAL:
                raise
            return _absent(f"the engine's {folder} folder is not installed here")
        except OSError as exc:
            name = Path(exc.filename).name if exc.filename else "a file"
            raise ValueError(f"cannot read {name}: {exc.strerror}") from None

    return wrapped


BUILTINS: dict[str, Builtin] = {
    name: Builtin(name, title, about, every, _readable(run), min_every)
    for name, title, about, every, min_every, run in (
        ("hot", "Hot memory", "The newest live entries of hot.md", "5m", "1m", _hot),
        ("queue", "Queue", "Open issues by priority, from the GitHub snapshot", "15m", "1m", _queue),
        ("context", "Context", "Size of the last session's context", "5m", "1m", _context),
        ("rhythm", "Rhythm", "Sessions per week, last 8 weeks", "6h", "1m", _rhythm),
        ("unfinished", "Unfinished", "Handoffs and sessions never closed", "1h", "1m", _unfinished),
        ("feedback", "Feedback", "Feedback items resolved", "1h", "1m", _feedback),
        ("specs", "Specs", "Specs by status", "6h", "1m", _specs),
        ("audits", "Audits", "Failing engine checks", "6h", "1h", _audits),
        ("ci", "CI", "Latest runs on the default branch", "15m", "5m", _ci),
    )
}

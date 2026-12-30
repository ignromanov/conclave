"""engine.live.runner — one run of a data sticker: choose, execute, check, store (Spec 126).

A built-in runs as engine code. An agent's script runs only through `run_sandboxed`, and only
after every check that needs no run has passed: its file, its needs and the operator's grant of
these very bytes, the paths it may read and the secrets it names. The value of a secret it was
given is kept out of the result, the cache and every error text.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Literal

from engine.live.builtins import BUILTINS, Subject
from engine.live.sandbox import Access, RunRefused, run_sandboxed
from engine.live.sandbox_probe import SCRATCH
from enginelib.board.duration import format_iso
from enginelib.board.files import BoardDamagedError
from enginelib.board.grants import GrantBook, check_needs
from enginelib.board.live import (
    Needs,
    Result,
    ScriptSource,
    Source,
    parse_result,
    plain_text,
    read_source,
    result_text,
)
from enginelib.board.live_cache import LiveCache, LiveEntry, source_key
from enginelib.board.models import BoardItem
from enginelib.board.registry import RoomRegistry
from enginelib.board.store import BoardStore
from enginelib.board.validators import check_no_secrets

_REASON_MAX = 300
# A shorter secret cannot be told from ordinary text, so it is not passed to a script at all.
_SECRET_MIN = 8
_SCRIPT_MAX = 1024 * 1024
# A coding line as Python knows one, and more: any line that holds these words.
_CODING = re.compile(r"coding[:=]\s*([-_.\w]+)", re.IGNORECASE)
_UTF8 = re.compile(r"utf[-_]?8", re.IGNORECASE)


class NotText(RunRefused):
    """A script that is not UTF-8 text: what it would run cannot be shown."""


class NotAsShown(RunRefused):
    """A script its interpreter may read otherwise than the text shows it."""


def _read_otherwise(name: str, text: str) -> str:
    """Why the text is not what would run, or nothing. How to put it right is part of it."""
    suffix = Path(name).suffix.lower()
    if suffix == ".sh" and "\r" in text:
        return (
            "it holds a CR, which bash does not read as the end of a line; "
            "save it with LF line ends (tr -d '\\r')"
        )
    if suffix != ".py":
        return ""
    # Python is started on the text, but a child of `multiprocessing` runs the file again and
    # obeys a coding line, which can turn a comment into code. The first three lines are taken
    # under every split that Python or `splitlines` knows.
    splits = (text.split("\n"), re.split(r"\r\n|\r|\n", text), text.splitlines())
    for line in (line for lines in splits for line in lines[:3]):
        for declared in _CODING.findall(line):
            if not _UTF8.fullmatch(declared):
                return (
                    f"its first lines declare the coding {declared[:40]!r}, under which Python "
                    "may run other code than is shown; save it as UTF-8 and remove that line"
                )
    return ""


class SecretPrinted(ValueError):
    """A run whose output holds a secret."""


def read_script(subject: Subject, source: ScriptSource) -> bytes:
    """The bytes of the advisor's script, from one open that follows no link.

    `RunRefused` for a file of another advisor, a link at any level of the scripts folder or
    anything that is not a regular file there, and for one that would not run as it reads.
    """
    advisor, _, name = source.file.partition("/")
    root = Path(subject.data_root).resolve()
    folder = BoardStore(root).boards_dir / "scripts"

    def refused(why: str) -> RunRefused:
        return RunRefused("bad_source", f"cannot run the script {source.file} of {folder}: {why}")

    if advisor != subject.advisor:
        raise refused(f"it is not in the folder of {subject.advisor}")
    # The folders above may be links of the machine's own, but not ones that lead out of DATA.
    if not folder.resolve().is_relative_to(root):
        raise refused("a link leads it out of the project's data")
    opened: list[int] = []
    try:
        opened.append(os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW))
        inside = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        opened.append(os.open(advisor, inside, dir_fd=opened[-1]))
        # Without O_NONBLOCK a pipe put there would hold the run for ever.
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        opened.append(os.open(name, flags, dir_fd=opened[-1]))
        if not stat.S_ISREG(os.fstat(opened[-1]).st_mode):
            raise refused("it is not a regular file")
        with open(opened[-1], "rb", closefd=False) as handle:
            data = handle.read(_SCRIPT_MAX + 1)
        if len(data) > _SCRIPT_MAX:
            raise refused("it is larger than 1 MiB")
        # An interpreter may read other bytes than a reader is shown: bash drops a NUL.
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = "\0"
        if "\0" in text:
            raise NotText("bad_source", f"cannot run the script {source.file}: it is not UTF-8 text")
        if why := _read_otherwise(name, text):
            raise NotAsShown("bad_source", f"cannot run the script {source.file}: {why}")
        return data
    except FileNotFoundError:
        raise refused("there is no such file") from None
    except OSError:
        raise refused("it or a folder on the way is a link, or cannot be read") from None
    finally:
        for descriptor in opened:
            os.close(descriptor)


def _written(said: str, data_root: Path) -> Path:
    """Where a read path leads if no link is on its way."""
    if said == "~" or said.startswith("~/"):
        said = f"{Path.home().resolve()}/{said[2:]}"
    return Path(os.path.normpath(data_root / said))  # an absolute `said` replaces the root


def read_paths(subject: Subject, needs: Needs) -> tuple[Path, ...]:
    """The read paths as the run gets them. None may pass through a link: what the operator
    allowed is what was written, and a link can be pointed elsewhere at any time."""
    roots = [Path(r).resolve() for r in (subject.data_root, subject.code_root) if r]
    found = []
    for said in needs.read:
        relative = not said.startswith(("/", "~"))
        try:
            spelled = subject.data_root / said if relative else Path(said).expanduser()
            path = spelled.resolve()
            if relative and not any(path.is_relative_to(root) for root in roots):
                raise ValueError("it leads out of the project")
            check_needs(Needs(read=[str(path)]))
            if path != _written(said, roots[0]):
                raise ValueError(f"a link is on the way; write {path} instead")
        except (OSError, RuntimeError, ValueError) as exc:
            raise RunRefused("bad_source", f"cannot give read access to {said!r}: {exc}") from None
        found.append(path)
    return tuple(found)


def _secrets(names: list[str]) -> dict[str, str]:
    given = {}
    for name in names:
        value = os.environ.get(name, "")
        if not value:
            raise RunRefused("secret_missing", f"there is no value for {name} in the environment")
        if len(value.strip()) < _SECRET_MIN:
            raise RunRefused(
                "secret_missing",
                f"the value of {name} is shorter than {_SECRET_MIN} characters, too short to be "
                "kept out of a result, so it is not passed",
            )
        given[name] = value
    return given


def _forms(values: Iterable[str]) -> set[str]:
    """How a value, or a line of it, may look in an output: as it is and inside JSON."""
    parts = {p.strip() for v in values for p in (v, *v.splitlines(), plain_text(v))}
    return {
        form
        for part in parts
        if len(part) >= _SECRET_MIN
        for form in (
            part,
            json.dumps(part)[1:-1],
            json.dumps(part, ensure_ascii=False)[1:-1],
            part.replace("/", "\\/"),
        )
    }


def _holds(texts: Iterable[str], forms: set[str]) -> bool:
    return any(form in text for text in texts for form in forms)


def _holds_a_piece(text: str, forms: set[str]) -> bool:
    """For an error text, which holds only an end of stderr: a cut value counts as well."""
    return any(
        form[start : start + _SECRET_MIN] in text
        for form in forms
        for start in range(len(form) - _SECRET_MIN + 1)
    )


def _checked_output(output: str, forms: set[str]) -> Result:
    """The patterns and the values first, on all that was printed, then the shape."""
    given = "the output holds the value of a secret the script was given"
    if _holds([output], forms):
        raise SecretPrinted(given)
    if hits := check_no_secrets(output):
        raise SecretPrinted(f"possible secret in the output ({', '.join(hits)})")
    result = parse_result(output)
    data = result.model_dump(mode="json")
    # Escapes in the output hide a value until it is read.
    texts = [*_strings(data), result_text(result), json.dumps(data, ensure_ascii=False)]
    if _holds(texts, forms):
        raise SecretPrinted(given)
    return result


def _room_roots() -> tuple[Path, ...]:
    """The DATA and CODE roots of every project the room knows, which a script is to see nothing
    of. Read for each run, so a project registered later counts from the next one."""
    registry = RoomRegistry()
    try:
        roots: list[Path] = []
        for entry in registry.all_projects():
            # Hidden even where it is not taken as that project's own: hiding more is safe.
            data_root = Path(entry.data_root)
            recorded = Path(entry.code_root) if entry.code_root else None
            roots.append(data_root)
            if recorded and recorded.is_dir():
                roots.append(recorded)
            if data_root.name == ".conclave":
                roots.append(data_root.parent)
    except (BoardDamagedError, OSError) as exc:
        raise RunRefused(
            "registry",
            f"cannot tell which folders to hide: {registry.path} cannot be read "
            f"({type(exc).__name__})",
        ) from None
    return tuple(dict.fromkeys(roots))


def _run_copy(
    source: ScriptSource,
    data: bytes,
    access: Access,
    avoid: tuple[Path, ...],
    others: tuple[Path, ...],
) -> str:
    """Run a private copy of the bytes that were checked, from a folder of its own."""
    with tempfile.TemporaryDirectory(dir=SCRATCH, prefix="conclave-script-") as folder:
        copy = Path(folder) / source.file.partition("/")[2]
        with open(os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as handle:
            handle.write(data)
        return run_sandboxed(copy, access, cwd=copy.parent, avoid=avoid, others=others)


def _run_script(subject: Subject, source: ScriptSource) -> Result:
    data = read_script(subject, source)
    needs = source.needs
    # Resolved: the sandbox refuses a path to open that is not, and a root may be a link.
    data_root = Path(subject.data_root).resolve()
    code_root = Path(subject.code_root).resolve() if subject.code_root else None
    project = tuple(r for r in (data_root, code_root) if r)
    read = project
    network: tuple[str, ...] = ()
    given: dict[str, str] = {}
    if not needs.is_empty():
        try:
            check_needs(needs)
        except ValueError as exc:
            raise RunRefused("bad_source", str(exc)) from None
        sha256 = hashlib.sha256(data).hexdigest()
        if not GrantBook().allows(subject.project_id, data_root, source.file, sha256, needs):
            raise RunRefused("needs_grant", "the operator has not allowed what this script asks for")
        read, network = read_paths(subject, needs), tuple(needs.network)
        given = _secrets(needs.secrets)
    env = {**given, "CONCLAVE_DATA": str(data_root)}
    if code_root:
        env["CONCLAVE_CODE"] = str(code_root)
    forms = _forms(given.values())
    others = _room_roots()
    try:
        access = Access(read=read, network=network, env=env)
        output = _run_copy(source, data, access, project, others)
        return _checked_output(output, forms)
    except SecretPrinted:
        raise
    except Exception as exc:
        if _holds_a_piece(str(exc), forms):
            hidden = "the error holds the value of a secret the script was given; it is not shown"
            if isinstance(exc, RunRefused):
                raise RunRefused(exc.code, hidden) from None
            raise ValueError(hidden) from None
        raise


def run_source(subject: Subject, source: Source) -> Result:
    """The result of one run, `RunRefused` when it may not run, `ValueError` when it fails."""
    if isinstance(source, ScriptSource):
        return _run_script(subject, source)
    builtin = BUILTINS.get(source.name)
    if builtin is None:
        raise RunRefused(
            "bad_source", f"no built-in {source.name!r} (there are: {', '.join(BUILTINS)})"
        )
    return builtin.run(subject, source.args)


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    return [s for part in value for s in _strings(part)] if isinstance(value, list) else []


def _secrets_in(result: Result) -> list[str]:
    """Rules matched by any text of the result, as stored or as an agent reads it."""
    texts = [*_strings(result.model_dump(mode="json")), result_text(result)]
    "".join(texts).encode("utf-8")  # what cannot be written is a failed run, found here
    return sorted({rule for text in texts for rule in check_no_secrets(text)})


def _reason(text: str) -> str:
    """One line, short, and only the rule name when the text holds a secret."""
    hits = check_no_secrets(text) or check_no_secrets(plain_text(text))
    if hits:
        return f"the reason holds a possible secret ({', '.join(hits)})"
    line = plain_text(text.encode("utf-8", "replace").decode("utf-8"))
    return line if len(line) <= _REASON_MAX else line[: _REASON_MAX - 1] + "…"


def _unstored(
    now: datetime,
    status: Literal["failed", "blocked"],
    code: str,
    reason: str,
    source: Source | None = None,
) -> LiveEntry:
    return LiveEntry(
        source_key=source_key(source) if source else "",
        status=status,
        tried_at=format_iso(now),
        reason_code=code,
        reason=_reason(reason),
    )


def run_item(
    store: BoardStore,
    key: str,
    item: BoardItem,
    subject: Subject,
    now: datetime,
    *,
    still_there: Callable[[], bool] | None = None,
    keep_blocked: bool = True,
) -> LiveEntry:
    """Run the item's source and keep what came of it. Never raises.

    `still_there` is asked after the run: when it says no, nothing is written. Without
    `keep_blocked` a run that may not start is not stored either: it can be true of the caller's
    shell alone, and the cache is the room's. The cache takes the board's lock, so the caller must
    not hold it.
    """
    try:
        source = read_source(item)
    except Exception as exc:
        return _unstored(now, "blocked", "bad_source", str(exc))
    if source is None:
        return _unstored(now, "blocked", "bad_source", "the item has no source")

    result: Result | None = None
    status, code, reason = "failed", "error", ""
    try:
        if isinstance(source, ScriptSource) and item.by not in ("", subject.advisor):
            raise RunRefused("bad_source", f"the sticker of {item.by} cannot run this script")
        result = run_source(subject, source)
        hits = _secrets_in(result)
        if hits:
            result = None
            code, reason = "secret", f"possible secret in the result ({', '.join(hits)})"
    except RunRefused as exc:
        status, code, reason = "blocked", exc.code, exc.detail
    except SecretPrinted as exc:
        code, reason = "secret", str(exc)
    except Exception as exc:
        result = None
        said = str(exc) if isinstance(exc, ValueError) else f"{type(exc).__name__}: {exc}"
        reason = said or type(exc).__name__

    try:
        there = still_there is None or still_there()
    except Exception as exc:
        said = f"could not check that the sticker is still there: {type(exc).__name__}: {exc}"
        return _unstored(now, "failed", "check", said, source)
    if not there:
        return _unstored(now, "blocked", "discarded", "removed or changed while it ran", source)
    if status == "blocked" and result is None and not keep_blocked:
        return _unstored(now, "blocked", code, reason, source)
    try:
        cache = LiveCache(store, key)
        if result is not None and not reason:
            return cache.good(item.id, source, result, now)
        return cache.bad(item.id, source, status, code, _reason(reason), now)
    except Exception as exc:
        said = f"the result could not be stored: {type(exc).__name__}: {exc}"
        return _unstored(now, "failed", "cache", said, source)

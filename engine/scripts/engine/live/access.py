"""engine.live.access — what the room shows before a grant, and the giving of it (Spec 126, 5.4).

Both read the script again, with the runner's `read_script`. A grant is made from what is read at
that moment: the posted hash and needs are only compared with it, never stored.
"""
from __future__ import annotations

import difflib
import hashlib
import threading
from pathlib import Path
from typing import Any

from engine.live.builtins import BUILTINS, Subject
from engine.live.runner import NotAsShown, NotText, read_paths, read_script
from engine.live.sandbox import RunRefused
from enginelib.board.duration import format_iso, utc_now
from enginelib.board.grants import Grant, GrantBook, check_needs, same_needs
from enginelib.board.live import Needs, ScriptSource, Source

#: Scripts this server has shown and may be asked to compare with.
_SHOWN_MAX = 32


class AccessRefused(Exception):
    """An answer the page words by `code`; `detail` says what exactly is wrong."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        self.status = status
        self.code = code
        super().__init__(detail)


class Shown:
    """What the operator was last shown, by script and hash, to say what changed since."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: dict[tuple[str, ...], tuple[str, Needs]] = {}

    def keep(self, key: tuple[str, ...], text: str, needs: Needs) -> None:
        with self._lock:
            self._seen.pop(key, None)
            self._seen[key] = (text, needs)
            while len(self._seen) > _SHOWN_MAX:
                del self._seen[next(iter(self._seen))]

    def get(self, key: tuple[str, ...]) -> tuple[str, Needs] | None:
        with self._lock:
            return self._seen.get(key)


def _script(subject: Subject, source: ScriptSource) -> tuple[bytes, str]:
    try:
        data = read_script(subject, source)
    except NotText as exc:
        raise AccessRefused(400, "not_text", exc.detail) from None
    except NotAsShown as exc:
        raise AccessRefused(400, "not_as_shown", exc.detail) from None
    except RunRefused as exc:
        raise AccessRefused(404, "not_found", exc.detail) from None
    return data, data.decode("utf-8")


def _asked(source: ScriptSource) -> None:
    if source.needs.is_empty():
        raise AccessRefused(400, "no_needs", "this script asks for no access")


def unshown(file: str, why: AccessRefused) -> dict[str, Any]:
    """What is left to show of a granted script that cannot be read: its grant can be taken back."""
    return {"file": file, "had_grant": True, "unshown": {"code": why.code, "detail": str(why)}}


def _reads(subject: Subject, needs: Needs) -> list[dict[str, str]]:
    """Refuses needs no grant may give; for each read path, what was written and where it leads."""
    try:
        check_needs(needs)
        paths = read_paths(subject, needs)
    except RunRefused as exc:
        raise AccessRefused(400, "bad_needs", exc.detail) from None
    except ValueError as exc:
        raise AccessRefused(400, "bad_needs", str(exc)) from None
    return [{"said": said, "leads": str(path)} for said, path in zip(needs.read, paths, strict=True)]


def _diff(before: str, now: str) -> str | None:
    """Split at `\\n` alone: a changed line end or final newline is a change too."""
    lines = difflib.unified_diff(before.split("\n"), now.split("\n"), "before", "now", lineterm="")
    return "\n".join(lines) or None


def describe(subject: Subject, source: Source, shown: Shown, since: str = "") -> dict[str, Any]:
    """The script, what it asks and what changed: since the hash `since` the page showed, when
    this server still has it, else since the last grant."""
    if not isinstance(source, ScriptSource):
        builtin = BUILTINS.get(source.name)
        if builtin is None:
            raise AccessRefused(404, "not_found", f"no built-in {source.name!r}")
        return {"builtin": builtin.name, "about": builtin.about}
    data, text = _script(subject, source)
    _asked(source)
    reads = _reads(subject, source.needs)
    sha256 = hashlib.sha256(data).hexdigest()
    book = GrantBook()
    grant = book.last(subject.project_id, subject.data_root, source.file)
    at = (subject.project_id, str(subject.data_root), source.file)
    base = shown.get((*at, since)) if since else None
    compared = "shown" if base else "grant" if grant else None
    if base is None and grant:
        base = (grant.text, grant.needs)
    shown.keep((*at, sha256), text, source.needs)
    return {
        "file": source.file,
        "advisor": subject.advisor,
        "text": text,
        "sha256": sha256,
        "needs": source.needs.model_dump(mode="json"),
        "reads": reads,
        "granted": book.allows(
            subject.project_id, subject.data_root, source.file, sha256, source.needs
        ),
        "had_grant": grant is not None,
        "compared": compared,
        "changed": _diff(base[0], text) if base else None,
        "before": base[1].model_dump(mode="json") if base else None,
    }


def allow(subject: Subject, source: Source, sha256: str, needs: Needs) -> str:
    """Grant what was shown, if it is still what is there. Returns the script's file."""
    if not isinstance(source, ScriptSource):
        raise AccessRefused(400, "builtin", "a built-in needs no grant")
    data, text = _script(subject, source)
    _asked(source)
    _reads(subject, source.needs)
    if hashlib.sha256(data).hexdigest() != sha256 or not same_needs(source.needs, needs):
        raise AccessRefused(409, "source_changed", "the script or what it asks has changed")
    GrantBook().give(
        Grant(
            project_id=subject.project_id,
            data_root=str(Path(subject.data_root).resolve()),
            file=source.file,
            sha256=sha256,
            needs=source.needs,
            granted_at=format_iso(utc_now()),
            text=text,
        )
    )
    return source.file

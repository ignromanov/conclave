"""engine.live.runner — one run of a data sticker: choose, execute, check, store (Spec 126)."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Literal

from engine.live.builtins import BUILTINS, Subject
from enginelib.board.duration import format_iso
from enginelib.board.live import (
    Result,
    ScriptSource,
    Source,
    plain_text,
    read_source,
    result_text,
)
from enginelib.board.live_cache import LiveCache, LiveEntry, source_key
from enginelib.board.models import BoardItem
from enginelib.board.store import BoardStore
from enginelib.board.validators import check_no_secrets

_REASON_MAX = 300


class RunRefused(Exception):
    """A source that was not run: `code` is `sandbox_missing`, `needs_grant` or `bad_source`."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def run_source(subject: Subject, source: Source) -> Result:
    """The result of one run, `RunRefused` when it may not run, `ValueError` when it fails."""
    if isinstance(source, ScriptSource):
        raise RunRefused(
            "sandbox_missing",
            "a script source needs the sandbox, which this version does not have yet",
        )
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
) -> LiveEntry:
    """Run the item's source and keep what came of it. Never raises.

    `still_there` is asked after the run: when it says no, nothing is written. The cache takes
    the board's lock, so the caller must not hold it.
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
        result = run_source(subject, source)
        hits = _secrets_in(result)
        if hits:
            result = None
            code, reason = "secret", f"possible secret in the result ({', '.join(hits)})"
    except RunRefused as exc:
        status, code, reason = "blocked", exc.code, exc.detail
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
    try:
        cache = LiveCache(store, key)
        if result is not None and not reason:
            return cache.good(item.id, source, result, now)
        return cache.bad(item.id, source, status, code, _reason(reason), now)
    except Exception as exc:
        said = f"the result could not be stored: {type(exc).__name__}: {exc}"
        return _unstored(now, "failed", "cache", said, source)

"""enginelib.board.live_cache — the last result of every data sticker on one board.

The runner writes it and the room reads it, from other threads and processes, so a write is
atomic and made under the board's lock. It lives in `.runtime/`, outside git, and only saves a
run: what cannot be read in it counts as no result and is written over.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, FiniteFloat

from enginelib.board.duration import format_iso, parse_iso
from enginelib.board.files import atomic_write_text
from enginelib.board.live import (
    Result,
    Source,
    every_seconds,
    parse_json_result,
    parse_result,
    read_source,
    result_numeric,
    value_summary,
)
from enginelib.board.models import MAX_ABOUT_CHARS
from enginelib.board.store import BoardStore, cut

_HISTORY = 60
_FAILURES_TO_SLOW = 3
_SLOW = timedelta(hours=1)


def _checked_time(raw: str) -> str:
    try:
        parse_iso(raw)
    except OverflowError:  # the offset leaves the years 1..9999
        raise ValueError("not an ISO 8601 time") from None
    return raw


def _checked_result(data: dict[str, Any]) -> dict[str, Any]:
    parse_result(json.dumps(data))
    return data


def _text(raw: str) -> str:
    """A script's bytes need not be valid text, and the file is written as UTF-8."""
    return raw.encode("utf-8", "replace").decode("utf-8")


Time = Annotated[str, AfterValidator(_checked_time)]


class LiveEntry(BaseModel):
    source_key: str  # sha256 of the source as canonical JSON
    status: Literal["ok", "failed", "blocked"]
    # The last good result, kept through failures.
    result: Annotated[dict[str, Any], AfterValidator(_checked_result)] | None = None
    as_of: Time | None = None  # result.as_of, else the time of the good run
    tried_at: Time
    reason_code: str = ""
    reason: str = ""
    failures: int = 0
    points: list[tuple[Time, FiniteFloat]] = Field(default_factory=list)


def source_key(source: Source) -> str:
    """What a result belongs to: a changed source takes over nothing from the old one."""
    canonical = json.dumps(source.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def current_entry(
    entries: dict[str, LiveEntry], item_id: str, source: Source
) -> LiveEntry | None:
    """The item's entry, unless it belongs to a source the item no longer has."""
    entry = entries.get(item_id)
    return entry if entry and entry.source_key == source_key(source) else None


def next_due(
    entry: LiveEntry | None, source: Source, now: datetime, every_s: int | None = None
) -> datetime:
    """When the source should run again: `now` or earlier means at once. `every_s` is the
    interval to keep when it is not the one the source states."""
    if entry is None or entry.source_key != source_key(source):
        return now
    tried = parse_iso(entry.tried_at)
    if tried > now:  # the clock went back: waiting for it could take any time
        return now
    wait = timedelta(seconds=every_s or every_seconds(source.every))
    if entry.status == "failed" and entry.failures >= _FAILURES_TO_SLOW:
        wait = max(wait, _SLOW)
    return tried + wait


def _serialized(entries: dict[str, LiveEntry]) -> str:
    """The file's text, or `ValueError` (too deep, not valid text).

    `load` checks each entry with this too: one it let through and `_write` could not put back
    would stop every later write.
    """
    items = {i: e.model_dump(mode="json") for i, e in entries.items()}
    text = json.dumps({"items": items}, indent=2, ensure_ascii=False) + "\n"
    text.encode("utf-8")
    return text


class LiveCache:
    """One board's results.

    `good`, `bad` and `drop_missing` take the board's own lock, which is not re-entrant: a
    caller must not hold it.
    """

    def __init__(self, store: BoardStore, key: str) -> None:
        self.store = store
        self.key = store._key(key)
        self.path = store.runtime_dir / "live" / f"{store._runtime_stem(self.key)}.json"

    def load(self) -> dict[str, LiveEntry]:
        """Entries by item id. An unreadable file or entry is left out."""
        try:
            return self._read()
        except OSError:
            return {}

    def _read(self) -> dict[str, LiveEntry]:
        """As `load`, but an `OSError` other than a missing file is raised.

        A write starts here: taking a passing fault for an empty file would lose every result.
        """
        try:
            items = json.loads(self.path.read_text(encoding="utf-8"))["items"].items()
        except FileNotFoundError:
            return {}
        except (ValueError, RecursionError, LookupError, TypeError, AttributeError):
            return {}
        entries: dict[str, LiveEntry] = {}
        for item_id, data in items:
            try:
                entry = LiveEntry.model_validate(data)
                _serialized({item_id: entry})
            except (ValueError, RecursionError):
                continue
            entries[item_id] = entry
        return entries

    def good(self, item_id: str, source: Source, result: Result, now: datetime) -> LiveEntry:
        key = source_key(source)
        # One way of writing a time: the page does not read every form Python accepts.
        as_of = format_iso(parse_iso(result.as_of)) if result.as_of else format_iso(now)
        number = result_numeric(result)
        with self.store._lock(self.key):
            entries = self._read()
            old = entries.get(item_id)
            points = old.points if old and old.source_key == key else []
            if number is not None:
                # A source read again may still be as of the same moment: one point, not two.
                earlier = [p for p in points if p[0] != as_of]
                points = [*earlier, (as_of, number)][-_HISTORY:]
            entry = entries[item_id] = LiveEntry(
                source_key=key,
                status="ok",
                result=result.model_dump(mode="json"),
                as_of=as_of,
                tried_at=format_iso(now),
                points=points,
            )
            self._write(entries)
        return entry

    def bad(
        self, item_id: str, source: Source, status: str, code: str, reason: str, now: datetime
    ) -> LiveEntry:
        """A run that gave nothing: `failed` counts toward slowing down, `blocked` does not."""
        key = source_key(source)
        with self.store._lock(self.key):
            entries = self._read()
            old = entries.get(item_id)
            if old and old.source_key != key:
                old = None
            failures = old.failures if old else 0
            entry = entries[item_id] = LiveEntry.model_validate(
                {
                    "source_key": key,
                    "status": status,
                    "result": old.result if old else None,
                    "as_of": old.as_of if old else None,
                    "tried_at": format_iso(now),
                    "reason_code": _text(code),
                    "reason": _text(reason),
                    "failures": failures + (status == "failed"),
                    "points": old.points if old else [],
                }
            )
            self._write(entries)
        return entry

    def drop_missing(self, item_ids: set[str]) -> None:
        """Forget the results of items that are no longer on the board."""
        with self.store._lock(self.key):
            entries = self._read()
            kept = {i: e for i, e in entries.items() if i in item_ids}
            if len(kept) != len(entries):
                self._write(kept)

    def _write(self, entries: dict[str, LiveEntry]) -> None:
        self.store.ensure_runtime_gitignore()
        atomic_write_text(self.path, _serialized(entries))


def about_value(store: BoardStore, key: str, item_id: str) -> str:
    """What the sticker shows now, for a comment to keep: `74 tasks (6 p1), 2026-12-26T04:41Z`.

    Empty for a plain note, for a sticker that has no value of its current source, and for a
    board or a cache that cannot be read: a comment is never refused for want of this.
    """
    try:
        board = store._read_durable(store._key(key))
        item = next((it for it in board.items if it.id == item_id), None) if board else None
        source = read_source(item) if item else None
        if source is None:
            return ""
        entry = current_entry(LiveCache(store, key).load(), item_id, source)
        if entry is None or entry.result is None or entry.as_of is None:
            return ""
        when = f", {format_iso(parse_iso(entry.as_of))[:16]}Z"
        said = value_summary(parse_json_result(entry.result))
    except (OSError, ValueError):
        return ""
    return cut(said, MAX_ABOUT_CHARS - len(when)) + when

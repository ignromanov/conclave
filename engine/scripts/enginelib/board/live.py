"""enginelib.board.live — shapes of a data sticker: its source and what a run prints (Spec 126).

A source is checked here and nowhere else in the board models: `BoardItem.source` stays raw,
so one that arrived malformed through git fails its own sticker and not the whole board.
A result is untrusted text from a script; `parse_result` refuses what does not fit the shape.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from enginelib.board.duration import parse_iso
from enginelib.board.files import explain, validated
from enginelib.board.models import UNREADABLE_SOURCE, BoardItem

_EVERY_RE = re.compile(r"([1-9][0-9]*)([mh])")
_MIN_EVERY_S, _MAX_EVERY_S = 60, 24 * 3600
_SCRIPT_FILE = r"^[a-z0-9-]+/[A-Za-z0-9_-]+\.(py|sh|js)$"
_LEVEL_MARKS = {"ok": "", "warn": " ⚠ warn", "bad": " ✗ bad"}


def every_seconds(raw: str) -> int:
    """`15m`, `2h` as seconds, from one minute to a day."""
    match = _EVERY_RE.fullmatch(raw)
    seconds = int(match[1]) * (60 if match[2] == "m" else 3600) if match else 0
    if not _MIN_EVERY_S <= seconds <= _MAX_EVERY_S:
        raise ValueError("interval must be from 1m to 24h, like 15m or 2h")
    return seconds


def _checked_every(raw: str) -> str:
    every_seconds(raw)
    return raw


Every = Annotated[str, AfterValidator(_checked_every)]


# ── sources ───────────────────────────────────────────────────────────────


class Needs(BaseModel):
    """What a script asks for beyond the default sandbox. An unknown ask is refused."""

    model_config = ConfigDict(extra="forbid")

    network: list[str] = Field(default_factory=list)
    secrets: list[str] = Field(default_factory=list)
    read: list[str] = Field(default_factory=list)

    def is_empty(self) -> bool:
        return not (self.network or self.secrets or self.read)


class BuiltinSource(BaseModel):
    type: Literal["builtin"]
    name: str
    args: dict[str, str] = Field(default_factory=dict)
    every: Every = "15m"


class ScriptSource(BaseModel):
    type: Literal["script"]
    file: str = Field(pattern=_SCRIPT_FILE)
    needs: Needs
    every: Every = "15m"


Source = BuiltinSource | ScriptSource
_SOURCES: dict[str, type[BuiltinSource] | type[ScriptSource]] = {
    "builtin": BuiltinSource,
    "script": ScriptSource,
}


def read_source(item: BoardItem) -> Source | None:
    """The item's source, `None` for a plain item, `ValueError` with a reason for a bad one."""
    raw = item.source
    if raw is None:
        return None
    if (item.kind, item.scope, item.author) != ("card", "permanent", "agent"):
        raise ValueError("a source is allowed only on a permanent agent card")
    if raw == UNREADABLE_SOURCE:
        raise ValueError("bad source: nested too deep or not valid text")
    kind = raw.get("type") if isinstance(raw, dict) else None
    model = _SOURCES.get(kind) if isinstance(kind, str) else None
    if model is None:
        raise ValueError("bad source: expected an object with type 'builtin' or 'script'")
    try:
        return validated(model, raw)
    except ValueError as exc:
        raise ValueError(f"bad source: {exc}") from None


# ── results ───────────────────────────────────────────────────────────────


def _checked_time(raw: str) -> str:
    try:
        parse_iso(raw)
    except (ValueError, OverflowError):  # overflow: the offset leaves the years 1..9999
        raise ValueError("not an ISO 8601 time") from None
    return raw


def _not_blank(raw: str) -> str:
    if not raw.strip():
        raise ValueError("must not be blank")
    return raw


Text = Annotated[str, Field(max_length=200)]


def _exact_in_the_page(value: float) -> float:
    if not -(2**53) <= value <= 2**53:  # false for NaN and infinity too
        raise ValueError("number out of range")
    return value


# Whole numbers stay whole, so 74 does not read back as 74.0.
Number = Annotated[int | float, AfterValidator(_exact_in_the_page)]
Level = Literal["ok", "warn", "bad"]


class _Shape(BaseModel):
    """Strict, so `"74"` and `true` are not numbers. Unknown fields are dropped."""

    model_config = ConfigDict(strict=True)


class _ResultBase(_Shape):
    note: Text = ""
    level: Level = "ok"
    as_of: Annotated[Text, AfterValidator(_checked_time)] | None = None


class NumberResult(_ResultBase):
    show: Literal["number"]
    value: Number
    unit: Text = ""
    was: Number | None = None


class ListItem(_Shape):
    text: Text
    note: Text = ""
    level: Level = "ok"


class ListResult(_ResultBase):
    show: Literal["list"]
    items: list[ListItem] = Field(max_length=20)


class TableResult(_ResultBase):
    show: Literal["table"]
    columns: list[Text] = Field(min_length=1, max_length=5)
    rows: list[list[Text]] = Field(max_length=20)

    @model_validator(mode="after")
    def _rows_fit_the_columns(self) -> TableResult:
        if any(len(row) != len(self.columns) for row in self.rows):
            raise ValueError("every row needs one cell per column")
        return self


class SeriesPoint(_Shape):
    at: Text
    value: Number


class SeriesResult(_ResultBase):
    show: Literal["series"]
    points: list[SeriesPoint] = Field(max_length=60)
    unit: Text = ""


class ProgressResult(_ResultBase):
    show: Literal["progress"]
    done: Number
    total: Number
    unit: Text = ""


class AbsentResult(_ResultBase):
    """Nothing to show, and why: "not measured" is never a zero."""

    show: Literal["absent"]
    reason: Annotated[Text, AfterValidator(_not_blank)]


Result = NumberResult | ListResult | TableResult | SeriesResult | ProgressResult | AbsentResult
_RESULTS: dict[str, type[Result]] = {
    "number": NumberResult,
    "list": ListResult,
    "table": TableResult,
    "series": SeriesResult,
    "progress": ProgressResult,
    "absent": AbsentResult,
}


def parse_result(raw: str) -> Result:
    """One JSON object as a script printed it, or `ValueError`."""

    def refuse(name: str) -> None:
        raise ValueError(f"{name} is not a number")

    try:
        data = json.loads(raw, parse_constant=refuse)
    except json.JSONDecodeError as exc:
        raise ValueError(explain(exc)) from None
    except RecursionError:
        raise ValueError("output is nested too deep") from None
    show = data.get("show") if isinstance(data, dict) else None
    model = _RESULTS.get(show) if isinstance(show, str) else None
    if model is None:
        raise ValueError(f"expected an object whose 'show' is one of: {', '.join(_RESULTS)}")
    return validated(model, data)


def parse_json_result(data: dict[str, Any]) -> Result:
    """A result already read from JSON, as the cache keeps it."""
    return parse_result(json.dumps(data))


def result_numeric(result: Result) -> float | None:
    """The one number worth keeping as history."""
    if isinstance(result, NumberResult):
        return float(result.value)
    if isinstance(result, ProgressResult):
        return float(result.done)
    return None


def is_stale(as_of: str, every_s: int, now: datetime) -> bool:
    return (now - parse_iso(as_of)).total_seconds() > 2 * every_s


def plain_text(text: str) -> str:
    """A script's text on one line, so it cannot forge lines or drive the terminal.

    Controls and direction overrides are not printable and go. The two joiners are not
    either, but emoji, Persian and Indic text need them.
    """
    return "".join(c for c in " ".join(text.split()) if c.isprintable() or c in "\u200c\u200d")


def _with_unit(value: float, unit: str) -> str:
    return f"{value} {plain_text(unit)}".rstrip()


def _tail(note: str, level: Level) -> str:
    return (f" ({plain_text(note)})" if note else "") + _LEVEL_MARKS[level]


def result_text(result: Result) -> str:
    """The result as an agent reads it: one line for a single value, else a line per entry."""
    tail = _tail(result.note, result.level)
    if isinstance(result, NumberResult):
        was = "" if result.was is None else f", was {result.was}"
        return _with_unit(result.value, result.unit) + was + tail
    if isinstance(result, ProgressResult):
        return f"{result.done} of {_with_unit(result.total, result.unit)}{tail}"
    if isinstance(result, AbsentResult):
        return f"not measured: {plain_text(result.reason)}{tail}"
    if isinstance(result, ListResult):
        lines = [f"- {plain_text(it.text)}{_tail(it.note, it.level)}" for it in result.items]
        lines = lines or ["nothing listed"]
    elif isinstance(result, TableResult):
        lines = [" | ".join(map(plain_text, row)) for row in (result.columns, *result.rows)]
    else:
        lines = [f"{plain_text(p.at)}: {_with_unit(p.value, result.unit)}" for p in result.points]
        lines = lines or ["no points"]
    return "\n".join([*lines, tail.lstrip()] if tail else lines)


def value_summary(result: Result) -> str:
    """The result on one line, to say which value a comment was written about."""
    if isinstance(result, NumberResult):
        return result_text(result.model_copy(update={"was": None}))
    if isinstance(result, ProgressResult | AbsentResult):
        return result_text(result)
    if isinstance(result, ListResult):
        said = "; ".join(plain_text(it.text) for it in result.items) or "nothing listed"
    elif isinstance(result, TableResult):
        said = "; ".join(" | ".join(map(plain_text, r)) for r in (result.columns, *result.rows))
    elif result.points:
        said = _with_unit(result.points[-1].value, result.unit)
    else:
        said = "no points"
    return said + _tail(result.note, result.level)

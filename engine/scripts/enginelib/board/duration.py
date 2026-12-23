"""enginelib.board.duration — long-horizon TTL parsing and UTC helpers."""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

_DURATION_RE = re.compile(r"^([1-9][0-9]*)([hdw])$")

_UNIT_HOURS = {
    "h": 1,
    "d": 24,
    "w": 24 * 7,
}


def utc_now() -> datetime:
    """Return timezone-aware UTC now (truncated to seconds for clean ISO output)."""
    return datetime.now(UTC).replace(microsecond=0)


def format_iso(dt: datetime) -> str:
    """Format a datetime as ISO 8601 UTC ending in 'Z'."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str) -> datetime:
    """Parse an ISO 8601 timestamp (accepting trailing 'Z') into aware UTC."""
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_duration(spec: str) -> timedelta:
    """Parse positive integer durations with unit `h`, `d`, or `w`.

    Explicitly rejects `never`, `0h`, negative numbers, and unknown units so
    permanent items always use `--scope permanent` or `promote`.
    """
    raw = spec.strip().lower()
    if raw == "never":
        raise ValueError(
            "duration 'never' is not allowed — use --scope permanent or `engine board promote`"
        )
    match = _DURATION_RE.match(raw)
    if not match:
        raise ValueError(
            f"invalid duration {spec!r} — expected positive integer + unit h|d|w (e.g. 6h, 7d, 4w)"
        )
    amount = int(match.group(1))
    unit = match.group(2)
    return timedelta(hours=amount * _UNIT_HOURS[unit])


def duration_to_hours(spec: str) -> int:
    """Convert a duration string (`h`, `d`, `w`) into integer hours."""
    td = parse_duration(spec)
    return int(td.total_seconds() // 3600)

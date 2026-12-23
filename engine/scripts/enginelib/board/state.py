"""enginelib.board.state — 16 canonical states, burst/hold semantics, session_id fencing."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from enginelib.board.duration import parse_iso
from enginelib.board.models import SessionState

CANONICAL_STATES: tuple[str, ...] = (
    "offline",
    "starting",
    "idle",
    "reading",
    "thinking",
    "sketching",
    "working",
    "waiting",
    "stuck",
    "objecting",
    "handoff",
    "sarcastic",
    "eureka",
    "celebrating",
    "done",
    "error",
)

BURST_STATES: frozenset[str] = frozenset(
    {"thinking", "sketching", "sarcastic", "eureka", "celebrating"}
)
HOLD_STATES: frozenset[str] = frozenset({"waiting", "stuck", "objecting", "handoff"})

DEFAULT_BURST_TTL_SECONDS = 20 * 60
DEFAULT_QUIET_AFTER_SECONDS = 30 * 60
DEFAULT_OFFLINE_AFTER_SECONDS = 4 * 3600
DEFAULT_DONE_GRACE_SECONDS = 5 * 60

STATE_COLORS: dict[str, str] = {
    "starting": "#2f6f80",
    "idle": "#74683f",
    "reading": "#47578c",
    "thinking": "#335869",
    "sketching": "#6b549b",
    "working": "#2b5d4e",
    "waiting": "#b87414",
    "stuck": "#7b5230",
    "objecting": "#862b55",
    "handoff": "#28707a",
    "sarcastic": "#b24131",
    "eureka": "#c97416",
    "celebrating": "#b83a72",
    "done": "#2b5d4e",
    "error": "#a8241c",
    "offline": "#6c655c",
}

_AUTO_PRIORITY = {
    "error": 5,
    "working": 4,
    "starting": 3,
    "done": 2,
    "offline": 1,
}


@dataclass(frozen=True)
class ResolvedState:
    effective_state: str
    auto_state: str
    source: str
    speech: str
    is_active: bool
    is_quiet: bool
    quiet_minutes: int
    active_session_count: int
    last_heartbeat_at: str | None
    state_updated_at: str | None = None
    #: Why nobody is here: the last session was closed, or went silent without closing.
    #: None while a session is live, and when there has never been one.
    ended: Literal["closed", "lost"] | None = None


def _is_expressive_fresh(
    expressive: SessionState,
    active_sessions: list[Any],
    *,
    now: datetime,
    burst_ttl_s: int,
) -> bool:
    if expressive.source != "agent":
        return False
    if expressive.current not in CANONICAL_STATES:
        return False
    if not active_sessions:
        return False

    # Session fencing: when expressive state names a session_id, require that session to be active.
    if expressive.session_id:
        active_ids = {s.session_id for s in active_sessions}
        if expressive.session_id not in active_ids:
            return False

    try:
        updated = parse_iso(expressive.updated_at)
    except ValueError:
        return False

    min_started = min(parse_iso(s.started_at) for s in active_sessions)
    if updated < min_started:
        return False

    if expressive.expires_at:
        try:
            if parse_iso(expressive.expires_at) <= now:
                return False
        except ValueError:
            return False
    elif expressive.current in BURST_STATES:
        if (now - updated) >= timedelta(seconds=burst_ttl_s):
            return False

    # Hold states persist while the owning session remains active.
    return True


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat().replace("+00:00", "Z") if dt else None


def resolve_station_state(
    sessions: list[Any],
    expressive: SessionState | None,
    *,
    hold: SessionState | None = None,
    now: datetime,
    quiet_after_s: int = DEFAULT_QUIET_AFTER_SECONDS,
    offline_after_s: int = DEFAULT_OFFLINE_AFTER_SECONDS,
    done_grace_s: int = DEFAULT_DONE_GRACE_SECONDS,
    burst_ttl_s: int = DEFAULT_BURST_TTL_SECONDS,
) -> ResolvedState:
    """Merge concurrent sessions, the passing mood and the standing question into one state.

    error > mood of a live session > question of a live session > working > starting
    > question of an ended session > done > offline.
    """
    live_active: list[Any] = []
    grace_closed: list[Any] = []
    last_hb: datetime | None = None

    for sess in sessions:
        hb = parse_iso(sess.last_heartbeat_at)
        if last_hb is None or hb > last_hb:
            last_hb = hb
        if sess.status == "active":
            if (now - hb).total_seconds() < offline_after_s:
                live_active.append(sess)
        elif sess.status == "closed" and sess.closed_at:
            if (now - parse_iso(sess.closed_at)).total_seconds() < done_grace_s:
                grace_closed.append(sess)

    best_auto = "offline"
    auto_since: str | None = None
    for sess in live_active + grace_closed:
        cand = sess.auto_state if sess.auto_state in _AUTO_PRIORITY else "working"
        if _AUTO_PRIORITY[cand] > _AUTO_PRIORITY[best_auto]:
            best_auto = cand
            auto_since = sess.closed_at or sess.started_at

    ended: Literal["closed", "lost"] | None = None
    if sessions and not live_active:
        latest = max(sessions, key=lambda s: parse_iso(s.last_heartbeat_at))
        ended = "closed" if latest.status == "closed" else "lost"

    is_quiet = False
    quiet_minutes = 0
    if live_active:
        freshest_hb = max(parse_iso(s.last_heartbeat_at) for s in live_active)
        stale_s = max(0.0, (now - freshest_hb).total_seconds())
        if stale_s >= quiet_after_s:
            is_quiet = True
            quiet_minutes = int(stale_s // 60)

    shown: SessionState | None = None
    if best_auto != "error":
        live_ids = {s.session_id for s in live_active}
        if (
            expressive is not None
            and live_active
            and _is_expressive_fresh(expressive, live_active, now=now, burst_ttl_s=burst_ttl_s)
        ):
            shown = expressive
        elif hold is not None and (
            hold.session_id is None
            or hold.session_id in live_ids
            or best_auto in ("done", "offline")
        ):
            shown = hold

    return ResolvedState(
        effective_state=shown.current if shown else best_auto,
        auto_state=best_auto,
        source="agent" if shown else "engine",
        speech=shown.speech if shown else "",
        is_active=bool(live_active),
        is_quiet=is_quiet,
        quiet_minutes=quiet_minutes,
        active_session_count=len(live_active),
        last_heartbeat_at=_iso(last_hb),
        state_updated_at=shown.updated_at if shown else (auto_since or _iso(last_hb)),
        ended=ended,
    )

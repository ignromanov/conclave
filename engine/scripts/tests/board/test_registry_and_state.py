"""Tests for Task 2: stable project registry and 16-state async aggregator."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from enginelib.board.duration import format_iso
from enginelib.board.models import SessionState
from enginelib.board.registry import RoomRegistry, SessionEntry, ensure_project_meta
from enginelib.board.state import (
    CANONICAL_STATES,
    STATE_COLORS,
    resolve_station_state,
)


def _now() -> datetime:
    return datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)


def _make_conclave(path: Path, name: str = "Demo Team") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "roster.yaml").write_text(f"project:\n  name: {name}\n", encoding="utf-8")
    return path


def test_project_id_persists_across_folder_move_via_relink(tmp_path: Path) -> None:
    home = tmp_path / "room"
    proj_a = _make_conclave(tmp_path / "old-dir" / ".conclave", "Alpha")
    reg = RoomRegistry(home=home)
    entry = reg.register_project(proj_a, now=_now())
    pid = entry.project_id

    moved = tmp_path / "new-dir" / ".conclave"
    proj_a.rename(tmp_path / "new-dir" / ".conclave") if moved.parent.exists() else (
        moved.parent.mkdir(parents=True) or proj_a.rename(moved)
    )
    assert ensure_project_meta(moved).project_id == pid

    relinked = reg.relink_project(pid, moved, now=_now())
    assert relinked.project_id == pid
    assert relinked.data_root == str(moved.resolve())


def test_register_rejects_legacy_non_conclave_directory(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    reg = RoomRegistry(home=tmp_path / "room")
    with pytest.raises(ValueError, match="roster.yaml"):
        reg.register_project(legacy, now=_now())


def test_corrupt_registry_loads_empty_without_crash(tmp_path: Path) -> None:
    home = tmp_path / "room"
    home.mkdir()
    (home / "registry.json").write_text("{not valid json", encoding="utf-8")
    reg = RoomRegistry(home=home)
    assert reg.list_projects() == []


def test_expressive_session_id_fencing_and_concurrent_merge() -> None:
    t0 = _now()
    sess_a = SessionEntry(
        project_id="prj_1",
        advisor="kai-cto",
        session_id="sess_A",
        status="active",
        auto_state="working",
        started_at=format_iso(t0),
        last_heartbeat_at=format_iso(t0 + timedelta(minutes=5)),
    )
    sess_b = SessionEntry(
        project_id="prj_1",
        advisor="kai-cto",
        session_id="sess_B",
        status="closed",
        auto_state="done",
        started_at=format_iso(t0),
        last_heartbeat_at=format_iso(t0 + timedelta(minutes=2)),
        closed_at=format_iso(t0 + timedelta(minutes=2)),
    )
    stale_expr = SessionState(
        current="sarcastic",
        session_id="sess_B",
        source="agent",
        speech="From closed B",
        updated_at=format_iso(t0 + timedelta(minutes=1)),
    )
    resolved = resolve_station_state([sess_a, sess_b], stale_expr, now=t0 + timedelta(minutes=6))
    assert resolved.effective_state == "working"
    assert resolved.active_session_count == 1
    assert resolved.speech == ""


def test_burst_state_expires_while_hold_waiting_persists() -> None:
    t0 = _now()
    sess = SessionEntry(
        project_id="prj_1",
        advisor="lumen-cro",
        session_id="sess_1",
        status="active",
        auto_state="working",
        started_at=format_iso(t0),
        last_heartbeat_at=format_iso(t0 + timedelta(minutes=25)),
    )
    burst = SessionState(
        current="eureka",
        session_id="sess_1",
        source="agent",
        speech="Found it",
        updated_at=format_iso(t0 + timedelta(minutes=1)),
    )
    r_burst = resolve_station_state([sess], burst, now=t0 + timedelta(minutes=26))
    assert r_burst.effective_state == "working"

    hold = SessionState(
        current="waiting",
        session_id="sess_1",
        source="agent",
        speech="Need your call",
        updated_at=format_iso(t0 + timedelta(minutes=1)),
    )
    r_hold = resolve_station_state([sess], hold, now=t0 + timedelta(minutes=26))
    assert r_hold.effective_state == "waiting"
    assert r_hold.speech == "Need your call"


def test_error_always_overrides_expressive_state() -> None:
    t0 = _now()
    sess = SessionEntry(
        project_id="prj_1",
        advisor="velum-cdpo",
        session_id="sess_1",
        status="active",
        auto_state="error",
        started_at=format_iso(t0),
        last_heartbeat_at=format_iso(t0 + timedelta(minutes=1)),
    )
    expr = SessionState(
        current="sarcastic",
        session_id="sess_1",
        source="agent",
        speech="All good",
        updated_at=format_iso(t0 + timedelta(minutes=1)),
    )
    r = resolve_station_state([sess], expr, now=t0 + timedelta(minutes=2))
    assert r.effective_state == "error"


def test_done_grace_and_quiet_to_offline_transitions() -> None:
    t0 = _now()
    closed = SessionEntry(
        project_id="prj_1",
        advisor="kai-cto",
        session_id="sess_1",
        status="closed",
        auto_state="done",
        started_at=format_iso(t0),
        last_heartbeat_at=format_iso(t0),
        closed_at=format_iso(t0),
    )
    assert resolve_station_state([closed], None, now=t0 + timedelta(minutes=2)).effective_state == "done"
    assert resolve_station_state([closed], None, now=t0 + timedelta(minutes=6)).effective_state == "offline"

    stale = SessionEntry(
        project_id="prj_1",
        advisor="kai-cto",
        session_id="sess_2",
        status="active",
        auto_state="working",
        started_at=format_iso(t0),
        last_heartbeat_at=format_iso(t0),
    )
    q = resolve_station_state([stale], None, now=t0 + timedelta(minutes=45))
    assert q.is_quiet is True
    assert q.quiet_minutes == 45
    assert q.is_active is True

    off = resolve_station_state([stale], None, now=t0 + timedelta(hours=5))
    assert off.effective_state == "offline"
    assert off.is_active is False


def test_all_16_states_have_a_color() -> None:
    assert len(CANONICAL_STATES) == 16
    assert set(STATE_COLORS) == set(CANONICAL_STATES)

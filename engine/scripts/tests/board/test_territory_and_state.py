"""Task 9: whose board it is, and a question that outlives its session."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from enginelib.board import BoardItem, BoardStore, TerritoryError, format_iso, utc_now
from enginelib.board.registry import RoomRegistry, SessionEntry, ensure_project_meta
from enginelib.board.state import resolve_station_state
from lifecycle import session_init
from tests.board.test_board_safety import _project
from tests.cmd.helpers import run_engine

T0 = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


@pytest.fixture
def cli(tmp_path: Path):
    root = _project(tmp_path, "kai-cto", "lumen-cro")

    def run(*args: str, me: str = "", sid: str = ""):
        return run_engine("board", *args, env={
            "CONCLAVE_AI_ROOT": str(root), "CONCLAVE_ROOM_HOME": str(tmp_path / "room"),
            "ADVISOR_NAME": me, "CLAUDE_CODE_SESSION_ID": sid,
        })

    run.root = root  # type: ignore[attr-defined]
    run.store = BoardStore(root)  # type: ignore[attr-defined]
    run.registry = RoomRegistry(home=tmp_path / "room")  # type: ignore[attr-defined]
    return run


def _user_note(store: BoardStore, body: str = "Call me") -> BoardItem:
    ts = format_iso(utc_now())
    item = BoardItem(id="", scope="permanent", body=body, created_at=ts, updated_at=ts)
    return store.pin_item("kai-cto", item, actor="user")[0]


def test_peer_cannot_change_a_board_but_owner_can(cli) -> None:
    pinned = cli("pin", "--title", "Mine", me="kai-cto").stdout.strip()
    before = cli.store.load_merged("kai-cto")
    for args in (["pin", "--title", "x"], ["pin", "--replace", pinned], ["edit", pinned, "--title", "x"],
                 ["unpin", pinned], ["promote", pinned], ["place", pinned, "--x", "9"],
                 ["place", "figure", "--x", "9"], ["theme", "--motto", "x"], ["state", "eureka"],
                 ["state", "--clear"], ["init"]):
        r = cli(*args, "--advisor", "kai-cto", me="lumen-cro")
        assert r.returncode == 1 and "lumen-cro" in r.stderr, args
    assert cli.store.load_merged("kai-cto") == before
    assert cli("edit", pinned, "--title", "y", "--advisor", "kai-cto").returncode == 0
    assert cli("unpin", pinned, "--advisor", "kai-cto", "--as", "kai-cto", me="lumen-cro").returncode == 0


def test_agent_cannot_touch_user_note_and_cannot_forge_one(cli) -> None:
    note = _user_note(cli.store)
    for args in (["unpin", note.id], ["edit", note.id, "--title", "x"], ["demote", note.id],
                 ["pin", "--replace", note.id], ["place", note.id, "--x", "700"]):
        r = cli(*args, me="kai-cto")
        assert r.returncode == 1 and "operator" in r.stderr, args
    ts = format_iso(utc_now())
    forged = BoardItem(id="", author="user", by="user", created_at=ts, updated_at=ts)
    stored, _ = cli.store.pin_item("kai-cto", forged)
    assert (stored.author, stored.by) == ("agent", "kai-cto")
    with pytest.raises(TerritoryError):
        cli.store.unpin_item("kai-cto", stored.id, actor="user")


def test_items_and_read_hide_hidden_notes_from_peers(cli) -> None:
    cli("pin", "--title", "HIDDEN", "--hidden-from-peers", me="kai-cto")
    for verb in ("items", "read"):
        assert "HIDDEN" not in cli(verb, "--advisor", "kai-cto", me="lumen-cro").stdout
        assert "HIDDEN" in cli(verb, "--advisor", "kai-cto", me="kai-cto").stdout


def test_read_self_works_with_advisor_flag_and_prints_who_hung_each_item(cli) -> None:
    _user_note(cli.store, body="\n".join(f"line {i}" for i in range(9)))
    cli("pin", "--title", "Mine", me="kai-cto")
    r = cli("read", "--self", "--advisor", "kai-cto")
    assert r.returncode == 0, r.stderr
    assert "by the operator" in r.stdout and "by kai-cto" in r.stdout
    assert "line 8" in r.stdout  # the operator's note is never cut
    assert cli("read", "--self", "--advisor", "kai-cto", me="lumen-cro").returncode == 1
    assert cli("read", "--self").returncode == 1


def _session(sid: str, *, closed: datetime | None = None, beat: datetime = T0) -> SessionEntry:
    return SessionEntry(
        project_id="p", advisor="kai-cto", session_id=sid,
        status="closed" if closed else "active", auto_state="done" if closed else "working",
        started_at=format_iso(T0), last_heartbeat_at=format_iso(beat),
        closed_at=format_iso(closed) if closed else None,
    )


def _resolve(store: BoardStore, sessions: list[SessionEntry], now: datetime):
    view = store.load_merged("kai-cto", now=now)
    return resolve_station_state(sessions, view.state, hold=view.hold, now=now)


def test_waiting_and_speech_survive_close_and_stale_cutoff_until_next_start(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    store.set_expressive_state("kai-cto", "waiting", "Which one?", session_id="A", now=T0)
    for sessions, now in (
        ([_session("A", closed=T0)], T0 + timedelta(minutes=1)),
        ([_session("A", closed=T0)], T0 + timedelta(days=2)),
        ([_session("A")], T0 + timedelta(hours=9)),
    ):
        got = _resolve(store, sessions, now)
        assert (got.effective_state, got.speech, got.is_active) == ("waiting", "Which one?", False)
        assert got.state_updated_at == format_iso(T0)

    store.clear_expressive_state("kai-cto", session_id="B", active_sessions=set())
    later = T0 + timedelta(days=2)
    assert _resolve(store, [_session("A", closed=T0)], later).effective_state == "offline"


def test_waiting_returns_after_burst_and_after_second_session(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    both = [_session("A"), _session("B")]
    store.set_expressive_state("kai-cto", "waiting", "Which one?", session_id="A", now=T0)
    # B starts, then jokes. Neither withdraws A's question.
    store.clear_expressive_state("kai-cto", session_id="B", active_sessions={"A"}, now=T0)
    assert _resolve(store, both, T0).speech == "Which one?"
    store.set_expressive_state(
        "kai-cto", "eureka", "Aha", session_id="B", active_sessions={"A"}, now=T0,
        expires_at=format_iso(T0 + timedelta(minutes=20)),
    )
    assert _resolve(store, both, T0 + timedelta(minutes=1)).effective_state == "eureka"
    assert _resolve(store, both, T0 + timedelta(minutes=25)).speech == "Which one?"
    with pytest.raises(TerritoryError, match="waiting"):
        store.set_expressive_state(
            "kai-cto", "stuck", session_id="B", active_sessions={"A"}, now=T0
        )


def test_steady_state_from_the_asking_session_settles_the_question(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    store.set_expressive_state("kai-cto", "waiting", "Which one?", session_id="A", now=T0)
    store.set_expressive_state("kai-cto", "working", session_id="A", now=T0)
    assert store.load_merged("kai-cto").hold is None


def test_working_still_settles_to_offline_after_close(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    store.set_expressive_state("kai-cto", "sarcastic", "ha", session_id="A", now=T0)
    done = _resolve(store, [_session("A", closed=T0)], T0 + timedelta(minutes=1))
    off = _resolve(store, [_session("A", closed=T0)], T0 + timedelta(hours=1))
    assert (done.effective_state, off.effective_state, off.speech) == ("done", "offline", "")


def test_checkpoint_keeps_the_question(cli) -> None:
    meta = ensure_project_meta(cli.root)
    cli.registry.record_session(meta.project_id, "kai-cto", "A")
    cli("state", "waiting", "--speech", "Which one?", me="kai-cto", sid="A")
    cli("state", "eureka", me="kai-cto", sid="A")
    r = run_engine("session", "checkpoint", "--advisor", "kai-cto", "--intent", "x", env={
        "CONCLAVE_AI_ROOT": str(cli.root), "CONCLAVE_ROOM_HOME": str(cli.registry.home),
        "CLAUDE_CODE_SESSION_ID": "A",
    })
    assert r.returncode == 0, r.stderr
    view = cli.store.load_merged("kai-cto")
    assert view.state.current == "working"
    assert view.hold and view.hold.speech == "Which one?"


def test_session_init_on_damaged_board_registers_session_and_keeps_bytes(
    cli, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(cli.registry.home))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "A")
    path = cli.store.durable_path("kai-cto")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("<<<<<<< HEAD", encoding="utf-8")
    avatar = cli.root / ".claude/skills/conclave-kai-cto/memory/avatar.yaml"
    avatar.write_text("recipe: {hair: [", encoding="utf-8")

    line = session_init._sync_board_on_start("kai-cto", cli.root, 0)
    assert line is not None and "board: DAMAGED" in line and "kai-cto.json" in line
    assert "avatar.yaml" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == "<<<<<<< HEAD"
    assert avatar.read_text(encoding="utf-8") == "recipe: {hair: ["
    assert [s.session_id for s in cli.registry.load().sessions] == ["A"]


def test_session_init_keeps_question_of_a_live_session_and_drops_an_ended_one(
    cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(cli.registry.home))
    pid = ensure_project_meta(cli.root).project_id
    cli.registry.record_session(pid, "kai-cto", "A")
    cli("state", "waiting", "--speech", "Which one?", me="kai-cto", sid="A")

    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "B")
    session_init._sync_board_on_start("kai-cto", cli.root, 0)
    assert cli.store.load_merged("kai-cto").hold is not None

    cli.registry.close_session(pid, "kai-cto", "A")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "C")
    session_init._sync_board_on_start("kai-cto", cli.root, 0)
    assert cli.store.load_merged("kai-cto").hold is None


def test_json_read_carries_hold_and_authors(cli) -> None:
    _user_note(cli.store)
    cli("state", "stuck", "--speech", "No key", me="kai-cto")
    payload = json.loads(cli("read", "--self", "--json", me="kai-cto").stdout)
    assert payload["hold"]["speech"] == "No key"
    assert payload["items"][0]["by"] == "user"

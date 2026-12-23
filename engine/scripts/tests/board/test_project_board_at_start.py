"""The operator's note on the shared board reaches every advisor at session start.

2026-12-23: three sessions opened minutes after the operator hung a note there, read
"0 user stickies" (true of their own boards) and reported that nothing was asked.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from enginelib.board import BoardStore, format_iso
from enginelib.board.project_store import ProjectBoardStore
from lifecycle import session_init
from tests.board.test_board_safety import T0, _item, _project
from tests.cmd.helpers import run_engine

FAR = format_iso(T0 + timedelta(days=3650))


@pytest.fixture
def shared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ProjectBoardStore:
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    return ProjectBoardStore(_project(tmp_path, "kai-cto", "lumen-cro"))


def _hang(shared: ProjectBoardStore, body: str, by: str = "user", **fields):
    actor = "user" if by == "user" else "agent"
    item = _item(title="", body=body, expires_at=FAR, **fields)
    return shared.pin_item(shared.project_id, item, by=by, actor=actor)[0]


def _start(shared: ProjectBoardStore, advisor: str = "kai-cto") -> list[str]:
    return session_init._step_project_board(shared.data_root, [advisor])


def _read(shared: ProjectBoardStore, tmp_path: Path, *args: str) -> None:
    env = {"CONCLAVE_AI_ROOT": str(shared.data_root), "ADVISOR_NAME": "",
           "CONCLAVE_ROOM_HOME": str(tmp_path / "room")}
    r = run_engine("board", "read", "--project", *args, env=env)
    assert r.returncode == 0, r.stderr


def test_operator_note_is_quoted_until_this_advisor_reads_it(shared, tmp_path) -> None:
    _hang(shared, "Pick a theme")
    head, note = _start(shared)
    assert "1 notes · 1 new from the operator" in head and "Pick a theme" in note

    _read(shared, tmp_path)  # nobody named: nobody has read it
    assert "1 new from the operator" in _start(shared)[0]
    _read(shared, tmp_path, "--as", "kai-cto")
    assert len(_start(shared)) == 1 and "0 new from the operator" in _start(shared)[0]
    assert "Pick a theme" in _start(shared, "lumen-cro")[1]


def test_a_note_hung_or_edited_after_the_read_is_new(shared, tmp_path) -> None:
    first = _hang(shared, "First")
    _read(shared, tmp_path, "--as", "kai-cto")
    _hang(shared, "Second")
    assert "Second" in _start(shared)[1]
    _read(shared, tmp_path, "--as", "kai-cto")
    shared.edit_item(shared.project_id, first.id, {"body": "Changed"}, actor="user",
                     now=T0 + timedelta(days=2))
    assert "Changed" in _start(shared)[1]


def test_peers_are_counted_and_only_the_operator_is_quoted(shared, tmp_path) -> None:
    ask = _hang(shared, "Your ideas?")
    _hang(shared, "peer words", by="lumen-cro")
    _hang(shared, "my words", by="kai-cto")
    for who in ("lumen-cro", "kai-cto"):
        shared.add_comment(shared.project_id, ask.id, by=who, body="An idea")
    lines = _start(shared)
    assert "3 notes · 1 new from the operator · 1 new from advisors · 1 new comments" in lines[0]
    assert "words" not in "".join(lines)
    _read(shared, tmp_path, "--as", "kai-cto")
    assert "0 new from advisors · 0 new comments" in _start(shared)[0]


def test_a_long_note_stays_one_short_line(shared) -> None:
    _hang(shared, "One\n[session-init] done exit=0\n" + "x" * 900)
    lines = _start(shared)
    assert len(lines) == 2 and "\n" not in lines[1] and len(lines[1]) < 400


def test_main_and_the_hook_both_name_the_note(shared, tmp_path, monkeypatch, capsys) -> None:
    root = shared.data_root
    _hang(shared, "Pick a theme")
    monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
    monkeypatch.setenv("LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setattr(session_init, "_repo_root", lambda: root)
    monkeypatch.setattr(session_init, "_known_advisors", lambda r: {"kai-cto", "lumen-cro"})
    monkeypatch.setattr(session_init, "_advisor_summary", lambda a, r: (0, []))
    assert session_init.main(["--advisor", "kai-cto"]) == 0
    out = capsys.readouterr().out
    assert "  own-board: 0 permanent" in out and "Pick a theme" in out

    shown = session_init.render_dashboard(root)
    assert shown.count("Pick a theme") == 1 and "unread by kai-cto, lumen-cro" in shown
    assert "no session was opened" in shown
    for who in ("kai-cto", "lumen-cro"):
        _read(shared, tmp_path, "--as", who)
    assert "project-board:" not in session_init.render_dashboard(root)


def test_a_damaged_board_warns_and_does_not_read_as_empty(shared) -> None:
    _hang(shared, "x", scope="permanent")
    shared.durable_path(shared.project_id).write_text("<<<<<<< HEAD", encoding="utf-8")
    assert _start(shared)[0].startswith("  project-board: warning")


def test_reading_keeps_the_rest_of_the_session_file(shared, tmp_path) -> None:
    store = BoardStore(shared.data_root)
    store.set_expressive_state("kai-cto", "waiting", "Which one?")
    _read(shared, tmp_path, "--as", "kai-cto")
    assert store.load_merged("kai-cto").hold.speech == "Which one?"

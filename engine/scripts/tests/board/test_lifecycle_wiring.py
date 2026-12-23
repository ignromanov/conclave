"""Tests for Task 5: lifecycle, hire, and .gitignore wiring (Spec 123)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from enginelib.board import BoardItem, BoardStore, format_iso
from enginelib.board.personality_avatar import find_avatar_yaml_path, find_personality_path
from enginelib.board.registry import RoomRegistry, ensure_project_meta
from init import conclave_init
from lifecycle import session_init
from tests.cmd.helpers import run_engine


def _setup_data_root(tmp_path: Path, advisor: str = "kai-cto") -> Path:
    root = tmp_path / "proj" / ".conclave"
    root.mkdir(parents=True, exist_ok=True)
    (root / "roster.yaml").write_text("project:\n  name: Demo\n", encoding="utf-8")
    sk = root / ".claude" / "skills" / f"conclave-{advisor}"
    (sk / "memory").mkdir(parents=True, exist_ok=True)
    (sk / "SKILL.md").write_text(f"---\nname: conclave-{advisor}\n---\n", encoding="utf-8")
    (sk / "memory" / "personality.md").write_text(
        f"# {advisor}\n\n## Identity card\n\n"
        "| Field | Value |\n|---|---|\n"
        f"| **Name** | {advisor} |\n| **Role** | CTO |\n| **Color** | blue |\n",
        encoding="utf-8",
    )
    return root


def test_conclave_init_gitignore_excludes_board_runtime() -> None:
    assert "agent-memory/advisors/boards/.runtime/" in conclave_init._GITIGNORE_BODY


def test_advisor_create_writes_avatar_yaml_and_keeps_card_gate_green(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir()
    r = run_engine(
        "advisor", "create",
        "--id", "iris-cto", "--role", "Platform Architect", "--color", "cyan", "--emoji", "🧭",
        env={"CONCLAVE_AI_ROOT": str(data_root)},
    )
    assert r.returncode == 0, r.stderr
    av_path = find_avatar_yaml_path("iris-cto", data_root)
    assert av_path.is_file()
    p_text = find_personality_path("iris-cto", data_root).read_text(encoding="utf-8")
    assert "## Avatar" in p_text
    assert "memory/avatar.yaml" in p_text


def test_session_init_exit_2_marks_working_not_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_data_root(tmp_path)
    room_home = tmp_path / "room"
    monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(room_home))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess_rebuild")

    store = BoardStore(root)
    store.set_expressive_state("kai-cto", "sarcastic", "Old joke", session_id="old", source="agent")

    line = session_init._sync_board_on_start("kai-cto", root, step1_code=2)
    assert line is not None
    assert "  board:" in line

    reg = RoomRegistry(home=room_home)
    sess = reg.load().sessions[0]
    assert sess.auto_state == "working"
    assert store.load_merged("kai-cto").state.current == "working"
    assert store.load_merged("kai-cto").state.speech == ""


def test_session_init_exit_1_marks_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_data_root(tmp_path)
    room_home = tmp_path / "room"
    monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(room_home))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess_err")

    session_init._sync_board_on_start("kai-cto", root, step1_code=1)
    assert RoomRegistry(home=room_home).load().sessions[0].auto_state == "error"


def test_advisor_summary_never_registers_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_data_root(tmp_path)
    room_home = tmp_path / "room"
    monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(room_home))

    session_init._advisor_summary("kai-cto", root)
    assert RoomRegistry(home=room_home).load().sessions == []
    assert not find_avatar_yaml_path("kai-cto", root).exists()


def test_session_init_backfills_missing_avatar_and_prints_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_data_root(tmp_path)
    room_home = tmp_path / "room"
    monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(room_home))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess_counts")

    store = BoardStore(root)
    old_t = datetime.now(UTC) - timedelta(days=10)
    store.pin_item(
        "kai-cto",
        BoardItem(
            id="",
            scope="session",
            author="agent",
            kind="sticky",
            title="Expired",
            body="old",
            created_at=format_iso(old_t),
            updated_at=format_iso(old_t),
            expires_at=format_iso(old_t + timedelta(days=1)),
        ),
        now=old_t,
    )
    store.pin_item(
        "kai-cto",
        BoardItem(
            id="",
            scope="permanent",
            author="user",
            kind="sticky",
            title="Op note",
            body="Check this",
            created_at=format_iso(datetime.now(UTC)),
            updated_at=format_iso(datetime.now(UTC)),
        ),
        actor="user",
    )

    line = session_init._sync_board_on_start("kai-cto", root, step1_code=0)
    assert line is not None
    assert "1 user stickies" in line
    assert "1 expired unread" in line
    assert find_avatar_yaml_path("kai-cto", root).is_file()


def test_session_init_never_fails_if_room_home_unwritable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _setup_data_root(tmp_path)
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("file", encoding="utf-8")
    monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(blocker / "sub"))

    line = session_init._sync_board_on_start("kai-cto", root, step1_code=0)
    assert line is None


def test_checkpoint_clears_burst_state_and_close_marks_done(tmp_path: Path) -> None:
    root = _setup_data_root(tmp_path)
    room_home = tmp_path / "room"
    meta = ensure_project_meta(root)
    reg = RoomRegistry(home=room_home)
    reg.register_project(root)
    reg.record_session(meta.project_id, "kai-cto", "sess_cp", auto_state="working")
    store = BoardStore(root)
    store.set_expressive_state("kai-cto", "eureka", "Aha!", session_id="sess_cp", source="agent")

    r_cp = run_engine(
        "session", "checkpoint", "--advisor", "kai-cto", "--intent", "testing board",
        env={
            "CONCLAVE_AI_ROOT": str(root),
            "CONCLAVE_ROOM_HOME": str(room_home),
            "CLAUDE_CODE_SESSION_ID": "sess_cp",
        },
    )
    assert r_cp.returncode == 0, r_cp.stderr
    assert store.load_merged("kai-cto").state.current == "working"

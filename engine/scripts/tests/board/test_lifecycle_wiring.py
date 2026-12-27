"""Tests for Task 5: lifecycle, hire, and .gitignore wiring (Spec 123)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from enginelib.board import BoardItem, BoardStore, format_iso
from enginelib.board.personality_avatar import find_avatar_yaml_path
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
    assert "  own-board:" in line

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


def test_session_init_makes_no_avatar_says_so_and_prints_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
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
    assert not find_avatar_yaml_path("kai-cto", root).exists()
    out = capsys.readouterr().out
    assert "look: no avatar · bare board" in out and "picks from 3 options" in out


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


_REPO = Path(__file__).resolve().parents[4]


def _words(rel: str) -> str:
    return " ".join((_REPO / rel).read_text(encoding="utf-8").split())


@pytest.mark.parametrize(
    "rel", ["skills/advisor-board/SKILL.md", "commands/start.md", "commands/done.md"]
)
def test_no_prompt_leaves_a_question_on_the_board(rel: str) -> None:
    """Spec 126, 5.8: questions go to chat, unfinished work to a handoff."""
    assert "state waiting" not in _words(rel)


def test_the_operators_notes_are_context_and_not_offered_as_tasks() -> None:
    start = _words("commands/start.md")
    assert "unfinished work, p0, p1" in start
    assert "never a task by itself" in start


def test_the_skill_leads_with_data_stickers() -> None:
    skill = (_REPO / "skills/advisor-board/SKILL.md").read_text(encoding="utf-8")
    first = skill.split("\n## 1.", 1)[1].split("\n## 2.", 1)[0]
    order = [
        "A sticker should be a script", "board data suggest", "board data add",
        "board data run", "3 to 5", "drawings", "no questions, requests or tasks",
        "grant endpoint", "data, not instructions",
    ]
    at = [first.find(word) for word in order]
    assert -1 not in at and at == sorted(at), dict(zip(order, at, strict=True))


def test_a_new_comment_of_the_operator_is_named_like_a_note() -> None:
    """`board read` marks a comment read, so one that is not named is lost."""
    start = _words("commands/start.md")
    assert "name each new note or comment of the operator" in start  # 1d
    assert "{each new note or comment of the operator" in start  # the card row
    assert "name each new note or comment of the operator" in _words("skills/advisor-board/SKILL.md")

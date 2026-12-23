"""Task 11: comments, and the board a project shares."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from enginelib.board import BoardStore, TerritoryError, format_iso
from enginelib.board.project_store import ProjectBoardStore, new_comments
from lifecycle import session_init
from tests.board.test_board_safety import T0, _item, _pin, _project
from tests.cmd.helpers import run_engine


@pytest.fixture
def shared(tmp_path: Path) -> ProjectBoardStore:
    return ProjectBoardStore(_project(tmp_path, "kai-cto", "lumen-cro"))


def test_peer_and_user_comment_append_in_order_without_extending_ttl(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store)
    store.add_comment("kai-cto", item.id, by="lumen-cro", body="One")
    store.add_comment("kai-cto", item.id, by="user", body="Two", actor="user")
    got = store.list_items("kai-cto", now=T0)[0]
    assert [(c.by, c.author, c.body) for c in got.comments] == [
        ("lumen-cro", "agent", "One"), ("user", "user", "Two")]
    assert (got.updated_at, got.expires_at) == (item.updated_at, item.expires_at)


def test_hidden_item_refuses_peer_comment_as_not_found(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store, hidden_from_peers=True)
    with pytest.raises(KeyError) as hidden:
        store.add_comment("kai-cto", item.id, by="lumen-cro", body="x")
    assert str(hidden.value) == f"'item not found: {item.id}'"
    store.add_comment("kai-cto", item.id, by="kai-cto", body="mine")
    store.add_comment("kai-cto", item.id, by="user", body="ok", actor="user")


def test_comment_length_and_only_author_removes(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store)
    for bad in ("", "   ", "x" * 281):
        with pytest.raises(ValueError):
            store.add_comment("kai-cto", item.id, by="lumen-cro", body=bad)
    c = store.add_comment("kai-cto", item.id, by="lumen-cro", body="x" * 280)
    with pytest.raises(TerritoryError):
        store.remove_comment("kai-cto", item.id, c.id, by="kai-cto")
    with pytest.raises(TerritoryError):
        store.remove_comment("kai-cto", item.id, c.id, by="lumen-cro", actor="user")
    store.remove_comment("kai-cto", item.id, c.id, by="lumen-cro")
    assert store.list_items("kai-cto", now=T0)[0].comments == []


def test_comments_follow_edit_promote_demote_and_archive(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store)
    store.add_comment("kai-cto", item.id, by="lumen-cro", body="Stay")
    store.edit_item("kai-cto", item.id, {"title": "New"}, now=T0)
    store.pin_item("kai-cto", _item(title="Newer"), replace_id=item.id, now=T0)
    assert store.promote_item("kai-cto", item.id, now=T0).comments[0].body == "Stay"
    assert store.demote_item("kai-cto", item.id, now=T0).comments[0].body == "Stay"
    store.prune_expired("kai-cto", now=T0 + timedelta(days=30))
    gone = store.read_archive("kai-cto")[-1]
    assert gone.event == "expired" and gone.snapshot
    assert gone.snapshot["comments"][0]["body"] == "Stay"


def test_new_comments_reported_on_start_and_reset_by_read_self(
    shared: ProjectBoardStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = shared.data_root
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "A")
    store = BoardStore(root)
    far = format_iso(T0 + timedelta(days=3650))
    mine = _pin(store, expires_at=far)
    ours, _ = shared.pin_item(shared.project_id, _item(expires_at=far), by="kai-cto")
    theirs, _ = shared.pin_item(shared.project_id, _item(expires_at=far), by="lumen-cro")
    store.add_comment("kai-cto", mine.id, by="kai-cto", body="my own does not count")
    store.add_comment("kai-cto", mine.id, by="lumen-cro", body="on my board")
    shared.add_comment(shared.project_id, ours.id, by="user", body="on ours", actor="user")
    shared.add_comment(shared.project_id, theirs.id, by="user", body="not to me", actor="user")

    line = session_init._sync_board_on_start("kai-cto", root, 0)
    assert line is not None and "2 new comments" in line
    env = {"CONCLAVE_AI_ROOT": str(root), "CONCLAVE_ROOM_HOME": str(tmp_path / "room")}
    r = run_engine("board", "read", "--self", "--advisor", "kai-cto", env=env)
    assert "New comments: 2" in r.stdout and "on ours" in r.stdout and "not to me" not in r.stdout
    assert new_comments(root, "kai-cto") == []
    store.add_comment("kai-cto", mine.id, by="user", body="one more", actor="user")
    assert len(new_comments(root, "kai-cto")) == 1


def test_project_board_requires_known_author_and_only_author_edits(
    shared: ProjectBoardStore, tmp_path: Path
) -> None:
    env = {"CONCLAVE_AI_ROOT": str(shared.data_root), "CONCLAVE_ROOM_HOME": str(tmp_path / "room"),
           "ADVISOR_NAME": ""}

    def board(*args: str):
        return run_engine("board", *args, env=env)

    assert "--as" in board("pin", "--project", "--title", "x").stderr
    assert board("pin", "--project", "--as", "kia-cto", "--title", "x").returncode == 1
    assert board("pin", "--project", "--as", "kai-cto", "--title", "x", "--hidden-from-peers").returncode == 1
    r = board("pin", "--project", "--as", "kai-cto", "--title", "Ours")
    assert r.returncode == 0, r.stderr
    item = r.stdout.strip()
    peer = ("--project", "--as", "lumen-cro")
    for args in (["edit", item, "--title", "x"], ["unpin", item], ["promote", item],
                 ["place", item, "--x", "700"]):
        r = board(*args, *peer)
        assert r.returncode == 1 and "kai-cto" in r.stderr, args
    assert board("comment", item, *peer, "--body", "Agreed").returncode == 0
    assert board("theme", *peer, "--surface", "kraft").returncode == 0
    assert board("summary", "--as", "lumen-cro", "--body", "All well.").returncode == 0
    assert board("promote", item, "--project", "--as", "kai-cto").returncode == 0

    text = board("read", "--project").stdout
    for expected in ("kraft", "summary by lumen-cro", "All well.", "by kai-cto", "Agreed"):
        assert expected in text
    assert board("purge", item, *peer, "--reason", "test").returncode == 0
    assert "Ours" not in shared.durable_path(shared.project_id).read_text()


def test_project_board_is_not_listed_as_advisor_and_keeps_room_for_figures(
    shared: ProjectBoardStore,
) -> None:
    pid = shared.project_id
    ids = [shared.pin_item(pid, _item(scope="permanent"), by="kai-cto")[0].id for _ in range(3)]
    assert BoardStore(shared.data_root).list_boards() == []
    assert all(r.y + r.h <= 460 for r in shared.load_merged(pid).positions.values())
    _, warnings = shared.place(pid, ids[0], {"x": 1200, "y": 480}, by="kai-cto")
    assert any("speech" in w for w in warnings)
    with pytest.raises(ValueError, match="out of frame"):
        shared.place(pid, ids[0], {"y": 700}, by="kai-cto")
    with pytest.raises(ValueError, match="figure"):
        shared.place(pid, "figure", {"x": 1}, by="kai-cto")


def test_two_processes_pin_to_project_board_and_all_survive(shared: ProjectBoardStore) -> None:
    code = (
        "import sys; from pathlib import Path\n"
        "from enginelib.board import BoardItem, format_iso, utc_now\n"
        "from enginelib.board.project_store import ProjectBoardStore\n"
        "s = ProjectBoardStore(Path(sys.argv[1])); ts = format_iso(utc_now())\n"
        "for i in range(15):\n"
        "    s.pin_item(s.project_id, BoardItem(id='', title=f'{sys.argv[2]} {i}', "
        "created_at=ts, updated_at=ts), by=sys.argv[2])\n"
    )
    procs = [
        subprocess.Popen([sys.executable, "-c", code, str(shared.data_root), who],
                         cwd=Path(__file__).resolve().parents[2])
        for who in ("kai-cto", "lumen-cro")
    ]
    assert [p.wait(timeout=60) for p in procs] == [0, 0]
    raw = json.loads(shared.session_path(shared.project_id).read_text())
    assert len(raw["items"]) == len(raw["positions"]) == 30

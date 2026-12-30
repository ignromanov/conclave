"""Task 11: comments, and the board a project shares."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from enginelib.board import BoardItem, BoardStore, TerritoryError, format_iso
from enginelib.board.live import parse_result, read_source
from enginelib.board.live_cache import LiveCache, about_value
from enginelib.board.models import BoardComment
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


def _sticker(store: BoardStore, key: str = "kai-cto", **pin) -> str:
    item = BoardItem(
        id="", scope="permanent", kind="card", title="Queue",
        source={"type": "builtin", "name": "queue"},
        created_at=format_iso(T0), updated_at=format_iso(T0),
    )
    return store.pin_item(key, item, **pin)[0].id


def _cache(store: BoardStore, item_id: str, raw: str, key: str = "kai-cto") -> None:
    item = next(it for it in store.list_items(key) if it.id == item_id)
    LiveCache(store, key).good(item_id, read_source(item), parse_result(raw), T0)


@pytest.mark.parametrize(("raw", "about"), [
    ('{"show": "number", "value": 3, "level": "bad"}', "3 ✗ bad"),
    ('{"show": "progress", "done": 3, "total": 8, "unit": "resolved"}', "3 of 8 resolved"),
    ('{"show": "list", "items": [{"text": "one"}, {"text": "two"}]}', "one; two"),
    ('{"show": "list", "items": []}', "nothing listed"),
    ('{"show": "table", "columns": ["a", "b"], "rows": [["1", "2"]]}', "a | b; 1 | 2"),
    ('{"show": "series", "points": [{"at": "x", "value": 2}, {"at": "y", "value": 5}], '
     '"unit": "runs"}', "5 runs"),
    ('{"show": "absent", "reason": "no log"}', "not measured: no log"),
])
def test_what_a_value_is_called_in_a_comment(tmp_path: Path, raw: str, about: str) -> None:
    store = BoardStore(tmp_path)
    item_id = _sticker(store)
    _cache(store, item_id, raw)

    assert about_value(store, "kai-cto", item_id) == f"{about}, 2026-12-22T12:00Z"


def test_a_long_or_multiline_value_is_cut_to_one_plain_line(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item_id = _sticker(store)
    rows = [{"text": "a\nb\u202e " + "x" * 190} for _ in range(5)]
    _cache(store, item_id, json.dumps({"show": "list", "items": rows}))

    about = about_value(store, "kai-cto", item_id)

    assert len(about) <= 200 and about.endswith("…, 2026-12-22T12:00Z")
    assert about.startswith("a b xx")


def test_no_value_for_another_source_a_plain_note_or_nothing_run(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item_id, note = _sticker(store), _pin(store).id
    assert about_value(store, "kai-cto", item_id) == ""
    _cache(store, item_id, '{"show": "number", "value": 1}')
    assert about_value(store, "kai-cto", note) == about_value(store, "kai-cto", "itm_no") == ""
    path = store.durable_path("kai-cto")
    path.write_text(path.read_text(encoding="utf-8").replace('"queue"', '"ci"'), encoding="utf-8")

    assert about_value(store, "kai-cto", item_id) == ""


def test_a_stored_about_is_plain_short_and_holds_no_secret(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item_id = _pin(store).id
    long = store.add_comment(
        "kai-cto", item_id, by="user", actor="user", body="x", about="a\n\x1bb " + "y" * 300
    )
    secret = store.add_comment(
        "kai-cto", item_id, by="user", actor="user", body="x", about="ghp_" + "a1" * 18
    )

    assert long.about.startswith("a b yyy") and len(long.about) == 200
    assert secret.about == ""
    changed = store.edit_comment("kai-cto", item_id, long.id, by="user", actor="user", body="z")
    assert changed.about == long.about


def test_a_board_written_without_about_loads_and_an_unknown_field_stays() -> None:
    old = {"id": "c", "author": "user", "by": "user", "body": "b", "created_at": "t"}
    assert BoardComment.model_validate(old).about == ""
    newer = BoardComment.model_validate({**old, "about": "74", "later": 1}).model_dump()
    assert (newer["about"], newer["later"]) == ("74", 1)


def test_board_read_prints_about_before_the_comment_and_the_cli_sets_it(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path, "kai-cto", "lumen-cro")
    store = BoardStore(root)
    item_id = _sticker(store)
    _cache(store, item_id, '{"show": "number", "value": 74, "unit": "tasks"}')
    env = {"CONCLAVE_AI_ROOT": str(root), "CONCLAVE_ROOM_HOME": str(tmp_path / "room")}

    made = run_engine(
        "board", "comment", item_id, "--advisor", "kai-cto", "--as", "lumen-cro", "--body", "so many",
        env=env,
    )
    assert made.returncode == 0, made.stderr
    read = run_engine("board", "read", "--advisor", "kai-cto", env=env)

    assert "about 74 tasks, 2026-12-22T12:00Z: so many" in read.stdout

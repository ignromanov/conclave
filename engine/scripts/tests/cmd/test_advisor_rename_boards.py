"""`engine advisor rename` takes the advisor's board along (Spec 123, Spec 126).

A rename that left `boards/<old>.json` behind lost the advisor its stickers and comments, and its
scripts stayed where no sticker of the new id may run them.
"""
from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from engine.cmd.board_data import subject_for
from engine.live.runner import read_script
from enginelib import rename
from enginelib.board import BoardItem, BoardStore, format_iso
from enginelib.board.live import ListResult, NumberResult, read_source
from enginelib.board.live_cache import LiveCache, current_entry
from enginelib.board.project_store import ProjectBoardStore
from enginelib.lock import LockTimeout, lock_path_for, with_lock
from tests.cmd.helpers import run_engine

OLD, NEW, PEER = "kai-cto", "vera-cto", "lumen-cro"
SCRIPT = 'print(\'{"show": "number", "value": 7, "note": "kai-cto wrote this"}\')\n'


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj" / ".conclave"
    root.mkdir(parents=True)
    (root / "roster.yaml").write_text("project:\n  name: Demo\n", encoding="utf-8")
    for advisor in (OLD, PEER):
        skill = root / ".claude" / "skills" / f"conclave-{advisor}"
        (skill / "memory").mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: conclave-{advisor}\n---\n", encoding="utf-8")
    return root


def _env(root: Path) -> dict[str, str]:
    return {
        "CONCLAVE_AI_ROOT": str(root),
        "CONCLAVE_ROOM_HOME": str(root.parents[1] / "room"),
        "CONCLAVE_RUN_LOG_DIR": str(root.parents[1] / "runlog"),
        "CLAUDE_PROJECT_DIR": "",
        "ADVISOR_NAME": "",
    }


@pytest.fixture(autouse=True)
def _hermetic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in _env(tmp_path / "proj" / ".conclave").items():
        monkeypatch.setenv(key, value)


def _item(**fields) -> BoardItem:
    ts = format_iso(datetime.now(UTC))
    return BoardItem(**{"id": "", "created_at": ts, "updated_at": ts, **fields})


def _boards(root: Path, *, needs: dict[str, list[str]] | None = None) -> dict[str, str]:
    """A board with every kind of thing a rename has to carry. Returns the ids."""
    store, shared = BoardStore(root), ProjectBoardStore(root)
    folder = store.boards_dir / "scripts" / OLD
    folder.mkdir(parents=True)
    (folder / "ci.py").write_text(SCRIPT, encoding="utf-8")
    source = {"type": "script", "file": f"{OLD}/ci.py", "needs": needs or {}, "every": "15m"}
    script = store.pin_item(OLD, _item(scope="permanent", kind="card", title="CI", source=source))[0]
    built = store.pin_item(OLD, _item(
        scope="permanent", kind="card", title="Queue",
        source={"type": "builtin", "name": "queue", "args": {}, "every": "15m"},
    ))[0]
    session = store.pin_item(OLD, _item(title="Today", body="kai-cto checks the cache"))[0]
    store.add_comment(OLD, script.id, by="user", body="why 7, kai-cto?", actor="user")
    store.react(OLD, script.id, "👍", by=OLD)
    cache = LiveCache(store, OLD)
    for value in (6, 7):
        cache.good(script.id, read_source(script), NumberResult(show="number", value=value,
                   as_of=f"2026-12-2{value}T10:00:00Z"), datetime.now(UTC))
    cache.good(built.id, read_source(built), ListResult(show="list", items=[]), datetime.now(UTC))

    peer = store.pin_item(PEER, _item(scope="permanent", title="Peer", body="ask kai-cto"))[0]
    store.add_comment(PEER, peer.id, by=OLD, body="kai-cto agrees")
    store.react(PEER, peer.id, "👀", by=OLD)
    note = shared.pin_item(shared.project_id, _item(scope="permanent", title="Release"), by=OLD)[0]
    passing = shared.pin_item(shared.project_id, _item(title="Passing"), by=OLD)[0]
    shared.set_summary(by=OLD, body="kai-cto says: on track")
    return {"script": script.id, "built": built.id, "session": session.id, "peer": peer.id,
            "note": note.id, "passing": passing.id}


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _rename(root: Path, *args: str):
    return run_engine("advisor", "rename", "--from", OLD, "--to", NEW, *args, env=_env(root))


def _apply(root: Path):
    return _rename(root, "--apply", "--confirm")


def _assert_carried(root: Path, ids: dict[str, str]) -> None:
    store, shared = BoardStore(root), ProjectBoardStore(root)
    view = store.load_merged(NEW)
    assert not view.damaged
    items = {it.id: it for it in view.items}
    assert {ids["script"], ids["built"], ids["session"]} <= set(items)
    assert {it.by for it in items.values()} == {NEW}
    script = items[ids["script"]]
    assert script.source["file"] == f"{NEW}/ci.py"
    assert [c.body for c in script.comments] == ["why 7, kai-cto?"]
    assert [r.by for r in script.reactions] == [NEW]
    assert items[ids["session"]].body == "kai-cto checks the cache"
    assert read_script(subject_for(root, NEW), read_source(script)).decode() == SCRIPT

    live = LiveCache(store, NEW).load()
    entry = current_entry(live, script.id, read_source(script))
    assert entry and [value for _, value in entry.points] == [6, 7]
    assert current_entry(live, ids["built"], read_source(items[ids["built"]]))

    peer = store.list_items(PEER)[0]
    assert (peer.by, peer.body) == (PEER, "ask kai-cto")
    assert [(c.by, c.body) for c in peer.comments] == [(NEW, "kai-cto agrees")]
    assert [r.by for r in peer.reactions] == [NEW]
    mine = {it.id: it.by for it in shared.list_items(shared.project_id)}
    assert mine == {ids["note"]: NEW, ids["passing"]: NEW}
    assert (shared.summary().by, shared.summary().body) == (NEW, "kai-cto says: on track")

    assert not [p for p in _tree(store.boards_dir) if OLD in p]
    snapshots = [e.snapshot for e in store._read_events(NEW) if e.snapshot]
    assert snapshots and {s["by"] for s in snapshots} == {NEW}


def test_a_dry_run_lists_the_board_and_writes_nothing(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _boards(root)
    before = _tree(root)
    r = _rename(root)
    assert r.returncode == 0, r.stderr
    for path in (f"boards/{OLD}.json", f"boards/scripts/{OLD}/ci.py",
                 f".runtime/{OLD}.session.json", f".runtime/{OLD}.events.jsonl",
                 f".runtime/live/{OLD}.json", f"boards/{PEER}.json", "boards/project/"):
        assert path in r.stdout, path
    assert "allow" not in r.stdout
    assert _tree(root) == before


def test_the_board_arrives_under_the_new_id(tmp_path: Path) -> None:
    root = _project(tmp_path)
    ids = _boards(root)
    r = _apply(root)
    assert r.returncode == 0, r.stderr + r.stdout
    _assert_carried(root, ids)

    shown = run_engine("board", "read", "--self", "--advisor", NEW, env=_env(root))
    assert shown.returncode == 0, shown.stderr
    for words in ("CI", "why 7, kai-cto?", "Today", "7"):
        assert words in shown.stdout, words


@pytest.mark.skipif(not shutil.which("srt"), reason="srt is not installed")
def test_a_script_without_needs_still_runs(tmp_path: Path) -> None:
    root = _project(tmp_path)
    ids = _boards(root)
    assert _apply(root).returncode == 0
    r = run_engine("board", "data", "run", ids["script"], "--advisor", NEW, env=_env(root))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "7" in r.stdout


def test_a_script_that_asks_for_access_is_named_and_grants_are_left_alone(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _boards(root, needs={"network": ["api.example.com"]})
    grants = tmp_path / "room" / "grants.json"
    grants.parent.mkdir(exist_ok=True)
    grants.write_text('{"grants": []}', encoding="utf-8")
    for r in (_rename(root), _apply(root)):
        assert r.returncode == 0, r.stderr
        assert "allow again" in r.stdout and f"{NEW}/ci.py" in r.stdout
        assert "unless it was already given to the same text under the new name" in r.stdout
    assert grants.read_text(encoding="utf-8") == '{"grants": []}'


def test_a_target_that_has_a_board_is_refused(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _boards(root)
    store = BoardStore(root)
    store.ensure_board(NEW)
    before = _tree(root)
    r = _apply(root)
    assert r.returncode == 2, r.stdout
    assert f"{NEW}.json" in r.stderr
    assert _tree(root) == before


def test_a_target_with_a_board_is_refused_where_only_scripts_would_move(tmp_path: Path) -> None:
    root = _project(tmp_path)
    store = BoardStore(root)
    folder = store.boards_dir / "scripts" / OLD
    folder.mkdir(parents=True)
    (folder / "ci.py").write_text(SCRIPT, encoding="utf-8")
    store.ensure_board(NEW)
    before = _tree(root)
    assert _apply(root).returncode == 2
    assert _tree(root) == before


def test_a_damaged_board_that_names_the_advisor_stops_the_rename(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _boards(root)
    BoardStore(root).durable_path(PEER).write_text(f'<<<<<<< HEAD\n"by": "{OLD}"\n', encoding="utf-8")
    before = _tree(root)
    r = _apply(root)
    assert r.returncode == 1, r.stdout
    assert f"{PEER}.json" in r.stderr
    assert _tree(root) == before


def test_an_interrupted_rename_is_finished_by_running_it_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every write and move of the board is cut off once, each in a project of its own."""
    cut, real_write, real_move = 0, rename.atomic_write_text, Path.rename
    while True:
        cut += 1
        case = tmp_path / str(cut)
        root = _project(case)
        for key, value in _env(root).items():
            monkeypatch.setenv(key, value)
        ids = _boards(root)
        done = [0]

        def step(call, *args, _done=done, _cut=cut):
            _done[0] += 1
            if _done[0] == _cut:
                raise KeyboardInterrupt
            return call(*args)

        plan = rename.plan(OLD, NEW)
        with monkeypatch.context() as patched:
            patched.setattr(rename, "atomic_write_text", lambda *a: step(real_write, *a))
            patched.setattr(Path, "rename", lambda *a: step(real_move, *a))
            try:
                rename.apply(plan)
            except KeyboardInterrupt:
                pass
        if done[0] < cut:
            break
        rename.apply(rename.plan(OLD, NEW))
        _assert_carried(root, ids)
    assert cut > 8, "nothing was cut off"


def test_the_finishing_run_still_names_the_scripts_to_allow_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cut off before each move in turn: the board is rewritten by then, the access still lost."""
    real_move, cut = Path.rename, 0
    while True:
        cut += 1
        root = _project(tmp_path / str(cut))
        for key, value in _env(root).items():
            monkeypatch.setenv(key, value)
        _boards(root, needs={"network": ["api.example.com"]})
        done = [0]

        def move(*args, _done=done, _cut=cut):
            _done[0] += 1
            if _done[0] == _cut:
                raise KeyboardInterrupt
            return real_move(*args)

        with monkeypatch.context() as patched:
            patched.setattr(Path, "rename", move)
            try:
                rename.apply(rename.plan(OLD, NEW))
            except KeyboardInterrupt:
                pass
        if done[0] < cut:
            break
        assert rename.plan(OLD, NEW).access == [f"{NEW}/ci.py"], cut
    assert cut > 4


@pytest.mark.parametrize("link", [
    f"{OLD}.json", f"scripts/{OLD}", f"scripts/{OLD}/ci.py", f"scripts/{NEW}", f"{PEER}.json",
])
def test_a_link_among_the_boards_is_refused(tmp_path: Path, link: str) -> None:
    root = _project(tmp_path)
    _boards(root)
    path = BoardStore(root).boards_dir / link
    outside = tmp_path / "outside" / path.name
    outside.parent.mkdir()
    if path.exists():
        path.rename(outside)
    else:
        outside.mkdir()
    path.symlink_to(outside)
    before, beyond = _tree(root), _tree(outside.parent)
    r = _apply(root)
    assert r.returncode == 1, r.stdout
    assert str(path) in r.stderr
    assert _tree(root) == before and _tree(outside.parent) == beyond
    assert path.is_symlink()


@pytest.mark.parametrize("linked", ["agent-memory", "agent-memory/advisors"])
def test_a_memory_folder_that_leads_out_of_the_data_is_named(tmp_path: Path, linked: str) -> None:
    root = _project(tmp_path)
    _boards(root)
    path = root / linked
    outside = tmp_path / "outside" / path.name
    outside.parent.mkdir()
    path.rename(outside)
    path.symlink_to(outside)
    before = _tree(outside)

    with pytest.raises(ValueError) as said:
        rename.refuse_links(BoardStore(root).boards_dir, root)

    assert f"{path} is a link that leads out of the data folder" in str(said.value)
    r = _apply(root)
    assert r.returncode == 1 and str(path) + " is a link that leads out" in r.stderr, r.stderr
    assert _tree(outside) == before and path.is_symlink()


def test_a_board_that_cannot_be_written_back_stops_the_rename_before_any_write(
    tmp_path: Path,
) -> None:
    root = _project(tmp_path)
    _boards(root)
    board = BoardStore(root).durable_path(PEER)
    board.write_text(
        board.read_text(encoding="utf-8").replace('"Peer"', r'"\ud800"'), encoding="utf-8"
    )
    before = _tree(root)
    r = _apply(root)
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"{PEER}.json" in r.stderr and "Traceback" not in r.stderr
    assert _tree(root) == before


def test_a_comment_written_between_the_plan_and_the_writes_is_kept(tmp_path: Path) -> None:
    root = _project(tmp_path)
    ids = _boards(root)
    plan = rename.plan(OLD, NEW)
    BoardStore(root).add_comment(PEER, ids["peer"], by="user", body="and now?", actor="user")
    rename.apply(plan)
    peer = BoardStore(root).list_items(PEER)[0]
    assert [c.body for c in peer.comments] == ["kai-cto agrees", "and now?"]


def test_the_boards_are_locked_while_they_are_rewritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    _boards(root)
    store, shared = BoardStore(root), ProjectBoardStore(root)
    paths = [store.durable_path(OLD), store.durable_path(NEW), store.durable_path(PEER),
             shared.durable_path(shared.project_id)]
    real_write, seen = rename.atomic_write_text, []

    def write(*args):
        for path in paths:
            with pytest.raises(LockTimeout), with_lock(lock_path_for(path), timeout=0):
                pass
        seen.append(args[0])
        real_write(*args)

    plan = rename.plan(OLD, NEW)
    monkeypatch.setattr(rename, "atomic_write_text", write)
    rename.apply(plan)
    assert seen
    for path in paths:
        with with_lock(lock_path_for(path), timeout=0):
            pass


@pytest.mark.parametrize("has_history", [False, True])
def test_what_an_open_room_writes_back_is_a_leftover_and_not_a_board(
    tmp_path: Path, has_history: bool
) -> None:
    root = _project(tmp_path)
    ids = _boards(root)
    if has_history:
        session = root / "agent-memory" / "advisors" / "sessions" / f"2026-12-20-{OLD}-cache.md"
        session.parent.mkdir(parents=True)
        session.write_text(f"---\nadvisor: {OLD}\n---\n", encoding="utf-8")
    first = _apply(root)
    assert first.returncode == 0, first.stderr
    assert "close the room" in first.stdout

    store = BoardStore(root)
    source = read_source(store.list_items(NEW)[0])
    LiveCache(store, OLD).good(ids["script"], source, NumberResult(show="number", value=1),
                               datetime.now(UTC))
    store.mark_viewed(OLD)
    store.mark_viewed(NEW)
    back = [store.viewer_path(OLD), store.runtime_dir / "live" / f"{OLD}.json"]
    assert all(path.is_file() for path in back)

    again = _apply(root)
    assert again.returncode == 0, again.stderr
    assert not any(path.exists() for path in back)
    _assert_carried(root, ids)


def test_a_board_is_history_to_the_rename(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _boards(root)
    plan = rename.plan(OLD, NEW)
    boards = BoardStore(root).boards_dir
    assert {m.cls for m in plan.moves if m.src.is_relative_to(boards)} == {rename.HISTORY}
    assert not [p for _, p in plan.skipped if p.is_relative_to(boards)]
    assert json.loads(BoardStore(root).durable_path(OLD).read_text())["advisor"] == OLD

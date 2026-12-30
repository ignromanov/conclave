"""Tests for `engine board data`, the runner behind it, and what agents see of a data sticker
(Spec 126, task 4)."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from engine.live import builtins, runner
from engine.live.builtins import Subject
from engine.live.suggest import ROLE_IDEAS, STARTER
from enginelib.board import BoardItem, BoardStore, format_iso
from enginelib.board.live import (
    BuiltinSource,
    ListResult,
    NumberResult,
    SeriesResult,
    TableResult,
    read_source,
)
from enginelib.board.live_cache import LiveCache
from enginelib.board.registry import RoomRegistry
from lifecycle import session_init
from tests.cmd.helpers import run_engine

_SECRET = "ghp_" + "a1B2" * 6
_NINE = tuple(builtins.BUILTINS)


def _project(tmp_path: Path, advisor: str = "kai-cto") -> Path:
    root = tmp_path / "proj" / ".conclave"
    root.mkdir(parents=True, exist_ok=True)
    (root / "roster.yaml").write_text("project:\n  name: Demo\n", encoding="utf-8")
    skill = root / ".claude" / "skills" / f"conclave-{advisor}"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(f"---\nname: conclave-{advisor}\n---\n", encoding="utf-8")
    return root


def _env(root: Path) -> dict[str, str]:
    return {
        "CONCLAVE_AI_ROOT": str(root),
        "CONCLAVE_ROOM_HOME": str(root.parents[1] / "room"),
        "ADVISOR_NAME": "",
    }


def _engine(root: Path, *args: str):
    return run_engine("board", *args, env=_env(root))


def _add(root: Path, name: str = "queue", *extra: str, advisor: str = "kai-cto"):
    return _engine(root, "data", "add", "--advisor", advisor, "--builtin", name, *extra)


def _subject(root: Path) -> Subject:
    return Subject(project_id="p", data_root=root, code_root=root.parent, advisor="kai-cto")


def _item(store: BoardStore, item_id: str) -> BoardItem:
    return next(it for it in store.list_items("kai-cto") if it.id == item_id)


def _sticker(store: BoardStore, name: str = "queue", title: str = "Queue") -> BoardItem:
    now = format_iso(datetime.now(UTC))
    item = BoardItem(
        id="",
        scope="permanent",
        kind="card",
        title=title,
        body="about",
        source={"type": "builtin", "name": name},
        created_at=now,
        updated_at=now,
    )
    stored, _warnings = store.pin_item("kai-cto", item)
    return stored


def _source(item: BoardItem) -> BuiltinSource:
    source = read_source(item)
    assert isinstance(source, BuiltinSource)
    return source


def _returns(monkeypatch: pytest.MonkeyPatch, produce, name: str = "queue") -> None:
    """Give a built-in a result, or an exception to raise."""

    def run(subject, args):
        if isinstance(produce, BaseException):
            raise produce
        return produce

    real = builtins.BUILTINS[name]
    fake = builtins.Builtin(real.name, real.title, real.about, real.every, run)
    monkeypatch.setitem(builtins.BUILTINS, name, fake)


def _number(**fields) -> NumberResult:
    return NumberResult.model_validate({"show": "number", "value": 74, **fields})


# ── list and suggest ──────────────────────────────────────────────────────


def test_data_list_names_the_nine_built_ins(tmp_path: Path) -> None:
    r = _engine(_project(tmp_path), "data", "list")
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert len(lines) == 9
    assert [line.split()[0] for line in lines] == list(_NINE)


def test_data_suggest_gives_the_starters_and_the_ideas_of_the_role(tmp_path: Path) -> None:
    root = _project(tmp_path)
    r = _engine(root, "data", "suggest", "--advisor", "kai-cto")
    assert r.returncode == 0, r.stderr
    assert STARTER == ("hot", "queue", "context", "unfinished")
    for name in STARTER:
        assert f"- {name}" in r.stdout
    assert ROLE_IDEAS["cto"][0][0] in r.stdout


def test_data_suggest_for_an_unknown_role_gives_the_starters_only(tmp_path: Path) -> None:
    root = _project(tmp_path, advisor="rex-dev")
    r = _engine(root, "data", "suggest", "--advisor", "rex-dev")
    assert r.returncode == 0, r.stderr
    assert [line.split()[1] for line in r.stdout.splitlines() if line.startswith("- ")] == list(
        STARTER
    )


def test_role_ideas_cover_the_nine_roles() -> None:
    assert set(ROLE_IDEAS) == set("cto coo ceo cxo chro cro cdpo ciso cmo".split())
    assert all(title and measure for ideas in ROLE_IDEAS.values() for title, measure in ideas)


# ── add ───────────────────────────────────────────────────────────────────


def test_data_add_hangs_a_permanent_card_with_the_source(tmp_path: Path) -> None:
    root = _project(tmp_path)
    r = _add(root)
    assert r.returncode == 0, r.stderr
    item = _item(BoardStore(root), r.stdout.strip())
    assert (item.kind, item.scope) == ("card", "permanent")
    assert _source(item).name == "queue"
    assert item.body and item.title == "Queue"


def test_data_add_refuses_an_unknown_built_in_and_names_the_nine(tmp_path: Path) -> None:
    root = _project(tmp_path)
    r = _add(root, "nope")
    assert r.returncode != 0
    assert all(name in r.stderr for name in _NINE)
    assert BoardStore(root).list_items("kai-cto") == []


def test_data_add_refuses_an_interval_below_a_minute(tmp_path: Path) -> None:
    root = _project(tmp_path)
    r = _add(root, "queue", "--every", "30s")
    assert r.returncode != 0 and "1m to 24h" in r.stderr
    assert BoardStore(root).list_items("kai-cto") == []


def test_the_ninth_data_sticker_warns_and_is_still_added(tmp_path: Path) -> None:
    root = _project(tmp_path)
    store = BoardStore(root)
    for _ in range(7):
        _sticker(store)
    eighth = _add(root)
    assert eighth.returncode == 0 and "soft limit" not in eighth.stderr
    ninth = _add(root)
    assert ninth.returncode == 0
    assert "9 data stickers" in ninth.stderr and "soft limit 8" in ninth.stderr
    assert len(store.list_items("kai-cto")) == 9


def test_data_stickers_do_not_count_toward_the_five_permanent_notes(tmp_path: Path) -> None:
    root = _project(tmp_path)
    store = BoardStore(root)
    for _ in range(6):
        _sticker(store)

    def note():
        return _engine(root, "pin", "--advisor", "kai-cto", "--scope", "permanent", "--body", "x")

    for _ in range(5):
        r = note()
        assert r.returncode == 0 and "soft limit" not in r.stderr, r.stderr
    assert "6 permanent items" in note().stderr


# ── the runner ────────────────────────────────────────────────────────────


def test_run_item_stores_a_good_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = BoardStore(_project(tmp_path))
    item = _sticker(store)
    _returns(monkeypatch, _number(unit="open"))
    now = datetime.now(UTC)
    entry = runner.run_item(store, "kai-cto", item, _subject(store.data_root), now)
    assert entry.status == "ok" and entry.result is not None
    assert LiveCache(store, "kai-cto").load()[item.id] == entry


@pytest.mark.parametrize(
    "result",
    [
        _number(note=_SECRET),
        _number(unit=_SECRET),
        ListResult(show="list", items=[{"text": "a", "note": _SECRET}]),
        ListResult(show="list", items=[{"text": _SECRET}]),
        TableResult(show="table", columns=["a"], rows=[[_SECRET]]),
        SeriesResult(show="series", points=[{"at": _SECRET, "value": 1}]),
    ],
)
def test_a_secret_is_a_failed_run_that_names_only_the_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result
) -> None:
    store = BoardStore(_project(tmp_path))
    item = _sticker(store)
    _returns(monkeypatch, result)
    entry = runner.run_item(
        store, "kai-cto", item, _subject(store.data_root), datetime.now(UTC)
    )
    assert (entry.status, entry.reason_code) == ("failed", "secret")
    assert "github_token" in entry.reason
    assert _SECRET not in LiveCache(store, "kai-cto").path.read_text(encoding="utf-8")


def test_the_reason_of_a_failure_does_not_carry_a_secret(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = BoardStore(_project(tmp_path))
    item = _sticker(store)
    _returns(monkeypatch, ValueError(f"gh said {_SECRET}"))
    entry = runner.run_item(
        store, "kai-cto", item, _subject(store.data_root), datetime.now(UTC)
    )
    assert entry.status == "failed" and "github_token" in entry.reason
    assert _SECRET not in LiveCache(store, "kai-cto").path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "raised",
    [ValueError("damaged roster.yaml"), KeyError("boom"), RuntimeError("x\ny")],
)
def test_any_exception_of_a_run_is_a_failed_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raised: Exception
) -> None:
    store = BoardStore(_project(tmp_path))
    item = _sticker(store)
    _returns(monkeypatch, raised)
    entry = runner.run_item(
        store, "kai-cto", item, _subject(store.data_root), datetime.now(UTC)
    )
    assert entry.status == "failed" and entry.failures == 1
    assert entry.reason and "\n" not in entry.reason


@pytest.mark.parametrize("source", [{"type": "builtin", "name": "nope"}, {"type": "?"}])
def test_an_unknown_or_unreadable_source_is_blocked(tmp_path: Path, source: dict) -> None:
    store = BoardStore(_project(tmp_path))
    now = format_iso(datetime.now(UTC))
    item = BoardItem(
        id="itm_b",
        scope="permanent",
        kind="card",
        source=source,
        created_at=now,
        updated_at=now,
    )
    entry = runner.run_item(store, "kai-cto", item, _subject(store.data_root), datetime.now(UTC))
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source")


def test_a_result_nobody_waits_for_is_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = BoardStore(_project(tmp_path))
    item = _sticker(store)
    ran: list[bool] = []

    def still_there() -> bool:
        assert ran, "asked before the run"
        return False

    def run(subject, args):
        ran.append(True)
        return _number()

    real = builtins.BUILTINS["queue"]
    fake = builtins.Builtin(real.name, real.title, real.about, real.every, run)
    monkeypatch.setitem(builtins.BUILTINS, "queue", fake)
    entry = runner.run_item(
        store,
        "kai-cto",
        item,
        _subject(store.data_root),
        datetime.now(UTC),
        still_there=still_there,
    )
    assert entry.reason_code == "discarded"
    assert not LiveCache(store, "kai-cto").path.exists()


def test_a_check_that_raises_is_not_called_a_storage_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = BoardStore(_project(tmp_path))
    item = _sticker(store)
    _returns(monkeypatch, _number())

    def still_there() -> bool:
        raise RuntimeError("board gone")

    entry = runner.run_item(
        store, "kai-cto", item, _subject(store.data_root), datetime.now(UTC),
        still_there=still_there,
    )
    assert (entry.status, entry.reason_code) == ("failed", "check")
    assert "board gone" in entry.reason and "stored" not in entry.reason
    assert not LiveCache(store, "kai-cto").path.exists()


def test_run_item_does_not_raise_when_the_cache_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = BoardStore(_project(tmp_path))
    item = _sticker(store)
    _returns(monkeypatch, _number())
    LiveCache(store, "kai-cto").path.mkdir(parents=True)  # a folder where the file should be
    entry = runner.run_item(
        store, "kai-cto", item, _subject(store.data_root), datetime.now(UTC)
    )
    assert (entry.status, entry.reason_code) == ("failed", "cache")


# ── run ───────────────────────────────────────────────────────────────────


def test_data_run_prints_an_absent_result_and_exits_0(tmp_path: Path) -> None:
    root = _project(tmp_path)
    item_id = _add(root, "hot").stdout.strip()
    r = _engine(root, "data", "run", item_id, "--advisor", "kai-cto")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "not measured: no hot.md in this project"


def test_data_run_prints_the_value(tmp_path: Path) -> None:
    root = _project(tmp_path)
    spec = root / "ops" / "specs" / "001-x" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text("---\nstatus: done\n---\n", encoding="utf-8")
    item_id = _add(root, "specs").stdout.strip()
    r = _engine(root, "data", "run", item_id, "--advisor", "kai-cto")
    assert r.returncode == 0, r.stderr
    assert "done | 1" in r.stdout
    assert LiveCache(BoardStore(root), "kai-cto").load()[item_id].status == "ok"


def test_data_run_exits_1_when_the_run_fails(tmp_path: Path) -> None:
    root = _project(tmp_path)
    (root / "roster.yaml").write_text("github: [\n", encoding="utf-8")
    item_id = _add(root, "ci").stdout.strip()
    r = _engine(root, "data", "run", item_id, "--advisor", "kai-cto")
    assert r.returncode == 1
    assert "damaged roster.yaml" in r.stdout + r.stderr


def test_data_run_refuses_a_plain_note(tmp_path: Path) -> None:
    root = _project(tmp_path)
    item_id = _engine(root, "pin", "--advisor", "kai-cto", "--body", "hi").stdout.strip()
    r = _engine(root, "data", "run", item_id, "--advisor", "kai-cto")
    assert r.returncode == 1 and "not a data sticker" in r.stderr


def test_the_code_root_comes_from_the_registry_else_from_the_data_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from engine.cmd.board_data import subject_for

    root = _project(tmp_path)
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    assert subject_for(root, "kai-cto").code_root == root.parent.resolve()
    code = tmp_path / "elsewhere"
    code.mkdir()
    (code / ".conclave").symlink_to(root)
    RoomRegistry().register_project(root, code_root=code)
    assert subject_for(root, "kai-cto").code_root == code.resolve()


def test_a_data_folder_of_another_name_has_no_code_root_until_one_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from engine.cmd.board_data import subject_for

    root = tmp_path / "several-projects" / "widgets-data"
    root.mkdir(parents=True)
    (root / "roster.yaml").write_text("project:\n  name: Demo\n", encoding="utf-8")
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    assert subject_for(root, "kai-cto").code_root is None
    code = tmp_path / "widgets"
    code.mkdir()
    (code / ".conclave").symlink_to(root)
    reg = RoomRegistry()
    reg.register_project(root, code_root=code)
    # A later registration that knows no code root keeps the recorded one.
    assert reg.register_project(root).code_root == str(code.resolve())
    assert subject_for(root, "kai-cto").code_root == code.resolve()


@pytest.mark.parametrize(
    ("named", "recorded"), [("code", True), ("data", False), ("gone", False), ("", False)]
)
def test_session_start_records_the_code_root_it_was_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, named: str, recorded: bool
) -> None:
    root = tmp_path / "widgets-data"
    root.mkdir()
    (root / "roster.yaml").write_text("project:\n  name: Demo\n", encoding="utf-8")
    (tmp_path / "code" / ".git").mkdir(parents=True)  # a repository beside the data's
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    path = {"code": tmp_path / "code", "data": root, "gone": tmp_path / "gone", "": ""}[named]
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(path))
    session_init._sync_board_on_start("kai-cto", root, 0)
    [entry] = RoomRegistry().load().projects
    assert entry.code_root == (str((tmp_path / "code").resolve()) if recorded else None)


# ── board read ────────────────────────────────────────────────────────────


def _read(root: Path) -> str:
    r = _engine(root, "read", "--self", "--advisor", "kai-cto")
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_board_read_shows_the_value_its_age_and_its_troubles(tmp_path: Path) -> None:
    root = _project(tmp_path)
    store = BoardStore(root)
    item = _sticker(store)
    cache = LiveCache(store, "kai-cto")
    result = _number(unit="tasks", note="6 p1")
    now = datetime.now(UTC)
    assert "value: not run yet" in _read(root)

    cache.good(item.id, _source(item), result, now - timedelta(minutes=4))
    shown = _read(root)
    assert "value: 74 tasks (6 p1) · 4m old" in shown and "out of date" not in shown

    cache.good(item.id, _source(item), result, now - timedelta(hours=2))
    assert "value: 74 tasks (6 p1) · 2h old · out of date" in _read(root)

    cache.bad(item.id, _source(item), "failed", "error", "gh: exit 1", now)
    assert "out of date · last run failed: gh: exit 1" in _read(root)


def test_board_read_lists_several_lines_under_the_age(tmp_path: Path) -> None:
    root = _project(tmp_path)
    store = BoardStore(root)
    item = _sticker(store)
    result = ListResult(show="list", items=[{"text": "one"}, {"text": "two"}])
    LiveCache(store, "kai-cto").good(item.id, _source(item), result, datetime.now(UTC))
    assert "  value · 0m old:\n    - one\n    - two" in _read(root)


def test_board_read_ignores_the_result_of_another_source(tmp_path: Path) -> None:
    root = _project(tmp_path)
    store = BoardStore(root)
    item = _sticker(store)
    other = BuiltinSource(type="builtin", name="specs")
    LiveCache(store, "kai-cto").good(item.id, other, _number(), datetime.now(UTC))
    shown = _read(root)
    assert "74" not in shown.replace(item.id, "") and "value: not run yet" in shown


def test_an_unreadable_source_does_not_break_the_listing(tmp_path: Path) -> None:
    root = _project(tmp_path)
    store = BoardStore(root)
    _sticker(store, title="Bad")
    good = _sticker(store, title="Good")
    path = store.durable_path("kai-cto")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["items"][0]["source"] = {"type": "later"}
    path.write_text(json.dumps(data), encoding="utf-8")
    LiveCache(store, "kai-cto").good(good.id, _source(good), _number(), datetime.now(UTC))
    shown = _read(root)
    assert "value: cannot be read: bad source" in shown and "value: 74 · 0m old" in shown


# ── session start ─────────────────────────────────────────────────────────


def test_session_start_counts_the_data_stickers_and_runs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    store = BoardStore(root)
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    RoomRegistry().register_project(root)
    hint = session_init._step_own_data("kai-cto", root)
    assert hint and hint.startswith("  own-data: no data sticker yet") and "\n" not in hint

    stickers = [_sticker(store) for _ in range(5)]
    cache = LiveCache(store, "kai-cto")
    now = datetime.now(UTC)
    bad = ListResult(show="list", items=[{"text": "audits", "level": "bad"}])
    cache.good(stickers[0].id, _source(stickers[0]), bad, now)
    cache.bad(stickers[1].id, _source(stickers[1]), "failed", "error", "no", now)
    monkeypatch.setattr(runner, "run_item", lambda *a, **k: pytest.fail("ran"))
    monkeypatch.setattr(runner, "run_source", lambda *a, **k: pytest.fail("ran"))
    before = cache.path.read_bytes()
    assert session_init._step_own_data("kai-cto", root) == (
        "  own-data: 5 stickers · 1 bad · 1 failed"
    )
    assert cache.path.read_bytes() == before
    cache.bad(stickers[2].id, _source(stickers[2]), "blocked", "needs_grant", "no", now)
    assert session_init._step_own_data("kai-cto", root) == (
        "  own-data: 5 stickers · 1 bad · 1 failed · 1 blocked"
    )


def test_session_start_hints_at_a_data_sticker_only_where_the_room_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    assert session_init._step_own_data("kai-cto", root) is None  # no room, an empty board

    now = format_iso(datetime.now(UTC))
    note, _ = BoardStore(root).pin_item(
        "kai-cto", BoardItem(id="", title="Now", created_at=now, updated_at=now)
    )
    hint = session_init._step_own_data("kai-cto", root)
    assert hint and "no data sticker yet" in hint

    BoardStore(root).unpin_item("kai-cto", note.id)
    assert session_init._step_own_data("kai-cto", root) is None
    RoomRegistry().register_project(root)
    hint = session_init._step_own_data("kai-cto", root)
    assert hint and "no data sticker yet" in hint


def test_replacing_a_sticker_with_new_text_makes_it_a_note(tmp_path: Path) -> None:
    root = _project(tmp_path)
    store = BoardStore(root)
    sticker = _sticker(store, title="Queue")
    pin = ("pin", "--advisor", "kai-cto", "--replace", sticker.id)

    # The same words renew it and keep its source, as `edit` does whatever it changes.
    r = _engine(root, *pin, "--title", "Queue", "--body", "about")
    assert r.returncode == 0, r.stderr
    assert _item(store, sticker.id).source == sticker.source
    r = _engine(root, "edit", sticker.id, "--advisor", "kai-cto", "--title", "The queue")
    assert r.returncode == 0, r.stderr
    assert _item(store, sticker.id).source == sticker.source

    r = _engine(root, *pin, "--title", "Ship on Friday", "--body", "a plain note")

    assert r.returncode == 0, r.stderr
    assert "no longer a data sticker" in r.stderr
    assert _item(store, sticker.id).source is None
    assert _item(store, sticker.id).title == "Ship on Friday"


def test_session_start_survives_a_damaged_cache_or_board(tmp_path: Path) -> None:
    root = _project(tmp_path)
    store = BoardStore(root)
    _sticker(store)
    cache = LiveCache(store, "kai-cto")
    cache.path.parent.mkdir(parents=True, exist_ok=True)
    cache.path.write_text("{", encoding="utf-8")
    assert session_init._step_own_data("kai-cto", root) == "  own-data: 1 sticker"
    store.durable_path("kai-cto").write_text("{", encoding="utf-8")
    assert session_init._step_own_data("kai-cto", root) is None


def test_session_start_prints_the_data_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _project(tmp_path)
    _sticker(BoardStore(root))
    for key, value in _env(root).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(session_init, "_advisor_summary", lambda advisor, root: (0, []))
    monkeypatch.setattr(session_init, "_known_advisors", lambda root: {"kai-cto"})
    monkeypatch.setattr(session_init, "_pin_engine_root_to_own_copy", list)
    assert session_init.main(["--advisor", "kai-cto"]) == 0
    assert "  own-data: 1 sticker\n" in capsys.readouterr().out


# ── the pin hint ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "args, hinted",
    [
        (("--body", "Open: 74, p1: 6"), True),
        (("--kind", "checklist", "--item", "74 open", "--item", "6 urgent"), True),
        (("--body", "Ship v2 by p1, one of 3"), False),
        (("--body", "Call on 2026-12-26"), False),
        (("--body", "Call at 14:30, moved to 2026-12-27T09:00Z"), False),
        (("--body", "On 2026-12-26 at 14:30: 74 open, 6 urgent"), True),
        (
            (
                "--kind",
                "sketch_svg",
                "--body",
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                '<rect width="8" height="2"/></svg>',
            ),
            False,
        ),
    ],
)
def test_pin_suggests_a_data_sticker_for_numbers(
    tmp_path: Path, args: tuple[str, ...], hinted: bool
) -> None:
    r = _engine(_project(tmp_path), "pin", "--advisor", "kai-cto", *args)
    assert r.returncode == 0, r.stderr
    assert ("board data" in r.stderr) is hinted


def test_pin_on_the_shared_board_gives_no_hint(tmp_path: Path) -> None:
    r = _engine(_project(tmp_path), "pin", "--project", "--as", "kai-cto", "--body", "74 and 6")
    assert r.returncode == 0, r.stderr
    assert "board data" not in r.stderr


# ── the pin hint and times ────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("body", "hinted"),
    [
        ("p1:74, p2:12", True),
        ("open p0:10 p1:25", True),
        ("standup 09:30, review 17:45:10", False),
        ("from 9:00 to 18:00", False),
        ("see #285 and #296, AI#16", False),
        ("shipped 1.9.3, next is 1.10.0", False),
        ("2026-12-26: v1.10 after PR #456", False),
        ("#285 left 74 open, 6 urgent", True),
    ],
)
def test_the_hint_takes_a_time_for_no_number_and_a_priority_count_for_one(body, hinted):
    from engine.cmd.board import _number_hint

    now = format_iso(datetime(2026, 12, 26, tzinfo=UTC))
    item = BoardItem(
        id="", scope="permanent", kind="card", title="t", body=body,
        created_at=now, updated_at=now,
    )
    assert bool(_number_hint(item)) is hinted


# ── the shortest interval ─────────────────────────────────────────────────


@pytest.mark.parametrize(("name", "every", "floor"), [("audits", "30m", "1h"), ("ci", "4m", "5m")])
def test_data_add_refuses_an_interval_below_the_built_ins_shortest(tmp_path, name, every, floor):
    root = _project(tmp_path)
    r = _add(root, name, "--every", every)
    assert r.returncode != 0
    assert floor in r.stderr
    assert BoardStore(root).list_items("kai-cto") == []


def test_board_read_judges_staleness_by_the_interval_the_room_enforces(tmp_path):
    root = _project(tmp_path)
    store = BoardStore(root)
    now = format_iso(datetime.now(UTC))
    source = {"type": "builtin", "name": "audits", "every": "1m"}
    item, _ = store.pin_item(
        "kai-cto",
        BoardItem(id="", scope="permanent", kind="card", title="A", source=source,
                  created_at=now, updated_at=now),
    )
    ran = datetime.now(UTC) - timedelta(minutes=30)
    result = NumberResult(show="number", value=1)
    LiveCache(store, "kai-cto").good(item.id, read_source(item), result, ran)
    out = _read(root)
    assert "30m old" in out
    assert "out of date" not in out


def test_a_recorded_code_folder_that_is_gone_counts_as_not_recorded(tmp_path: Path) -> None:
    from enginelib.board.registry import code_root_of

    gone = str(tmp_path / "removed-worktree")
    assert code_root_of(tmp_path / "code" / ".conclave", gone) == tmp_path / "code"
    assert code_root_of(tmp_path / "widgets-data", gone) is None

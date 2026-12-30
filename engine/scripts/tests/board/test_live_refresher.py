"""The refresher: what runs, when, and what happens to a result nobody wants any more.

Time is a clock the test moves, and a run waits on events: nothing here sleeps.
"""
from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from engine.live.builtins import BUILTINS, Builtin
from engine.live.runner import run_item
from engine.live.sandbox import RunRefused
from engine.room_server.refresher import LiveRefresher
from engine.room_server.watcher import FileChangeWatcher
from enginelib.board import BoardItem, BoardStore, format_iso
from enginelib.board.live import NumberResult, read_source
from enginelib.board.live_cache import LiveCache
from enginelib.board.project_store import ProjectBoardStore
from enginelib.board.registry import ProjectEntry, RoomRegistry

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
WAIT = 5


class Source:
    """A built-in the test controls: it counts its runs and can be held open."""

    def __init__(self) -> None:
        self.subjects: list = []
        self.running = 0
        self.most_at_once = 0
        self.release = threading.Event()
        self.release.set()
        self.started = threading.Semaphore(0)
        self._lock = threading.Lock()

    def __call__(self, subject, args):
        with self._lock:
            self.subjects.append(subject)
            self.running += 1
            self.most_at_once = max(self.most_at_once, self.running)
        self.started.release()
        assert self.release.wait(WAIT)
        with self._lock:
            self.running -= 1
        return NumberResult(show="number", value=7)


class Room:
    def __init__(self, tmp_path: Path, source: Source) -> None:
        self.root = tmp_path / "proj" / ".conclave"
        self.root.mkdir(parents=True)
        self.project = ProjectEntry(
            project_id="prj_test",
            name="Demo",
            data_root=str(self.root),
            registered_at=format_iso(NOW),
            last_seen_at=format_iso(NOW),
        )
        self.source = source
        self.now = NOW
        self.store = BoardStore(self.root)
        self.watcher = FileChangeWatcher(RoomRegistry(home=tmp_path / "room"))
        self.page = self.watcher.subscribe()
        self.runs: list[str] = []
        self.live = LiveRefresher(
            lambda: [self.project], self.watcher, run=self._run, clock=lambda: self.now, tick_s=3600
        )

    def _run(self, store, key, item, subject, now, *, still_there):
        self.runs.append(item.id)
        return run_item(store, key, item, subject, now, still_there=still_there)

    def pin(self, key="kai-cto", *, store=None, by=None, name="fake", every="15m") -> str:
        item = BoardItem(
            id="",
            scope="permanent",
            kind="card",
            title="t",
            source={"type": "builtin", "name": name, "every": every},
            created_at=format_iso(NOW),
            updated_at=format_iso(NOW),
        )
        stored, _ = (store or self.store).pin_item(key, item, by=by, max_permanent=99)
        return stored.id

    def settle(self) -> None:
        assert self.live.wait_idle(WAIT)

    def events(self) -> list[dict]:
        found = []
        while not self.page.empty():
            found.append(self.page.get_nowait())
        return found

    def cached(self, key="kai-cto") -> dict:
        return LiveCache(self.store, key).load()

    def views(self, key="kai-cto", store=None) -> dict:
        store = store or self.store
        return self.live.live_views("prj_test", store, key, store.list_items(key))


@pytest.fixture
def source(monkeypatch) -> Source:
    fake = Source()
    monkeypatch.setitem(BUILTINS, "fake", Builtin("fake", "Fake", "fake", "15m", fake))
    return fake


@pytest.fixture
def room(tmp_path, source):
    made = Room(tmp_path, source)
    made.live.start()
    yield made
    source.release.set()
    made.live.stop()


def test_nothing_runs_without_a_page(room):
    room.pin()
    room.watcher.unsubscribe(room.page)

    assert room.live.tick() == 0
    room.settle()
    assert room.runs == []


def test_due_items_run_two_at_a_time(room, source):
    ids = [room.pin() for _ in range(6)]
    source.release.clear()

    assert room.live.tick() == 6
    assert source.started.acquire(timeout=WAIT) and source.started.acquire(timeout=WAIT)
    assert not source.started.acquire(timeout=0.2), "a third run started beside the two"
    source.release.set()
    room.settle()

    assert sorted(room.runs) == sorted(ids)
    assert source.most_at_once == 2
    assert {e["item_id"] for e in room.events()} == set(ids)


def test_a_result_is_sent_to_the_page(room, source):
    item_id = room.pin()
    assert room.views() == {
        item_id: {
            "status": "pending", "result": None, "as_of": None, "tried_at": None,
            "every_s": 900, "reason": None, "points": [],
        }
    }

    room.live.tick()
    room.settle()

    (event,) = room.events()
    assert (event["event"], event["project_id"], event["board"], event["item_id"]) == (
        "data_updated", "prj_test", "kai-cto", item_id,
    )
    assert event["live"] == room.views()[item_id]
    assert event["live"]["status"] == "ok"
    assert event["live"]["result"]["value"] == 7
    assert event["live"]["points"] == [{"at": format_iso(NOW), "value": 7.0}]
    subject = source.subjects[0]
    assert (subject.advisor, subject.data_root, subject.code_root) == (
        "kai-cto", room.root.resolve(), room.root.resolve().parent,
    )


def test_not_due_is_left_alone(room):
    room.pin()
    room.live.tick()
    room.settle()

    room.now += timedelta(minutes=14)
    assert room.live.tick() == 0
    room.now += timedelta(minutes=1)
    assert room.live.tick() == 1


def test_a_clock_that_went_back_does_not_stall(room):
    room.pin()
    room.live.tick()
    room.settle()

    room.now -= timedelta(hours=5)
    assert room.live.tick() == 1


def test_same_item_is_not_queued_twice(room, source):
    room.pin()
    source.release.clear()

    assert room.live.tick() == 1
    assert source.started.acquire(timeout=WAIT)
    room.now += timedelta(hours=1)
    assert room.live.tick() == 0
    source.release.set()
    room.settle()

    assert len(room.runs) == 1


def test_a_refresh_asked_while_it_runs_is_run_once_more(room, source):
    item_id = room.pin()
    source.release.clear()
    room.live.tick()
    assert source.started.acquire(timeout=WAIT)
    room.watcher.unsubscribe(room.page)

    assert room.live.request("prj_test", "kai-cto", item_id)
    assert room.live.request("prj_test", "kai-cto", item_id)
    source.release.set()
    room.settle()

    assert room.runs == [item_id, item_id]


@pytest.mark.parametrize("others", [0, 1])
def test_the_result_of_a_removed_sticker_leaves_the_cache(room, others):
    gone = room.pin()
    kept = [room.pin() for _ in range(others)]
    room.live.tick()
    room.settle()
    assert set(room.cached()) == {gone, *kept}

    room.store.unpin_item("kai-cto", gone)
    room.live.tick()

    assert set(room.cached()) == set(kept)


def test_a_new_author_of_a_shared_sticker_does_not_wait_out_the_old_attempt(room, monkeypatch):
    shared = ProjectBoardStore(room.root, "prj_test")
    room.pin("prj_test", store=shared, by="vera-cto")

    def full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(LiveCache, "good", full)
    room.live.tick()
    room.settle()
    assert room.live.tick() == 0
    path = shared.durable_path("prj_test")
    path.write_text(
        path.read_text(encoding="utf-8").replace('"vera-cto"', '"sage-cto"'), encoding="utf-8"
    )

    assert room.views("prj_test", shared).popitem()[1]["status"] == "pending"
    assert room.live.tick() == 1


def test_a_request_does_not_wait_until_due(room):
    item_id = room.pin()
    room.live.tick()
    room.settle()
    room.watcher.unsubscribe(room.page)

    assert room.live.request("prj_test", "kai-cto", item_id)
    room.settle()

    assert room.runs == [item_id, item_id]


def test_a_request_goes_before_what_is_due(room, source):
    # One worker: two take their jobs in turn but run side by side, so which of them records
    # its run first is not decided by the queue.
    room.live.stop()
    room.live.workers = 1
    room.live.start()
    ids = [room.pin() for _ in range(4)]
    source.release.clear()
    room.live.tick()
    assert source.started.acquire(timeout=WAIT)
    assert room.live.request("prj_test", "kai-cto", ids[3])
    source.release.set()
    room.settle()
    assert room.runs == [ids[0], ids[3], ids[1], ids[2]]


def test_a_request_for_no_data_sticker(room):
    note = BoardItem(
        id="", scope="permanent", title="t",
        created_at=format_iso(NOW), updated_at=format_iso(NOW),
    )
    stored, _ = room.store.pin_item("kai-cto", note)

    assert not room.live.request("prj_test", "kai-cto", stored.id)
    assert not room.live.request("prj_test", "kai-cto", "itm_none")
    assert not room.live.request("prj_none", "kai-cto", stored.id)


@pytest.mark.parametrize("change", ["unpin", "replace"])
def test_late_result_of_a_removed_sticker_is_dropped(room, source, change):
    item_id = room.pin()
    source.release.clear()
    room.live.tick()
    assert source.started.acquire(timeout=WAIT)

    if change == "unpin":
        room.store.unpin_item("kai-cto", item_id)
    else:
        path = room.store.durable_path("kai-cto")
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace('"15m"', '"5m"'), encoding="utf-8")
    source.release.set()
    room.settle()

    assert room.cached() == {}
    assert room.events() == []
    # A replaced source is due at once, not after the old one's interval.
    assert room.live.tick() == (1 if change == "replace" else 0)


def test_a_result_the_cache_cannot_take_is_shown_and_not_retried_at_once(room, monkeypatch):
    item_id = room.pin()

    def full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(LiveCache, "good", full)
    room.live.tick()
    room.settle()

    (event,) = room.events()
    assert event["live"]["status"] == "failed"
    assert event["live"]["reason"]["code"] == "cache"
    assert event["live"]["tried_at"] == format_iso(NOW)
    assert room.views()[item_id] == event["live"]
    assert room.live.tick() == 0
    room.now += timedelta(minutes=15)
    assert room.live.tick() == 1


def test_a_bad_source_is_shown_blocked_and_never_run(room):
    item_id = room.pin()
    path = room.store.durable_path("kai-cto")
    path.write_text(
        path.read_text(encoding="utf-8").replace('"15m"', '"1s"'), encoding="utf-8"
    )

    assert room.live.tick() == 0
    view = room.views()[item_id]
    assert (view["status"], view["reason"]["code"]) == ("blocked", "bad_source")
    assert room.live.request("prj_test", "kai-cto", item_id)
    room.settle()
    assert room.runs == []
    assert room.events()[0]["live"] == view


def test_the_shared_board_runs_for_whoever_hung_the_sticker(room, source):
    shared = ProjectBoardStore(room.root, "prj_test")
    item_id = room.pin("prj_test", store=shared, by="vera-cto")

    assert room.live.tick() == 1
    room.settle()

    assert source.subjects[0].advisor == "vera-cto"
    (event,) = room.events()
    assert (event["board"], event["item_id"]) == ("prj_test", item_id)


def test_a_shared_sticker_without_an_advisor_is_blocked(room):
    shared = ProjectBoardStore(room.root, "prj_test")
    item_id = room.pin("prj_test", store=shared, by="vera-cto")
    path = shared.durable_path("prj_test")
    path.write_text(
        path.read_text(encoding="utf-8").replace('"vera-cto"', '"../vera"'), encoding="utf-8"
    )

    assert room.live.tick() == 0
    view = room.views("prj_test", shared)[item_id]
    assert (view["status"], view["reason"]["code"]) == ("blocked", "no_advisor")
    assert "which advisor" in view["reason"]["detail"]
    assert room.live.request("prj_test", "prj_test", item_id)
    assert room.events()[0]["live"] == view


def test_one_damaged_board_does_not_stop_the_others(room):
    room.pin("abe-cto")
    item_id = room.pin()
    room.store.durable_path("abe-cto").write_text("{", encoding="utf-8")

    assert room.live.tick() == 1
    room.settle()
    assert room.runs == [item_id]


def test_a_run_that_raises_leaves_the_workers_alive(room, caplog):
    _, _, third = room.pin(), room.pin(), room.pin()
    real = room.live.run

    def run(store, key, item, *args, **kwargs):
        if item.id != third:
            raise RuntimeError("boom")
        return real(store, key, item, *args, **kwargs)

    room.live.run = run
    with caplog.at_level(logging.ERROR):
        assert room.live.tick() == 3
        room.settle()

    assert set(room.cached()) == {third}
    assert "boom" in caplog.text
    assert room.live.tick() == 0, "a run that raised waits its interval like any other"


def test_the_ticker_survives_a_tick_that_raises(tmp_path, source):
    room = Room(tmp_path, source)
    ticked = threading.Event()
    calls: list[int] = []

    def projects():
        calls.append(1)
        if len(calls) > 1:
            ticked.set()
        raise RuntimeError("no registry")

    room.live.projects = projects
    room.live.tick_s = 0.01
    room.live.start()
    try:
        assert ticked.wait(WAIT)
    finally:
        room.live.stop()


def test_stop_does_not_wait_for_a_run_and_drops_its_result(room, source):
    room.pin()
    source.release.clear()
    room.live.tick()
    assert source.started.acquire(timeout=WAIT)
    workers = list(room.live._threads)

    room.live.stop()

    assert source.running == 1, "stop returned while the run was still going"
    source.release.set()
    for thread in workers:
        thread.join(WAIT)
        assert not thread.is_alive()
    assert room.cached() == {}
    assert room.events() == []


def test_a_board_file_that_is_missing_keeps_the_history(room):
    shared = ProjectBoardStore(room.root, "prj_test")
    room.pin("prj_test", store=shared, by="vera-cto")
    room.live.tick()
    room.settle()
    cache = LiveCache(shared, "prj_test")
    assert cache.load()
    board = shared.durable_path("prj_test")
    kept = board.read_text(encoding="utf-8")
    board.unlink()  # a checkout of a branch without it

    room.live.tick()

    assert cache.load()
    board.write_text(kept, encoding="utf-8")
    [item] = shared.list_items("prj_test")
    shared.unpin_item("prj_test", item.id, by="vera-cto")
    room.live.tick()
    assert cache.load() == {}


def test_the_built_ins_shortest_interval_is_enforced(room, source, monkeypatch):
    monkeypatch.setitem(BUILTINS, "slow", Builtin("slow", "Slow", "slow", "6h", source, "1h"))
    item = room.pin(name="slow", every="1m")
    room.live.tick()
    room.settle()
    assert room.views()[item]["every_s"] == 3600

    room.now = NOW + timedelta(minutes=59)
    assert room.live.tick() == 0
    room.now = NOW + timedelta(minutes=60)
    assert room.live.tick() == 1
    room.settle()


def test_the_shortest_intervals():
    assert {name: b.min_every for name, b in BUILTINS.items()} == {
        "hot": "1m", "queue": "1m", "context": "1m", "rhythm": "1m", "unfinished": "1m",
        "feedback": "1m", "specs": "1m", "audits": "1h", "ci": "5m",
    }


def test_a_project_without_a_known_code_root_has_none_in_its_subject(room, source):
    plain = room.root.parent / "data-of-another-name"
    plain.mkdir()
    room.project = room.project.model_copy(update={"data_root": str(plain)})
    room.store = BoardStore(plain)
    room.pin()
    room.live.tick()
    room.settle()
    assert [s.code_root for s in source.subjects] == [None]


# ── a blocked result ──────────────────────────────────────────────────────


def _cached_as_blocked(room, item_id) -> None:
    item = next(it for it in room.store.list_items("kai-cto") if it.id == item_id)
    declared = read_source(item)
    LiveCache(room.store, "kai-cto").bad(
        item_id, declared, "blocked", "sandbox_missing", "no srt", room.now
    )


def test_a_stored_blocked_result_is_tried_when_the_room_starts(room):
    item_id = room.pin()
    _cached_as_blocked(room, item_id)

    assert room.live.tick() == 1
    room.settle()
    assert room.cached()[item_id].status == "ok"


def test_a_sticker_that_stays_blocked_waits_for_its_interval(room, monkeypatch):
    def refused(subject, args):
        raise RunRefused("sandbox_missing", "no srt")

    monkeypatch.setitem(BUILTINS, "fake", Builtin("fake", "Fake", "fake", "15m", refused))
    item_id = room.pin()
    _cached_as_blocked(room, item_id)
    assert room.live.tick() == 1
    room.settle()

    for _ in range(3):
        assert room.live.tick() == 0
    room.now += timedelta(minutes=15)
    assert room.live.tick() == 1


# ── a heavy built-in ──────────────────────────────────────────────────────


def test_two_slow_audits_leave_a_worker_for_the_rest(room, source, monkeypatch):
    slow = Source()
    slow.release.clear()
    monkeypatch.setitem(BUILTINS, "audits", Builtin("audits", "A", "a", "1h", slow, "1h"))
    first, second = room.pin(name="audits", every="1h"), room.pin(name="audits", every="1h")
    others = [room.pin() for _ in range(3)]

    assert room.live.tick() == 5
    assert slow.started.acquire(timeout=WAIT)
    for _ in others:
        assert source.started.acquire(timeout=WAIT), "the slow audits held both workers"
    assert not slow.started.acquire(timeout=0.2), "a second audits run started beside the first"
    # A press is no way round it, and the ones behind it still run.
    assert room.live.request("prj_test", "kai-cto", second)
    assert room.live.request("prj_test", "kai-cto", others[0])
    assert source.started.acquire(timeout=WAIT)

    slow.release.set()
    room.settle()

    assert slow.most_at_once == 1
    assert sorted(room.runs) == sorted([first, second, *others, others[0]])

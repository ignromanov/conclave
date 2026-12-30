"""engine.room_server.refresher — run what is due on the boards of an open room (Spec 126).

One ticker finds the due data stickers and two workers run them. Nothing runs while no page is
open, except a refresh somebody pressed for. A sticker is queued once until its run is over and
waits its turn behind what was queued before it, so a slow one cannot crowd out the others.
The boards are read without their locks: a run takes minutes at worst, and the cache takes the
lock itself.
"""
from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from engine.live.builtins import Subject, interval_s
from engine.live.runner import run_item
from engine.live.sandbox import INSTALL
from engine.room_server.watcher import FileChangeWatcher
from enginelib.board import BoardItem, BoardStore, utc_now
from enginelib.board.grants import GrantBook
from enginelib.board.live import BuiltinSource, ScriptSource, Source, read_source
from enginelib.board.live_cache import LiveCache, LiveEntry, current_entry, next_due, source_key
from enginelib.board.project_store import ProjectBoardStore
from enginelib.board.registry import ProjectEntry, judge_code_root
from enginelib.board.validators import validate_advisor_slug

_log = logging.getLogger(__name__)

_STOP_WAIT_S = 1.0
_NO_ADVISOR = "nothing says which advisor hung this sticker, so there is nobody to run it for"
#: Built-ins that run for minutes: one at a time, so that the other worker stays free.
_HEAVY = frozenset({"audits"})

#: What the shared board records when it does not know who hung a note.
_NOBODY = frozenset({"user", "unknown"})

#: project id, board key (an advisor id, or the project id), item id
_Job = tuple[str, str, str]


#: Runs whose outcome did not reach the cache, so only this process can tell the page.
_UNSTORED = frozenset({"cache", "check"})

#: Reasons the page answers with the command that installs the sandbox.
_NEEDS_SRT = frozenset({"sandbox_missing", "sandbox_version"})
_WITHDRAWN = "the operator has not allowed what this script asks for"


@dataclass
class _Attempt:
    """The last run of an item as this process remembers it: not every outcome reaches the
    cache, and without this such an item would run again on every tick."""

    source_key: str
    advisor: str  # a sticker given to somebody else is a new source to this memory
    at: datetime
    unstored: LiveEntry | None = None  # a result the cache could not take

    def of(self, source: Source, advisor: str) -> bool:
        return (self.source_key, self.advisor) == (source_key(source), advisor)


@dataclass(frozen=True)
class _Board:
    project: ProjectEntry
    store: BoardStore
    key: str

    def items(self) -> list[BoardItem]:
        """What hangs for good: a source is allowed on nothing else."""
        board = self.store._read_durable(self.key)
        return list(board.items) if board else []

    def item(self, item_id: str) -> BoardItem | None:
        return next((it for it in self.items() if it.id == item_id), None)


def _is_heavy(source: Source) -> bool:
    return isinstance(source, BuiltinSource) and source.name in _HEAVY


def _asks(source: Source) -> bool:
    return isinstance(source, ScriptSource) and not source.needs.is_empty()


def _subject(board: _Board, advisor: str) -> Subject:
    root = Path(board.project.data_root).resolve()
    code_root, code_why = judge_code_root(root, board.project.code_root)
    return Subject(
        project_id=board.project.project_id,
        data_root=root,
        code_root=code_root,
        advisor=advisor,
        code_why=code_why,
    )


def _advisor(store: BoardStore, key: str, item: BoardItem) -> str | None:
    """Whom the sticker runs for: the board's advisor, on the shared board whoever hung it."""
    if not isinstance(store, ProjectBoardStore):
        return key
    if item.by in _NOBODY:
        return None
    try:
        return validate_advisor_slug(item.by)
    except ValueError:
        return None


def _runnable(
    store: BoardStore, key: str, item: BoardItem
) -> tuple[Source, str] | dict[str, str] | None:
    """The source and whom it runs for, the reason it cannot run, or `None` for a plain item."""
    try:
        source = read_source(item)
    except Exception as exc:
        return {"code": "bad_source", "detail": str(exc)}
    if source is None:
        return None
    advisor = _advisor(store, key, item)
    return (source, advisor) if advisor else {"code": "no_advisor", "detail": _NO_ADVISOR}


def _view(
    status: str,
    entry: LiveEntry | None = None,
    every_s: int | None = None,
    reason: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "result": entry.result if entry else None,
        "as_of": entry.as_of if entry else None,
        "tried_at": entry.tried_at if entry else None,
        "every_s": every_s,
        "reason": reason,
        "points": [{"at": at, "value": v} for at, v in entry.points] if entry else [],
    }


class LiveRefresher:
    def __init__(
        self,
        projects: Callable[[], list[ProjectEntry]],
        watcher: FileChangeWatcher,
        *,
        run: Callable[..., LiveEntry] = run_item,
        clock: Callable[[], datetime] = utc_now,
        tick_s: float = 2.0,
        workers: int = 2,
    ) -> None:
        self.projects = projects
        self.watcher = watcher
        self.run = run
        self.clock = clock
        self.tick_s = tick_s
        self.workers = workers
        # Guards the seven below; notified when a job is queued or done, and on stop.
        self._changed = threading.Condition()
        self._queue: deque[_Job] = deque()
        self._pending: dict[_Job, bool] = {}  # queued or running; True when asked for by hand
        self._again: set[_Job] = set()  # asked for by hand while running
        self._attempts: dict[_Job, _Attempt] = {}
        self._heavy: set[_Job] = set()  # queued or running jobs of a heavy built-in
        self._heavy_running = False
        self._stopped = threading.Event()
        self._threads: list[threading.Thread] = []

    # ── life ──────────────────────────────────────────────────────────────

    def start(self) -> None:
        if self._threads:
            return
        self._stopped.clear()
        targets = [self._tick_forever, *[self._work] * self.workers]
        self._threads = [
            threading.Thread(target=target, name=f"conclave-room-live-{n}", daemon=True)
            for n, target in enumerate(targets)
        ]
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        """Returns soon. A worker inside a run is left behind, and its result is dropped."""
        self._stopped.set()
        with self._changed:
            self._queue.clear()
            self._pending.clear()
            self._again.clear()
            self._changed.notify_all()
        deadline = time.monotonic() + _STOP_WAIT_S
        for thread in self._threads:
            thread.join(timeout=max(deadline - time.monotonic(), 0))
        self._threads = []

    def wait_idle(self, timeout: float) -> bool:
        """Whether everything queued is done within `timeout` seconds."""
        with self._changed:
            return self._changed.wait_for(lambda: not self._pending, timeout)

    # ── finding work ──────────────────────────────────────────────────────

    def tick(self) -> int:
        """Queue what is due. Returns how many runs it queued."""
        if not self.watcher.subscriber_count():
            return 0
        queued = 0
        for project in self.projects():
            try:
                boards = self._boards(project)
            except Exception:
                _log.exception("data stickers: cannot list the boards of %s", project.data_root)
                continue
            for board in boards:
                try:
                    queued += self._queue_due(board)
                except (OSError, ValueError):
                    continue  # a damaged board: the page says so itself
                except Exception:
                    _log.exception("data stickers: board %s of %s", board.key, project.data_root)
        return queued

    def _boards(self, project: ProjectEntry) -> list[_Board]:
        root = Path(project.data_root)
        if not root.is_dir():
            return []
        personal = BoardStore(root)
        shared = ProjectBoardStore(root, project.project_id)
        return [
            *(_Board(project, personal, key) for key in personal.list_boards()),
            _Board(project, shared, project.project_id),
        ]

    def _queue_due(self, board: _Board) -> int:
        cache = LiveCache(board.store, board.key)
        # A board file that is not there (a checkout of another branch) says nothing about
        # which stickers are gone, and the history cannot be rebuilt.
        durable = board.store.durable_path(board.key)
        present = durable.is_file()
        # Read before the items: a result stored in between must not look like a leftover.
        entries = cache.load()
        items = [it for it in board.items() if it.source is not None]
        kept = {it.id for it in items}
        if not entries.keys() <= kept and present and durable.is_file():
            # A cache that cannot be written now is tidied later; what is due still runs.
            with contextlib.suppress(OSError, ValueError):
                cache.drop_missing(kept)
        now = self.clock()
        queued = 0
        for item in items:
            found = _runnable(board.store, board.key, item)
            if not isinstance(found, tuple):
                continue
            source, advisor = found
            every_s = interval_s(source)
            job = (board.project.project_id, board.key, item.id)
            entry = current_entry(entries, item.id, source)
            with self._changed:
                last = self._attempts.get(job)
            # A blocked result this room has not tried itself is due at once: what refused it
            # may be mended by now, as by installing the sandbox and starting the room again.
            untried = not (last and last.of(source, advisor))
            blocked = entry is not None and entry.status == "blocked"
            if not (blocked and untried) and next_due(entry, source, now, every_s) > now:
                continue
            with self._changed:
                if job in self._pending or self._stopped.is_set():
                    continue
                last = self._attempts.get(job)
                wait = timedelta(seconds=every_s)
                # A time ahead of the clock means the clock went back: do not wait for it.
                if last and last.of(source, advisor) and last.at <= now < last.at + wait:
                    continue
                self._pending[job] = False
                self._mark(job, source)
                self._queue.append(job)
                self._changed.notify_all()
            queued += 1
        return queued

    def request(self, project_id: str, key: str, item_id: str) -> bool:
        """A refresh by hand: whether there is such a data sticker. It does not ask if due."""
        board = self._board(project_id, key)
        item = board.item(item_id) if board else None
        if board is None or item is None or item.source is None:
            return False
        found = _runnable(board.store, board.key, item)
        if found is None:
            return False
        if isinstance(found, dict):  # nothing to run: answer the page with why
            self._send(board, item_id, _view("blocked", reason=found))
            return True
        job = (project_id, key, item_id)
        with self._changed:
            self._mark(job, found[0])
            if job not in self._pending:
                self._queue.appendleft(job)
            elif job in self._queue:
                self._queue.remove(job)
                self._queue.appendleft(job)
            else:  # it is running, maybe on what was there before the press
                self._again.add(job)
            self._pending[job] = True
            self._changed.notify_all()
        return True

    # ── access ────────────────────────────────────────────────────────────

    def lookup(
        self, project_id: str, key: str, item_id: str
    ) -> tuple[BoardItem, Source, Subject] | dict[str, str] | None:
        """A data sticker with whom it runs for, why it cannot run, or `None` for no such one."""
        board = self._board(project_id, key)
        item = board.item(item_id) if board else None
        if board is None or item is None:
            return None
        found = _runnable(board.store, key, item)
        if not isinstance(found, tuple):
            return found
        return item, found[0], _subject(board, found[1])

    def script_file(self, project_id: str, key: str, item_id: str) -> str | None:
        """The script an item names, even where the item cannot run it."""
        board = self._board(project_id, key)
        item = board.item(item_id) if board else None
        raw = item.source if item else None
        if not isinstance(raw, dict) or raw.get("type") != "script":
            return None
        return raw["file"] if isinstance(raw.get("file"), str) else None

    def access_changed(self, project_id: str, file: str, *, withdrawn: bool) -> None:
        """Run every sticker of this script again. After a withdrawal each says at once that it
        is blocked, before a worker is free to find that out."""
        project = next((p for p in self.projects() if p.project_id == project_id), None)
        for board in self._boards(project) if project else []:
            try:
                items = board.items()
            except (OSError, ValueError):
                continue  # a damaged board: the page says so itself
            for item in items:
                found = _runnable(board.store, board.key, item)
                if not isinstance(found, tuple):
                    continue
                source, advisor = found
                if not (isinstance(source, ScriptSource) and _asks(source)) or source.file != file:
                    continue
                if withdrawn:
                    self._block(board, item, source, advisor)
                self.request(project_id, board.key, item.id)

    def _block(self, board: _Board, item: BoardItem, source: Source, advisor: str) -> None:
        cache = LiveCache(board.store, board.key)
        # A cache that cannot be written now: the run that follows says so.
        with contextlib.suppress(OSError, ValueError):
            cache.bad(item.id, source, "blocked", "needs_grant", _WITHDRAWN, self.clock())
        job = (board.project.project_id, board.key, item.id)
        with self._changed:
            self._attempts.pop(job, None)
        self._send(board, item.id, self._view_of(job, source, advisor, cache.load()))

    def _board(self, project_id: str, key: str) -> _Board | None:
        project = next((p for p in self.projects() if p.project_id == project_id), None)
        if project is None:
            return None
        root = Path(project.data_root)
        store = ProjectBoardStore(root, project_id) if key == project_id else BoardStore(root)
        return _Board(project, store, key)

    # ── doing it ──────────────────────────────────────────────────────────

    def _tick_forever(self) -> None:
        while not self._stopped.wait(self.tick_s):
            try:
                self.tick()
            except Exception:
                _log.exception("data stickers: a tick failed")

    def _mark(self, job: _Job, source: Source) -> None:
        (self._heavy.add if _is_heavy(source) else self._heavy.discard)(job)

    def _next(self) -> _Job | None:
        """The first queued job that may start now."""
        busy = self._heavy if self._heavy_running else set()
        return next((job for job in self._queue if job not in busy), None)

    def _work(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._next() is not None or self._stopped.is_set())
                job = self._next()
                if self._stopped.is_set() or job is None:
                    return
                self._queue.remove(job)
                heavy = job in self._heavy
                self._heavy_running = self._heavy_running or heavy
            try:
                self._run_job(job)
            except Exception:
                _log.exception("data stickers: running %s", job)
            finally:
                with self._changed:
                    if heavy:
                        self._heavy_running = False
                    if job in self._again and not self._stopped.is_set():
                        self._queue.appendleft(job)
                    else:
                        self._pending.pop(job, None)
                    self._again.discard(job)
                    self._changed.notify_all()

    def _run_job(self, job: _Job) -> None:
        """Run the item as the board has it now; it may have waited long in the queue."""
        project_id, key, item_id = job
        with self._changed:
            by_hand = self._pending.get(job, False)
        if not by_hand and not self.watcher.subscriber_count():
            return
        board = self._board(project_id, key)
        item = board.item(item_id) if board else None
        if board is None or item is None:
            return
        found = _runnable(board.store, key, item)
        if not isinstance(found, tuple):
            return
        source, advisor = found

        now = self.clock()
        attempt = _Attempt(source_key(source), advisor, now)
        with self._changed:
            last = self._attempts.get(job)
            if last and last.of(source, advisor):
                attempt.unstored = last.unstored  # shown until this run says otherwise
            self._attempts[job] = attempt

        # A grant given or taken back during the run makes its result nobody's.
        book, file = GrantBook(), source.file if isinstance(source, ScriptSource) and _asks(source) else ""
        root = board.project.data_root
        had = book.last(project_id, root, file) if file else None

        def still_there() -> bool:
            if self._stopped.is_set() or (had and book.last(project_id, root, file) != had):
                return False
            try:
                current = board.item(item_id)
            except (OSError, ValueError):
                return False
            return current is not None and (current.source, current.by) == (item.source, item.by)

        subject = _subject(board, advisor)
        entry = self.run(board.store, key, item, subject, now, still_there=still_there)
        if self._stopped.is_set() or entry.reason_code == "discarded":
            return
        with self._changed:
            attempt.unstored = entry if entry.reason_code in _UNSTORED else None
        entries = LiveCache(board.store, key).load()
        self._send(board, item_id, self._view_of(job, source, advisor, entries))

    def _send(self, board: _Board, item_id: str, live: dict[str, Any]) -> None:
        self.watcher.broadcast(
            "data_updated",
            project_id=board.project.project_id,
            board=board.key,
            item_id=item_id,
            live=live,
        )

    # ── what the page is told ─────────────────────────────────────────────

    def live_views(
        self, project_id: str, store: BoardStore, key: str, items: Sequence[BoardItem]
    ) -> dict[str, dict[str, Any]]:
        """`item_id -> LiveView` for the items of one board that have a source."""
        sources = [it for it in items if it.source is not None]
        entries = LiveCache(store, key).load() if sources else {}
        views: dict[str, dict[str, Any]] = {}
        for item in sources:
            found = _runnable(store, key, item)
            if isinstance(found, tuple):
                views[item.id] = self._view_of((project_id, key, item.id), *found, entries)
            elif found is not None:
                views[item.id] = _view("blocked", reason=found)
        return views

    def _view_of(
        self, job: _Job, source: Source, advisor: str, entries: dict[str, LiveEntry]
    ) -> dict[str, Any]:
        entry = current_entry(entries, job[2], source)
        every_s = interval_s(source)
        with self._changed:
            last = self._attempts.get(job)
            lost = last.unstored if last and last.of(source, advisor) else None
        if lost and (entry is None or entry.tried_at <= lost.tried_at):
            # The last good result still stands; only the newest run is missing from the cache.
            view = _view(lost.status, entry, every_s, _reason(lost))
            return {**view, "tried_at": lost.tried_at}
        if entry is None:
            return _view("pending", every_s=every_s)
        return _view(entry.status, entry, every_s, _reason(entry))


def _reason(entry: LiveEntry) -> dict[str, str] | None:
    if entry.status == "ok":
        return None
    reason = {"code": entry.reason_code, "detail": entry.reason}
    if entry.reason_code in _NEEDS_SRT:
        reason["install"] = INSTALL
    return reason

"""engine/room_server/watcher.py — per-file mtime SSE change watcher."""
from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Any

from enginelib.board.registry import RoomRegistry


def _scan_files(registry: RoomRegistry, *, project_only: Path | None = None) -> dict[str, tuple[int, int]]:
    snapshot: dict[str, tuple[int, int]] = {}

    def record(p: Path) -> None:
        try:
            st = p.stat()
        except OSError:
            return
        snapshot[str(p)] = (st.st_mtime_ns, st.st_size)

    record(registry.path)
    roots: list[Path] = []
    if project_only is not None:
        roots.append(project_only)
    else:
        for proj in registry.list_projects():
            roots.append(Path(proj.data_root))

    for root in roots:
        boards_dir = root / "agent-memory" / "advisors" / "boards"
        if boards_dir.is_dir():
            # Not `*.viewer.json`: a viewed mark must not trigger the reload that sets it again.
            for pat in ("*.json", "project/*.json", ".runtime/*.session.json"):
                for p in boards_dir.glob(pat):
                    record(p)
        skills_dir = root / ".claude" / "skills"
        if skills_dir.is_dir():
            for pat in (
                "*/memory/avatar.yaml",
                "*/memory/avatar-layers/*.svg",
                "*/memory/personality.md",
            ):
                for p in skills_dir.glob(pat):
                    record(p)
    return snapshot


class FileChangeWatcher:
    """Background polling thread emitting SSE invalidations on per-file mtime/size changes."""

    def __init__(
        self,
        registry: RoomRegistry,
        *,
        project_only: Path | None = None,
        interval_s: float = 0.5,
    ) -> None:
        self.registry = registry
        self.project_only = project_only
        self.interval_s = interval_s
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue[dict[str, Any]]] = []
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_snapshot = _scan_files(registry, project_only=project_only)
        self._seq = 0

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=32)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def broadcast(self, event: str, **payload: Any) -> None:
        """Send one event to every open page. Safe to call from any thread."""
        with self._lock:  # held over the puts, so the ids arrive in order
            self._seq += 1
            message = {"id": str(self._seq), "event": event, **payload}
            for q in self._subscribers:
                try:
                    q.put_nowait(message)
                except queue.Full:
                    pass

    def poll_once(self) -> list[str]:
        current = _scan_files(self.registry, project_only=self.project_only)
        changed = sorted(
            {
                p
                for p in set(current) | set(self._last_snapshot)
                if current.get(p) != self._last_snapshot.get(p)
            }
        )
        self._last_snapshot = current
        if changed:
            reg_changed = any(p == str(self.registry.path) for p in changed)
            board_changed = any(p != str(self.registry.path) for p in changed)
            if reg_changed:
                self.broadcast("registry_updated", paths=changed)
            if board_changed:
                self.broadcast("board_updated", paths=changed)
        return changed

    def _run(self) -> None:
        while not self._stop_event.wait(self.interval_s):
            self.poll_once()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="conclave-room-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

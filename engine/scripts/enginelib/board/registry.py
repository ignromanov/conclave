"""enginelib.board.registry — global multi-team room registry with stable project_id."""
from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from enginelib.board.code_root import why_not
from enginelib.board.duration import format_iso, parse_iso, utc_now
from enginelib.board.files import BoardDamagedError, atomic_write_json, read_model
from enginelib.board.state import DEFAULT_OFFLINE_AFTER_SECONDS
from enginelib.lock import lock_path_for, with_lock


class ProjectMeta(BaseModel):
    """Persisted in `<data_root>/agent-memory/advisors/boards/.project.json`."""

    model_config = ConfigDict(extra="allow")

    schema_version: int = 1
    project_id: str
    room_visible: bool = True


class ProjectEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    project_id: str
    name: str
    data_root: str
    code_root: str | None = None
    registered_at: str
    last_seen_at: str


class SessionEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    project_id: str
    advisor: str
    session_id: str
    status: Literal["active", "closed"] = "active"
    auto_state: str = "working"
    started_at: str
    last_heartbeat_at: str
    closed_at: str | None = None


class RegistryData(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: int = 1
    projects: list[ProjectEntry] = Field(default_factory=list)
    sessions: list[SessionEntry] = Field(default_factory=list)


def room_home() -> Path:
    """Return global room registry directory (`CONCLAVE_ROOM_HOME` or `~/.conclave/room`)."""
    env = os.environ.get("CONCLAVE_ROOM_HOME", "").strip()
    if env:
        return Path(env)
    return Path.home() / ".conclave" / "room"


def transcripts_home() -> Path:
    """Where Claude Code keeps one `<project>/<session id>.jsonl` per session."""
    env = os.environ.get("CLAUDE_CONFIG_DIR", "").strip()
    return (Path(env) if env else Path.home() / ".claude") / "projects"


def project_id_for(data_root: Path) -> str:
    digest = hashlib.sha256(str(data_root.resolve()).encode("utf-8")).hexdigest()[:8]
    return f"prj_{digest}"


def project_meta_path(data_root: Path) -> Path:
    return Path(data_root) / "agent-memory" / "advisors" / "boards" / ".project.json"


def _read_project_name(data_root: Path) -> str:
    roster = data_root / "roster.yaml"
    if roster.is_file():
        try:
            raw = yaml.safe_load(roster.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                proj = raw.get("project")
                if isinstance(proj, dict) and proj.get("name"):
                    return str(proj["name"])
        except (OSError, yaml.YAMLError):
            pass
    parent = data_root.resolve().parent
    return parent.name if data_root.name == ".conclave" else data_root.resolve().name


def judge_code_root(
    data_root: Path, recorded: str | None = None, projects: Sequence[ProjectEntry] | None = None
) -> tuple[Path | None, str]:
    """The code folder of a project and, when the one at hand is not taken, why.

    It is the recorded folder, else the parent of a DATA folder named `.conclave`, else unknown:
    the parent of any other folder may hold other projects. A recorded folder that is gone, as a
    deleted git worktree, counts as not recorded. Either is judged at every use
    (`enginelib.board.code_root`) against `projects`, by default all the room knows."""
    if recorded and Path(recorded).is_dir():
        code = Path(recorded)
    elif data_root.name == ".conclave":
        code = data_root.parent
    else:
        return None, ""
    if projects is None:
        try:
            projects = RoomRegistry().all_projects()
        except (BoardDamagedError, OSError):
            return None, "the code folder cannot be checked: the room's registry cannot be read"
    why = why_not(data_root, code, projects)
    return (None, f"the code folder {code} is not used: {why}") if why else (code, "")


def code_root_of(
    data_root: Path, recorded: str | None = None, projects: Sequence[ProjectEntry] | None = None
) -> Path | None:
    return judge_code_root(data_root, recorded, projects)[0]


def _code_to_record(
    data_root: Path, said: Iterable[str | None], projects: Sequence[ProjectEntry]
) -> str | None:
    """The first of the named folders that is taken, else what counts with nothing named."""
    for folder in said:
        if folder and Path(folder).is_dir() and code_root_of(data_root, folder, projects):
            return folder
    found = code_root_of(data_root, None, projects)
    return str(found) if found else None


def ensure_project_meta(data_root: Path) -> ProjectMeta:
    """Return or create a stable `project_id` inside DATA so moving folders keeps team identity."""
    resolved = Path(data_root).resolve()
    mpath = project_meta_path(resolved)
    with with_lock(lock_path_for(mpath)):
        existing = read_model(mpath, ProjectMeta)
        if existing is not None:
            return existing
        meta = ProjectMeta(project_id=project_id_for(resolved), room_visible=True)
        atomic_write_json(mpath, meta.model_dump(mode="json"))
        return meta


def read_project_meta(data_root: Path) -> ProjectMeta | None:
    try:
        return read_model(project_meta_path(data_root), ProjectMeta)
    except BoardDamagedError:
        return None


def _validate_conclave_data_root(data_root: Path) -> Path:
    resolved = Path(data_root).resolve()
    if not resolved.is_dir():
        raise ValueError(f"project DATA directory does not exist: {resolved}")
    if not (resolved / "roster.yaml").is_file():
        raise ValueError(
            f"not a Conclave DATA directory (missing roster.yaml): {resolved}"
        )
    return resolved


class RoomRegistry:
    """Locked JSON registry of connected Conclave projects (`1 project = 1 team`) and sessions."""

    def __init__(self, home: Path | None = None, *, transcripts: Path | None = None) -> None:
        self.home = Path(home) if home is not None else room_home()
        self.path = self.home / "registry.json"
        self.transcripts = Path(transcripts) if transcripts is not None else transcripts_home()

    def _load_unlocked(self) -> RegistryData:
        """For writers: raises on a damaged registry instead of starting an empty one over it."""
        return read_model(self.path, RegistryData) or RegistryData()

    def _save_unlocked(self, data: RegistryData) -> None:
        atomic_write_json(self.path, data.model_dump(mode="json"))

    def all_projects(self) -> list[ProjectEntry]:
        """For a caller that must not take a registry it cannot read for an empty one: raises
        `BoardDamagedError` or `OSError`. A registry that was never written holds no project."""
        return self._load_unlocked().projects

    def load(self) -> RegistryData:
        """For readers: a damaged registry reads as empty, and an open session is as fresh as its
        transcript.

        Only a few `engine` commands write a heartbeat, and an advisor can work for hours without
        any of them. The transcript grows with every message, so its mtime is the signal that is
        always there. It is read, never copied into the registry.
        """
        try:
            data = self._load_unlocked()
        except BoardDamagedError:
            return RegistryData()
        for sess in data.sessions:
            if sess.status == "active":
                seen = self._transcript_seen_at(sess.session_id)
                if seen is not None and seen > parse_iso(sess.last_heartbeat_at):
                    sess.last_heartbeat_at = format_iso(seen)
        return data

    def _transcript_seen_at(self, session_id: str) -> datetime | None:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id):
            return None  # it becomes part of a glob
        times: list[float] = []
        for path in self.transcripts.glob(f"*/{session_id}.jsonl"):
            try:
                times.append(path.stat().st_mtime)
            except OSError:
                continue
        return datetime.fromtimestamp(max(times), UTC) if times else None

    def list_projects(self) -> list[ProjectEntry]:
        return self.load().projects

    def active_sessions(
        self, project_id: str, advisor: str, *, now: datetime | None = None
    ) -> set[str]:
        """Ids of this advisor's sessions that are open and still giving a heartbeat."""
        ts = now or utc_now()
        return {
            s.session_id
            for s in self.load().sessions
            if s.project_id == project_id
            and s.advisor == advisor
            and s.status == "active"
            and (ts - parse_iso(s.last_heartbeat_at)).total_seconds()
            < DEFAULT_OFFLINE_AFTER_SECONDS
        }

    def register_project(
        self,
        data_root: Path,
        *,
        code_root: Path | None = None,
        name: str | None = None,
        now: datetime | None = None,
    ) -> ProjectEntry:
        resolved = _validate_conclave_data_root(data_root)
        meta = ensure_project_meta(resolved)
        if not meta.room_visible:
            raise ValueError(
                f"project {meta.project_id} opted out of the room (room_visible: false)"
            )
        ts = format_iso(now or utc_now())
        display_name = name or _read_project_name(resolved)
        given = str(code_root.resolve()) if code_root is not None else None

        with with_lock(lock_path_for(self.path)):
            data = self._load_unlocked()
            for idx, entry in enumerate(data.projects):
                if entry.project_id == meta.project_id or entry.data_root == str(resolved):
                    # A caller that knows no code root keeps the one recorded for this folder.
                    known = entry.code_root if entry.data_root == str(resolved) else None
                    others = [p for p in data.projects if p is not entry]
                    code_str = _code_to_record(resolved, (given, known), others)
                    updated = entry.model_copy(
                        update={
                            "project_id": meta.project_id,
                            "name": display_name,
                            "data_root": str(resolved),
                            "code_root": code_str,
                            "last_seen_at": ts,
                        }
                    )
                    data.projects[idx] = updated
                    self._save_unlocked(data)
                    return updated

            code_str = _code_to_record(resolved, (given,), data.projects)
            new_entry = ProjectEntry(
                project_id=meta.project_id,
                name=display_name,
                data_root=str(resolved),
                code_root=code_str,
                registered_at=ts,
                last_seen_at=ts,
            )
            data.projects.append(new_entry)
            self._save_unlocked(data)
            return new_entry

    def relink_project(
        self,
        project_id: str,
        new_data_root: Path,
        *,
        code_root: Path | None = None,
        now: datetime | None = None,
    ) -> ProjectEntry:
        resolved = _validate_conclave_data_root(new_data_root)
        ts = format_iso(now or utc_now())
        given = str(code_root.resolve()) if code_root is not None else None
        with with_lock(lock_path_for(self.path)):
            data = self._load_unlocked()
            others = [p for p in data.projects if p.project_id != project_id]
            code_str = _code_to_record(resolved, (given,), others)
            for idx, entry in enumerate(data.projects):
                if entry.project_id == project_id:
                    updated = entry.model_copy(
                        update={
                            "data_root": str(resolved),
                            "code_root": code_str,
                            "last_seen_at": ts,
                        }
                    )
                    data.projects[idx] = updated
                    self._save_unlocked(data)
                    return updated
        raise KeyError(f"project not found: {project_id}")

    def unregister_project(self, project_id: str) -> bool:
        with with_lock(lock_path_for(self.path)):
            data = self._load_unlocked()
            before = len(data.projects)
            data.projects = [p for p in data.projects if p.project_id != project_id]
            if len(data.projects) == before:
                return False
            data.sessions = [s for s in data.sessions if s.project_id != project_id]
            self._save_unlocked(data)
            return True

    def record_session(
        self,
        project_id: str,
        advisor: str,
        session_id: str,
        *,
        auto_state: str = "working",
        status: Literal["active", "closed"] = "active",
        now: datetime | None = None,
    ) -> SessionEntry:
        ts = format_iso(now or utc_now())
        sid = session_id or "default"
        with with_lock(lock_path_for(self.path)):
            data = self._load_unlocked()
            for idx, entry in enumerate(data.sessions):
                if (
                    entry.project_id == project_id
                    and entry.advisor == advisor
                    and entry.session_id == sid
                ):
                    updated = entry.model_copy(
                        update={
                            "status": status,
                            "auto_state": auto_state,
                            "last_heartbeat_at": ts,
                            "closed_at": ts if status == "closed" else None,
                        }
                    )
                    data.sessions[idx] = updated
                    self._save_unlocked(data)
                    return updated

            new_sess = SessionEntry(
                project_id=project_id,
                advisor=advisor,
                session_id=sid,
                status=status,
                auto_state=auto_state,
                started_at=ts,
                last_heartbeat_at=ts,
                closed_at=ts if status == "closed" else None,
            )
            data.sessions.append(new_sess)
            self._save_unlocked(data)
            return new_sess

    def refresh_heartbeat(
        self,
        project_id: str,
        advisor: str,
        session_id: str,
        *,
        adopt: bool = False,
        now: datetime | None = None,
    ) -> SessionEntry | None:
        """Mark an open session as alive. With `adopt`, a session of a connected project that the
        registry has never seen (it began before the room did) is entered; a closed one stays
        closed."""
        ts = format_iso(now or utc_now())
        sid = session_id or "default"
        with with_lock(lock_path_for(self.path)):
            data = self._load_unlocked()
            for idx, entry in enumerate(data.sessions):
                if (
                    entry.project_id == project_id
                    and entry.advisor == advisor
                    and entry.session_id == sid
                ):
                    if entry.status != "active":
                        return None
                    updated = entry.model_copy(update={"last_heartbeat_at": ts})
                    data.sessions[idx] = updated
                    self._save_unlocked(data)
                    return updated
            if not adopt or all(p.project_id != project_id for p in data.projects):
                return None
            adopted = SessionEntry(
                project_id=project_id,
                advisor=advisor,
                session_id=sid,
                started_at=ts,
                last_heartbeat_at=ts,
            )
            data.sessions.append(adopted)
            self._save_unlocked(data)
            return adopted

    def close_session(
        self,
        project_id: str,
        advisor: str,
        session_id: str,
        *,
        auto_state: str = "done",
        now: datetime | None = None,
    ) -> SessionEntry | None:
        ts = format_iso(now or utc_now())
        sid = session_id or "default"
        with with_lock(lock_path_for(self.path)):
            data = self._load_unlocked()
            for idx, entry in enumerate(data.sessions):
                if (
                    entry.project_id == project_id
                    and entry.advisor == advisor
                    and entry.session_id == sid
                ):
                    updated = entry.model_copy(
                        update={
                            "status": "closed",
                            "auto_state": auto_state,
                            "last_heartbeat_at": ts,
                            "closed_at": ts,
                        }
                    )
                    data.sessions[idx] = updated
                    self._save_unlocked(data)
                    return updated
        return None

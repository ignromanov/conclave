"""enginelib.board.project_store — the board a project's advisors share."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from enginelib.board.duration import format_iso, parse_iso, utc_now
from enginelib.board.files import TerritoryError, atomic_write_json, read_model, validated
from enginelib.board.layout import PROJECT_FLOOR, PROJECT_SPEECH_TOP
from enginelib.board.models import (
    BoardComment,
    BoardFile,
    BoardItem,
    LayoutRect,
    Placement,
    ProjectBoard,
    ProjectSummary,
)
from enginelib.board.registry import ensure_project_meta
from enginelib.board.store import BoardStore, refuse_secrets
from enginelib.board.validators import validate_advisor_slug

_PROJECT_ID_RE = re.compile(r"[A-Za-z0-9_-]+")


class ProjectBoardStore(BoardStore):
    """The same item logic as a personal board, with the project id as the board's name.

    Everyone hangs, and each changes only what they hung.
    """

    floor = PROJECT_FLOOR
    auto_floor = PROJECT_SPEECH_TOP

    def __init__(self, data_root: Path, project_id: str | None = None) -> None:
        super().__init__(data_root)
        self.project_id = project_id or ensure_project_meta(self.data_root).project_id

    def _key(self, raw: str) -> str:
        if not _PROJECT_ID_RE.fullmatch(raw or ""):
            raise ValueError(f"invalid project id {raw!r}")
        return raw

    def _runtime_stem(self, key: str) -> str:
        return f"project.{key}"  # an advisor slug has no dot, so the two never meet

    def durable_path(self, advisor: str) -> Path:
        return self.boards_dir / "project" / f"{self._key(advisor)}.json"

    def _read_durable(self, key: str) -> ProjectBoard | None:
        return read_model(self.durable_path(key), ProjectBoard)

    def _new_board(self, key: str, **fields: Any) -> BoardFile:
        return validated(ProjectBoard, {**fields, "project_id": key})

    def _default_author(self, key: str) -> str:
        return "unknown"

    def _obstacles(self, board: BoardFile) -> list[LayoutRect]:
        return [LayoutRect(x=40, y=48, w=410, h=540, z=0)]  # name and summary

    def _check_board_right(self, key: str, by: str | None, actor: str) -> str:
        if actor == "user":
            return "user"
        if not by:
            raise ValueError("a shared board records who wrote: pass --as <your id>")
        return validate_advisor_slug(by)

    def _check_item_right(self, key: str, item: BoardItem, by: str | None, actor: str) -> None:
        super()._check_item_right(key, item, by, actor)
        if actor != "user" and item.by != by:
            raise TerritoryError(f"{item.by} hung this — answer it with `engine board comment`")

    def pin_item(
        self, advisor: str, item: BoardItem, **kwargs: Any
    ) -> tuple[BoardItem, list[str]]:
        if item.hidden_from_peers:
            raise ValueError("the shared board has no hidden notes; pin it on your own board")
        return super().pin_item(advisor, item, **kwargs)

    def edit_item(
        self, advisor: str, item_id: str, patch: dict[str, Any], **kwargs: Any
    ) -> BoardItem:
        if patch.get("hidden_from_peers"):
            raise ValueError("the shared board has no hidden notes; pin it on your own board")
        return super().edit_item(advisor, item_id, patch, **kwargs)

    def place(
        self, advisor: str, target: str, patch: dict[str, Any], **kwargs: Any
    ) -> tuple[LayoutRect | Placement, list[str]]:
        if target in ("figure", "speech"):
            raise ValueError(f"the shared board has no {target} of its own")
        return super().place(advisor, target, patch, **kwargs)

    def summary(self) -> ProjectSummary:
        board = self._read_durable(self.project_id)
        return board.summary if board else ProjectSummary()

    def set_summary(self, *, by: str, body: str, now: datetime | None = None) -> ProjectSummary:
        text = body.strip()
        refuse_secrets(text)
        key = self.project_id
        ts = now or utc_now()
        with self._lock(key):
            author = self._check_board_right(key, by, "agent")
            board = self._read_durable(key) or ProjectBoard(project_id=key)
            summary = validated(
                ProjectSummary,
                {
                    **board.summary.model_dump(),
                    "body": text,
                    "by": author,
                    "updated_at": format_iso(ts),
                },
            )
            self._log(
                key, "summary", ts, "agent",
                before=board.summary.model_dump(mode="json"),
                details=summary.model_dump(mode="json"),
            )
            board.summary = summary
            atomic_write_json(self.durable_path(key), board.model_dump(mode="json"))
            return summary


def new_comments(data_root: Path, advisor: str) -> list[tuple[BoardItem, BoardComment]]:
    """Comments by others since `board read --self`: on the advisor's board, and under what it
    hung on the project board."""
    own = BoardStore(data_root)
    session = own._read_session(own._key(advisor), utc_now())
    seen = parse_iso(session.comments_seen_at) if session.comments_seen_at else None
    project = ProjectBoardStore(data_root)
    items = own.list_items(advisor) + [
        it for it in project.list_items(project.project_id) if it.by == advisor
    ]
    return [
        (it, c)
        for it in items
        for c in it.comments
        if c.by != advisor and (seen is None or parse_iso(c.created_at) > seen)
    ]

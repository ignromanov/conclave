"""enginelib.board.store — board persistence: git-tracked file plus `.runtime/` session file.

Three rules hold for every verb here:

* a file that exists but cannot be read is never written over (`BoardDamagedError`);
* a record leaving a file is written to its next home, or to the event log, first;
* a changed record is validated as a whole before it reaches disk.
"""
from __future__ import annotations

import json
import secrets
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from enginelib.board.duration import format_iso, parse_iso, utc_now
from enginelib.board.files import (
    BoardDamagedError,
    TerritoryError,
    atomic_write_json,
    atomic_write_text,
    read_model,
    validated,
)
from enginelib.board.layout import (
    MIN_SIDE,
    SCENE_H,
    SCENE_W,
    auto_place,
    check_in_frame,
    drawing_height,
    natural_size,
    overlap_area,
)
from enginelib.board.live import plain_text, read_source
from enginelib.board.models import (
    DEFAULT_SESSION_TTL_HOURS,
    MAX_ABOUT_CHARS,
    REACTIONS,
    AvatarRef,
    BoardComment,
    BoardEvent,
    BoardFile,
    BoardItem,
    BoardReaction,
    BoardTheme,
    ChecklistEntry,
    DurableBoard,
    LayoutRect,
    MergedBoardView,
    Placement,
    SessionBoard,
    SessionState,
    SurfaceKind,
    ViewerState,
)
from enginelib.board.motion import motion_errors
from enginelib.board.state import HOLD_STATES
from enginelib.board.validators import (
    check_no_secrets,
    validate_advisor_slug,
    validate_sketch_svg,
)
from enginelib.lock import lock_path_for, with_lock

MAX_PERMANENT_AGENT_ITEMS = 5
MAX_SESSION_AGENT_ITEMS = 7
#: Data stickers (spec 126) have their own soft limit and do not count toward the notes'.
MAX_DATA_STICKERS = 8
MIN_FIGURE_W, MAX_FIGURE_W = 220.0, 440.0

_EDITABLE = frozenset(
    {"title", "body", "checklist", "color", "tags", "hidden_from_peers", "expires_at"}
)
_THEME_FIELDS = frozenset(
    {"surface", "tint", "frame", "fastener", "lettering", "accent", "motto", "backdrop_svg"}
)
_SCRUBBED: dict[str, Any] = {"title": "[purged]", "body": "[purged]", "checklist": None, "tags": [], "comments": [], "source": None}


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def _precise_now(now: datetime | None) -> str:
    """Comment times keep microseconds: "seen" and "written" can fall in one second."""
    return (now or datetime.now(UTC)).astimezone(UTC).isoformat().replace("+00:00", "Z")


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _kept_about(raw: str) -> str:
    """One plain, short line. One that holds a secret is left out, and the comment still goes."""
    text = plain_text(raw.encode("utf-8", "replace").decode("utf-8"))
    return "" if check_no_secrets(text) else cut(text, MAX_ABOUT_CHARS)


def refuse_secrets(*texts: str) -> None:
    hits = check_no_secrets("\n".join(t for t in texts if t))
    if hits:
        raise ValueError(
            f"refused: possible secret detected ({', '.join(hits)}) — "
            "never post keys, tokens, or credentials to a board"
        )


def _strings(value: Any) -> list[str]:
    """Every string in a raw value, keys included."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = [*value.keys(), *value.values()]
    return [s for part in value for s in _strings(part)] if isinstance(value, list) else []


def _check_item(item: BoardItem) -> None:
    if item.hidden_from_peers and item.scope == "permanent":
        raise ValueError(
            "hidden_from_peers cannot be combined with scope='permanent' "
            "(permanent items are git-tracked; keep it session-scoped or make it public)"
        )
    refuse_secrets(
        item.title,
        item.body,
        *item.tags,
        *(entry.text for entry in item.checklist or []),
        *_strings(item.source),
    )
    read_source(item)
    if item.kind == "sketch_svg":
        svg_errors = validate_sketch_svg(item.body)
        if svg_errors:
            raise ValueError("invalid sketch_svg: " + "; ".join(svg_errors))


def _is_expired(item: BoardItem, now: datetime) -> bool:
    if item.scope != "session" or not item.expires_at:
        return False
    try:
        return parse_iso(item.expires_at) <= now
    except ValueError:
        return False


@dataclass(frozen=True)
class PurgeResult:
    warnings: list[str]


@dataclass
class _Boards:
    """Both files of one board, read under its lock."""

    board: BoardFile
    session: SessionBoard
    board_exists: bool
    dirty_board: bool = False
    dirty_session: bool = False
    places: dict[str, LayoutRect] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # A promote or demote that failed half way leaves the item in both files. The tracked
        # copy wins, and the leftover goes with the next write.
        tracked = {it.id for it in self.board.items}
        kept = [it for it in self.session.items if it.id not in tracked]
        if len(kept) != len(self.session.items):
            self.session.items = kept
            self.dirty_session = True
        self.places = {**self.session.positions, **self.board.positions}

    def home(self, scope: str) -> BoardFile | SessionBoard:
        return self.board if scope == "permanent" else self.session

    def mark(self, scope: str) -> None:
        if scope == "permanent":
            self.dirty_board = True
        else:
            self.dirty_session = True

    def find(self, item_id: str) -> BoardItem | None:
        return next(
            (it for it in [*self.board.items, *self.session.items] if it.id == item_id), None
        )

    def put(self, item: BoardItem, rect: LayoutRect | None) -> None:
        home = self.home(item.scope)
        for i, it in enumerate(home.items):
            if it.id == item.id:
                home.items[i] = item
                break
        else:
            home.items.append(item)
        if rect is not None:
            home.positions[item.id] = rect
        self.mark(item.scope)

    def drop(self, item: BoardItem) -> None:
        home = self.home(item.scope)
        home.items = [it for it in home.items if it.id != item.id]
        home.positions.pop(item.id, None)
        self.mark(item.scope)


class BoardStore:
    """Storage for one kind of board: the advisors' personal boards."""

    #: Notes may not hang below `floor`; a free spot is looked for above `auto_floor`.
    floor: float = SCENE_H
    auto_floor: float = SCENE_H

    def __init__(self, data_root: Path) -> None:
        self.data_root = Path(data_root)
        self.boards_dir = self.data_root / "agent-memory" / "advisors" / "boards"
        self.runtime_dir = self.boards_dir / ".runtime"

    # ── what differs between a personal and a project board ───────────────

    def _key(self, raw: str) -> str:
        return validate_advisor_slug(raw)

    def _runtime_stem(self, key: str) -> str:
        return key

    def durable_path(self, advisor: str) -> Path:
        return self.boards_dir / f"{self._key(advisor)}.json"

    def _read_durable(self, key: str) -> BoardFile | None:
        return read_model(self.durable_path(key), DurableBoard)

    def _new_board(self, key: str, **fields: Any) -> BoardFile:
        return validated(DurableBoard, {"advisor": key, **fields})

    def _default_author(self, key: str) -> str:
        return key

    def _obstacles(self, board: BoardFile) -> list[LayoutRect]:
        fig, say = board.theme.figure, board.theme.speech
        top = max(20.0, fig.y - 196)  # the name plate hangs above the figure
        return [
            LayoutRect(x=fig.x, y=top, w=max(fig.w, 424), h=fig.y + fig.w * 1.5 - top, z=0),
            LayoutRect(x=say.x, y=say.y, w=say.w, h=170, z=0),
        ]

    def _check_board_right(self, key: str, by: str | None, actor: str) -> str:
        """Who may hang things and set the look. Returns the author to record."""
        if actor == "user":
            return "user"
        if by is not None and by != key:
            raise TerritoryError(
                f"{by} cannot change the board of {key} — leave a comment there instead"
            )
        return key

    def _check_item_right(self, key: str, item: BoardItem, by: str | None, actor: str) -> None:
        if actor == "user":
            if item.author != "user":
                raise TerritoryError("the operator changes only their own notes")
            return
        self._check_board_right(key, by, actor)
        if item.author == "user":
            raise TerritoryError(
                "this is the operator's note — answer it with `engine board comment`"
            )

    # ── paths ─────────────────────────────────────────────────────────────

    def session_path(self, advisor: str) -> Path:
        return self.runtime_dir / f"{self._runtime_stem(self._key(advisor))}.session.json"

    def viewer_path(self, advisor: str) -> Path:
        return self.runtime_dir / f"{self._runtime_stem(self._key(advisor))}.viewer.json"

    def events_path(self, advisor: str) -> Path:
        return self.runtime_dir / f"{self._runtime_stem(self._key(advisor))}.events.jsonl"

    def ensure_runtime_gitignore(self) -> Path:
        """Create `.runtime/.gitignore` containing `*` so existing repos never commit volatile files."""
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        gi = self.runtime_dir / ".gitignore"
        if not gi.exists():
            atomic_write_text(gi, "*\n")
        return gi

    # ── locked read/write helpers ─────────────────────────────────────────

    def _lock(self, key: str) -> Any:
        return with_lock(lock_path_for(self.durable_path(key)))

    def _read_session(self, key: str, now: datetime) -> SessionBoard:
        return read_model(self.session_path(key), SessionBoard) or SessionBoard(
            advisor=key,
            state=SessionState(current="offline", source="engine", updated_at=format_iso(now)),
        )

    def _load(self, key: str, now: datetime) -> _Boards:
        board = self._read_durable(key)
        pair = _Boards(
            board=board or self._new_board(key),
            session=self._read_session(key, now),
            board_exists=board is not None,
        )
        for it in [*pair.board.items, *pair.session.items]:
            if not it.by:
                it.by = "user" if it.author == "user" else self._default_author(key)
        return pair

    def _save(self, key: str, pair: _Boards, *, first: str = "permanent") -> None:
        """Write what changed, `first` naming the file that must not be the one missing it."""
        order = ("permanent", "session") if first == "permanent" else ("session", "permanent")
        for scope in order:
            if scope == "permanent" and pair.dirty_board:
                atomic_write_json(self.durable_path(key), pair.board.model_dump(mode="json"))
            elif scope == "session" and pair.dirty_session:
                self.ensure_runtime_gitignore()
                atomic_write_json(self.session_path(key), pair.session.model_dump(mode="json"))

    def _log(self, key: str, event: str, now: datetime, actor: str, **fields: Any) -> None:
        self.ensure_runtime_gitignore()
        record = BoardEvent(event=event, ts=format_iso(now), actor=actor, **fields)
        with self.events_path(key).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record.model_dump(mode="json"), ensure_ascii=False) + "\n")

    def _read_events(self, key: str) -> list[BoardEvent]:
        try:
            text = self.events_path(key).read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return []
        events: list[BoardEvent] = []
        for line in text.splitlines():
            try:
                events.append(BoardEvent.model_validate(json.loads(line)))
            except (ValueError, RecursionError):
                continue
        return events

    def _taken(self, pair: _Boards, skip: str = "") -> list[LayoutRect]:
        """Where things hang now. Cards placed before they folded are stored taller than they are."""
        lettering = pair.board.theme.lettering
        out = self._obstacles(pair.board)
        for iid, rect in pair.places.items():
            item = pair.find(iid)
            if iid == skip or item is None:
                continue
            if item.kind != "sketch_svg":
                natural = natural_size(item, lettering=lettering)[1]
                # A sticker's stored height says nothing about its value.
                h = natural if item.source is not None else min(rect.h, natural)
                rect = rect.model_copy(update={"h": h})
            out.append(rect)
        return out

    def _free_spot(self, pair: _Boards, item: BoardItem) -> LayoutRect:
        return auto_place(
            [item],
            self._taken(pair, item.id),
            floor=self.auto_floor,
            lettering=pair.board.theme.lettering,
        )[item.id]

    def _must_find(self, pair: _Boards, item_id: str) -> BoardItem:
        item = pair.find(item_id)
        if item is None:
            raise KeyError(f"item not found: {item_id}")
        return item

    # ── boards ────────────────────────────────────────────────────────────

    def ensure_board(
        self,
        advisor: str,
        *,
        surface: SurfaceKind | None = None,
        accent: str | None = None,
        motto: str = "",
        default_ttl_hours: int = DEFAULT_SESSION_TTL_HOURS,
        project_id: str | None = None,
    ) -> BoardFile:
        key = self._key(advisor)
        self.ensure_runtime_gitignore()
        with self._lock(key):
            existing = self._read_durable(key)
            if existing is not None:
                return existing
            refuse_secrets(motto)
            board = self._new_board(
                key,
                project_id=project_id,
                theme={
                    k: v
                    for k, v in (("surface", surface), ("accent", accent), ("motto", motto))
                    if v
                },
                default_session_ttl_hours=default_ttl_hours,
            )
            atomic_write_json(self.durable_path(key), board.model_dump(mode="json"))
            return board

    def list_boards(self) -> list[str]:
        if not self.boards_dir.is_dir():
            return []
        return sorted(
            p.stem
            for p in self.boards_dir.glob("*.json")
            if p.is_file() and not p.name.startswith(".")
        )

    def set_theme(
        self,
        advisor: str,
        *,
        default_ttl_hours: int | None = None,
        reset: bool = False,
        by: str | None = None,
        actor: str = "agent",
        now: datetime | None = None,
        **fields: Any,
    ) -> BoardFile:
        unknown = set(fields) - _THEME_FIELDS
        if unknown:
            raise ValueError(f"not a theme setting: {', '.join(sorted(unknown))} (see `place`)")
        patch = {k: v for k, v in fields.items() if v is not None}
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            self._check_board_right(key, by, actor)
            pair = self._load(key, ts)
            board = pair.board
            base = BoardTheme() if reset else board.theme
            theme = validated(BoardTheme, {**base.model_dump(), **patch})
            refuse_secrets(theme.motto, theme.backdrop_svg)
            if patch.get("backdrop_svg"):
                errors = validate_sketch_svg(theme.backdrop_svg) or motion_errors(theme.backdrop_svg)
                if errors:
                    raise ValueError("invalid backdrop_svg: " + "; ".join(errors))
            if default_ttl_hours is not None and default_ttl_hours < 1:
                raise ValueError("default_ttl_hours must be >= 1")
            before = {
                "theme": board.theme.model_dump(mode="json"),
                "default_session_ttl_hours": board.default_session_ttl_hours,
            }
            board.theme = theme
            if default_ttl_hours is not None:
                board.default_session_ttl_hours = default_ttl_hours
            pair.dirty_board = True
            self._log(
                key, "theme", ts, actor, before=before,
                details={
                    "by": by or key,
                    "theme": theme.model_dump(mode="json"),
                    "default_session_ttl_hours": board.default_session_ttl_hours,
                },
            )
            self._save(key, pair)
            return board

    # ── items ─────────────────────────────────────────────────────────────

    def list_items(
        self,
        advisor: str,
        *,
        scope: str = "all",
        include_hidden: bool = True,
        now: datetime | None = None,
    ) -> list[BoardItem]:
        view = self.load_merged(advisor, now=now, include_hidden=include_hidden)
        if view.damaged:
            raise ValueError(view.damaged)
        return [it for it in view.items if scope in ("all", it.scope)]

    def pin_item(
        self,
        advisor: str,
        item: BoardItem,
        *,
        by: str | None = None,
        replace_id: str | None = None,
        at: tuple[float, float] | None = None,
        actor: str = "agent",
        now: datetime | None = None,
        max_permanent: int = MAX_PERMANENT_AGENT_ITEMS,
        max_session: int = MAX_SESSION_AGENT_ITEMS,
    ) -> tuple[BoardItem, list[str]]:
        """Hang a new item, or with `replace_id` give an existing one new content and a new term.

        `at` is where its top left corner goes, moved inside the board when it would stick out."""
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            author = self._check_board_right(key, by, actor)
            pair = self._load(key, ts)
            if replace_id:
                current = self._must_find(pair, replace_id)
                self._check_item_right(key, current, by, actor)
                stored = self._replacement(current, item, pair.board, ts)
                _check_item(stored)
                rect = pair.places.get(stored.id) or self._free_spot(pair, stored)
                self._log(
                    key, "user_edit" if actor == "user" else "edit", ts, actor,
                    item_id=stored.id,
                    before=current.model_dump(mode="json"),
                    snapshot=stored.model_dump(mode="json"),
                )
                pair.put(stored, rect)
                self._save(key, pair)
                return stored, []

            stored = validated(
                BoardItem,
                {
                    **item.model_dump(),
                    "id": item.id or _new_id("itm"),
                    "author": "user" if actor == "user" else "agent",
                    "by": author,
                    "created_at": item.created_at or format_iso(ts),
                    "updated_at": format_iso(ts),
                    "expires_at": self._term(item, pair.board, ts),
                    "comments": [],
                    "reactions": [],
                },
            )
            _check_item(stored)
            if pair.find(stored.id):
                raise ValueError(f"item already exists: {stored.id}")
            rect = self._free_spot(pair, stored)
            if at is not None:
                rect.x = max(0.0, min(SCENE_W - rect.w, at[0]))
                rect.y = max(0.0, min(self.floor - rect.h, at[1]))
                check_in_frame(rect, floor=self.floor)
            pair.put(stored, rect)
            if not pair.board_exists:
                pair.dirty_board = True
            self._save(key, pair)
            self._log(
                key, "user_pin" if actor == "user" else "pin", ts, actor,
                item_id=stored.id, snapshot=stored.model_dump(mode="json"),
            )
            return stored, self._crowding(pair, stored, ts, max_permanent, max_session)

    @staticmethod
    def _term(item: BoardItem, board: BoardFile, now: datetime) -> str | None:
        if item.scope == "permanent":
            return None
        return item.expires_at or format_iso(
            now + timedelta(hours=board.default_session_ttl_hours)
        )

    def _replacement(
        self, current: BoardItem, new: BoardItem, board: BoardFile, now: datetime
    ) -> BoardItem:
        given = new.model_fields_set
        if "scope" in given and new.scope != current.scope:
            raise ValueError(
                f"{current.id} is {current.scope}; use `promote` or `demote` to change that"
            )
        kept: dict[str, Any] = {
            f: getattr(new, f)
            for f in ("color", "tags", "kind", "frame", "hidden_from_peers", "source")
            if f in given
        }
        # A sticker's title and text speak of its source: under other words it is a note.
        # `edit` changes what it is told to and keeps the source.
        text = ("title", "body", "checklist")
        was, is_now = current.model_dump(include=set(text)), new.model_dump(include=set(text))
        if "source" not in given and was != is_now:
            kept["source"] = None
        if kept.get("kind", current.kind) != "sketch_svg":
            kept.setdefault("frame", "paper")
        term = new.model_copy(update={"scope": current.scope})
        return validated(
            BoardItem,
            {
                **current.model_dump(),
                **kept,
                "title": new.title,
                "body": new.body,
                "checklist": new.model_dump()["checklist"],
                "session_id": new.session_id or current.session_id,
                "expires_at": self._term(term, board, now),
                "updated_at": format_iso(now),
            },
        )

    @staticmethod
    def _crowding(
        pair: _Boards, item: BoardItem, now: datetime, max_permanent: int, max_session: int
    ) -> list[str]:
        if item.author != "agent":
            return []
        sticker = item.source is not None
        limit = max_permanent if item.scope == "permanent" else max_session
        if sticker:
            limit = MAX_DATA_STICKERS
        count = sum(
            1
            for it in pair.home(item.scope).items
            if it.author == "agent"
            and it.by == item.by
            and (it.source is not None) == sticker
            and not _is_expired(it, now)
        )
        if count <= limit:
            return []
        if sticker:
            return [
                f"board has {count} data stickers by {item.by} (soft limit {limit}) — "
                "consider `unpin` for one you no longer read"
            ]
        return [
            f"board has {count} {item.scope} items by {item.by} (soft limit {limit}) — "
            "consider `edit` or `--replace` instead of pinning a new note"
        ]

    def edit_item(
        self,
        advisor: str,
        item_id: str,
        patch: dict[str, Any],
        *,
        by: str | None = None,
        actor: str = "agent",
        now: datetime | None = None,
    ) -> BoardItem:
        """Change the named fields. `check_items` is a list of (1-based index, done)."""
        changes = {k: v for k, v in patch.items() if v is not None and k != "check_items"}
        unknown = set(changes) - _EDITABLE
        if unknown:
            raise ValueError(f"cannot edit: {', '.join(sorted(unknown))}")
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            pair = self._load(key, ts)
            current = self._must_find(pair, item_id)
            self._check_item_right(key, current, by, actor)
            if "expires_at" in changes and current.scope == "permanent":
                raise ValueError("a permanent item has no term; use `demote --ttl`")
            if "checklist" in changes:
                changes["checklist"] = [
                    e.model_dump() if isinstance(e, ChecklistEntry) else e
                    for e in changes["checklist"]
                ]
            updated = validated(
                BoardItem, {**current.model_dump(), **changes, "updated_at": format_iso(ts)}
            )
            for index, done in patch.get("check_items") or []:
                rows = updated.checklist or []
                if index < 1 or index > len(rows):
                    raise ValueError(f"check-item index {index} out of range (1..{len(rows)})")
                rows[index - 1].done = done
            _check_item(updated)
            self._log(
                key, "user_edit" if actor == "user" else "edit", ts, actor,
                item_id=updated.id,
                before=current.model_dump(mode="json"),
                snapshot=updated.model_dump(mode="json"),
            )
            pair.put(updated, None)
            self._save(key, pair)
            return updated

    def unpin_item(
        self,
        advisor: str,
        item_id: str,
        *,
        by: str | None = None,
        actor: str = "agent",
        now: datetime | None = None,
    ) -> BoardItem:
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            pair = self._load(key, ts)
            item = self._must_find(pair, item_id)
            self._check_item_right(key, item, by, actor)
            self._log(
                key, "user_delete" if actor == "user" else "unpin", ts, actor,
                item_id=item.id, snapshot=item.model_dump(mode="json"),
            )
            pair.drop(item)
            self._save(key, pair)
            return item

    def promote_item(
        self,
        advisor: str,
        item_id: str,
        *,
        make_public: bool = False,
        by: str | None = None,
        actor: str = "agent",
        now: datetime | None = None,
    ) -> BoardItem:
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            pair = self._load(key, ts)
            item = self._must_find(pair, item_id)
            self._check_item_right(key, item, by, actor)
            if item.scope == "permanent":
                raise ValueError(f"already permanent: {item_id}")
            if item.hidden_from_peers and not make_public:
                raise ValueError(
                    "cannot promote hidden_from_peers item to git-tracked permanent board "
                    "without explicit --public"
                )
            return self._move(
                key, pair, item, "promote", ts, actor,
                {"scope": "permanent", "expires_at": None, "hidden_from_peers": False},
            )

    def demote_item(
        self,
        advisor: str,
        item_id: str,
        *,
        ttl_hours: int | None = None,
        by: str | None = None,
        actor: str = "agent",
        now: datetime | None = None,
    ) -> BoardItem:
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            pair = self._load(key, ts)
            item = self._must_find(pair, item_id)
            self._check_item_right(key, item, by, actor)
            if item.scope == "session":
                raise ValueError(f"already a session item: {item_id}")
            hours = ttl_hours or pair.board.default_session_ttl_hours
            return self._move(
                key, pair, item, "demote", ts, actor,
                {"scope": "session", "expires_at": format_iso(ts + timedelta(hours=hours))},
            )

    def _move(
        self,
        key: str,
        pair: _Boards,
        item: BoardItem,
        event: str,
        now: datetime,
        actor: str,
        changes: dict[str, Any],
    ) -> BoardItem:
        moved = validated(
            BoardItem, {**item.model_dump(), **changes, "updated_at": format_iso(now)}
        )
        _check_item(moved)
        rect = pair.places.get(item.id) or self._free_spot(pair, moved)
        pair.drop(item)
        pair.put(moved, rect)
        self._save(key, pair, first=moved.scope)
        self._log(
            key, event, now, actor, item_id=moved.id,
            before=item.model_dump(mode="json"), snapshot=moved.model_dump(mode="json"),
        )
        return moved

    def purge_item(
        self,
        advisor: str,
        item_id: str,
        *,
        reason: str,
        actor: str = "operator",
        now: datetime | None = None,
    ) -> PurgeResult:
        """Operator-approved erasure of accidental secrets/PII.

        Erases the item from both files and its text from the local log, then leaves an audit
        tombstone. Any unreadable file aborts it: a "purged" that missed a copy is worse than
        a refusal.
        """
        clean_reason = (reason or "").strip()
        if not clean_reason:
            raise ValueError("purge requires a non-empty --reason")
        refuse_secrets(clean_reason)
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            pair = self._load(key, ts)
            item = pair.find(item_id)
            was_tracked = item is not None and item.scope == "permanent"
            lines: list[str] = []
            unread = 0
            logged = False
            try:
                raw_log = self.events_path(key).read_text(encoding="utf-8")
            except FileNotFoundError:
                raw_log = ""
            except (OSError, ValueError) as exc:
                raise BoardDamagedError(self.events_path(key), str(exc)) from None
            for line in raw_log.splitlines():
                try:
                    record = json.loads(line)
                except ValueError:
                    record = None
                if not isinstance(record, dict):
                    unread += bool(line.strip()) and item_id in line
                    lines.append(line)
                    continue
                if record.get("item_id") == item_id:
                    logged = True
                    for part in ("snapshot", "before"):
                        copy = record.get(part)
                        if isinstance(copy, dict):
                            was_tracked = was_tracked or copy.get("scope") == "permanent"
                            copy.update({k: v for k, v in _SCRUBBED.items() if k in copy})
                    line = json.dumps(record, ensure_ascii=False)
                lines.append(line)
            if item is None and not logged:
                raise KeyError(f"item not found, nothing purged: {item_id}")

            if item is not None:
                pair.drop(item)
            self._save(key, pair)
            tombstone = BoardEvent(
                event="purge", ts=format_iso(ts), actor=actor, item_id=item_id, reason=clean_reason
            )
            lines.append(json.dumps(tombstone.model_dump(mode="json"), ensure_ascii=False))
            self.ensure_runtime_gitignore()
            atomic_write_text(self.events_path(key), "\n".join(lines) + "\n")

        warnings = []
        if was_tracked:
            warnings.append(
                f"the item was in {self.durable_path(key).name}, which git tracks: if it was "
                "committed, the text is still in git history — revoke the secret"
            )
        if unread:
            warnings.append(f"{unread} unreadable log line(s) name this item and were kept as is")
        return PurgeResult(warnings=warnings)

    # ── places ────────────────────────────────────────────────────────────

    def place(
        self,
        advisor: str,
        target: str,
        patch: dict[str, Any],
        *,
        by: str | None = None,
        actor: str = "agent",
        now: datetime | None = None,
    ) -> tuple[LayoutRect | Placement, list[str]]:
        """Move one item, the `figure` or the `speech`; returns the place and overlap warnings."""
        if target not in ("figure", "speech"):
            moved, warnings = self.place_items(
                advisor, [{**patch, "id": target}], by=by, actor=actor, now=now
            )
            return moved[target], warnings
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            if actor == "user":
                raise TerritoryError(f"only the advisor moves its {target}")
            self._check_board_right(key, by, actor)
            pair = self._load(key, ts)
            theme = pair.board.theme
            wanted = {k: patch[k] for k in ("x", "y", "w") if patch.get(k) is not None}
            spot = validated(Placement, {**getattr(theme, target).model_dump(), **wanted})
            if target == "figure" and not MIN_FIGURE_W <= spot.w <= MAX_FIGURE_W:
                raise ValueError(f"figure width must be {MIN_FIGURE_W:g}..{MAX_FIGURE_W:g}")
            height = spot.w * 1.5 if target == "figure" else 100.0
            rect = LayoutRect(x=spot.x, y=spot.y, w=spot.w, h=height)
            check_in_frame(rect)
            before = {"theme": theme.model_dump(mode="json")}
            setattr(theme, target, spot)
            pair.dirty_board = True
            self._log(
                key, "theme", ts, actor, before=before,
                details={"theme": theme.model_dump(mode="json")},
            )
            self._save(key, pair)
            return spot, self._overlaps(pair, target, rect, pair.places)

    def place_items(
        self,
        advisor: str,
        patches: list[dict[str, Any]],
        *,
        by: str | None = None,
        actor: str = "agent",
        now: datetime | None = None,
    ) -> tuple[dict[str, LayoutRect], list[str]]:
        """Move several items, all or none."""
        key = self._key(advisor)
        with self._lock(key):
            pair = self._load(key, now or utc_now())
            moved: dict[str, LayoutRect] = {}
            for patch in patches:
                if not isinstance(patch, dict):
                    raise ValueError("each patch must be an object with an id")
                item_id = str(patch.get("id") or "")
                if actor == "user" and item_id in ("figure", "speech"):
                    raise TerritoryError(f"only the advisor moves its {item_id}")
                item = self._must_find(pair, item_id)
                self._check_item_right(key, item, by, actor)
                old = pair.places.get(item_id) or self._free_spot(pair, item)
                wanted = {
                    k: patch[k]
                    for k in ("x", "y", "w", "h", "rotation", "z")
                    if patch.get(k) is not None
                }
                if item.kind == "sketch_svg" and "w" in wanted and "h" not in wanted:
                    wanted["h"] = max(MIN_SIDE, drawing_height(item, float(wanted["w"])))
                rect = validated(LayoutRect, {**old.model_dump(), **wanted})
                check_in_frame(rect, floor=self.floor)
                pair.home(item.scope).positions[item_id] = rect
                pair.places[item_id] = moved[item_id] = rect
                pair.mark(item.scope)
            self._save(key, pair)
            warnings = [
                w for iid, rect in moved.items() for w in self._overlaps(pair, iid, rect, pair.places)
            ]
            return moved, warnings

    def _overlaps(
        self, pair: _Boards, name: str, rect: LayoutRect, places: dict[str, LayoutRect]
    ) -> list[str]:
        """Warn when more than a third of either sheet is covered; a corner under a pin is fine."""
        others = dict(places)
        if name not in ("figure", "speech"):
            for i, obstacle in enumerate(self._obstacles(pair.board)):
                others[f"(fixed area {i + 1})"] = obstacle
        out = []
        for other, r in others.items():
            if other == name:
                continue
            if overlap_area(rect, r) * 3 > min(rect.w * rect.h, r.w * r.h):
                out.append(f"{name} covers or is covered by {other}")
        if rect.y + rect.h > self.auto_floor:
            out.append(f"{name} ends below y={self.auto_floor:g}, where the team's speech hangs")
        return out

    # ── comments ──────────────────────────────────────────────────────────

    def add_comment(
        self,
        advisor: str,
        item_id: str,
        *,
        by: str,
        body: str,
        actor: str = "agent",
        now: datetime | None = None,
        about: str = "",
    ) -> BoardComment:
        """Anyone may answer under any item they can see. Leaves the item's own dates alone.

        `about` is the value a data sticker showed, from `live_cache.about_value`.
        """
        text = body.strip()
        refuse_secrets(text)
        key = self._key(advisor)
        ts = now or utc_now()
        author: Literal["user", "agent"] = "user" if actor == "user" else "agent"
        name = "user" if actor == "user" else validate_advisor_slug(by)
        comment = validated(
            BoardComment,
            {
                "id": _new_id("cmt"),
                "author": author,
                "by": name,
                "body": text,
                "created_at": _precise_now(now),
                "about": _kept_about(about),
            },
        )
        with self._lock(key):
            pair = self._load(key, ts)
            item = self._must_find(pair, item_id)
            if item.hidden_from_peers and author == "agent" and name != item.by:
                raise KeyError(f"item not found: {item_id}")
            item.comments.append(comment)
            pair.put(item, None)
            self._save(key, pair)
            self._log(
                key, "comment", ts, actor, item_id=item_id, snapshot=item.model_dump(mode="json")
            )
            return comment

    def edit_comment(
        self,
        advisor: str,
        item_id: str,
        comment_id: str,
        *,
        by: str,
        body: str,
        actor: str = "agent",
        now: datetime | None = None,
    ) -> BoardComment:
        text = body.strip()
        refuse_secrets(text)
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            pair = self._load(key, ts)
            item, comment = self._own_comment(pair, item_id, comment_id, by, actor)
            before = item.model_dump(mode="json")
            changed = validated(
                BoardComment,
                {**comment.model_dump(), "body": text, "edited_at": _precise_now(now)},
            )
            item.comments[item.comments.index(comment)] = changed
            self._log(
                key, "comment_edit", ts, actor,
                item_id=item_id, before=before, snapshot=item.model_dump(mode="json"),
            )
            pair.put(item, None)
            self._save(key, pair)
            return changed

    def react(
        self,
        advisor: str,
        item_id: str,
        emoji: str,
        *,
        by: str,
        on: bool = True,
        actor: str = "agent",
        now: datetime | None = None,
    ) -> BoardItem:
        """Put a reaction under an item, or take one's own back. Doing it twice changes nothing."""
        if on and emoji not in REACTIONS:
            raise ValueError(f"no such reaction {emoji!r}: choose one of {' '.join(REACTIONS)}")
        key = self._key(advisor)
        ts = now or utc_now()
        name = "user" if actor == "user" else validate_advisor_slug(by)
        with self._lock(key):
            pair = self._load(key, ts)
            item = self._must_find(pair, item_id)
            if item.hidden_from_peers and actor != "user" and name != item.by:
                raise KeyError(f"item not found: {item_id}")
            mine = [r for r in item.reactions if r.emoji == emoji and r.by == name]
            if bool(mine) == on:
                return item
            if on:
                item.reactions.append(
                    BoardReaction(
                        emoji=emoji,
                        author="user" if actor == "user" else "agent",
                        by=name,
                        created_at=_precise_now(now),
                    )
                )
            else:
                item.reactions = [r for r in item.reactions if r not in mine]
            pair.put(item, None)
            self._save(key, pair)
            self._log(
                key, "react", ts, actor,
                item_id=item_id, details={"emoji": emoji, "by": name, "on": on},
            )
            return item

    def _own_comment(
        self, pair: _Boards, item_id: str, comment_id: str, by: str, actor: str
    ) -> tuple[BoardItem, BoardComment]:
        name = "user" if actor == "user" else by
        item = self._must_find(pair, item_id)
        comment = next((c for c in item.comments if c.id == comment_id), None)
        if comment is None or (item.hidden_from_peers and actor == "agent" and name != item.by):
            raise KeyError(f"comment not found: {comment_id}")
        if comment.by != name:
            raise TerritoryError("only its author changes a comment")
        return item, comment

    def remove_comment(
        self,
        advisor: str,
        item_id: str,
        comment_id: str,
        *,
        by: str,
        actor: str = "agent",
        now: datetime | None = None,
    ) -> BoardComment:
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            pair = self._load(key, ts)
            item, comment = self._own_comment(pair, item_id, comment_id, by, actor)
            self._log(
                key, "comment_delete", ts, actor,
                item_id=item_id, before=item.model_dump(mode="json"),
            )
            item.comments.remove(comment)
            pair.put(item, None)
            self._save(key, pair)
            return comment

    def mark_comments_seen(self, advisor: str, *, now: datetime | None = None) -> None:
        key = self._key(advisor)
        with self._lock(key):
            session = self._read_session(key, now or utc_now())
            session.comments_seen_at = _precise_now(now)
            self.ensure_runtime_gitignore()
            atomic_write_json(self.session_path(key), session.model_dump(mode="json"))

    def mark_project_seen(self, advisor: str, marks: list[str]) -> None:
        key = self._key(advisor)
        with self._lock(key):
            session = self._read_session(key, utc_now())
            session.project_seen = marks
            self.ensure_runtime_gitignore()
            atomic_write_json(self.session_path(key), session.model_dump(mode="json"))

    # ── state ─────────────────────────────────────────────────────────────

    def set_expressive_state(
        self,
        advisor: str,
        state: str,
        speech: str = "",
        *,
        session_id: str | None = None,
        source: str = "agent",
        expires_at: str | None = None,
        active_sessions: Collection[str] = (),
        now: datetime | None = None,
    ) -> SessionState:
        """Set the mood, or for a hold state the standing pose.

        `active_sessions` are this advisor's live session ids: a pose taken by another one
        of them is not this caller's to replace or withdraw.
        """
        refuse_secrets(speech)
        key = self._key(advisor)
        ts = now or utc_now()
        actor: Literal["engine", "agent"] = "agent" if source == "agent" else "engine"
        new_state = validated(
            SessionState,
            {
                "current": state,
                "session_id": session_id,
                "source": actor,
                "speech": speech,
                "updated_at": format_iso(ts),
                "expires_at": expires_at,
            },
        )
        with self._lock(key):
            session = self._read_session(key, ts)
            foreign = self._foreign_hold(session, session_id, active_sessions)
            if state in HOLD_STATES:
                if foreign:
                    raise TerritoryError(
                        f"another live session of {key} is showing '{foreign.current}'; "
                        "clear it there first"
                    )
                session.hold = new_state
                session.state = SessionState(
                    current="working", session_id=session_id, updated_at=format_iso(ts)
                )
            else:
                # A burst passes and the pose returns. A steady state without an end does
                # not pass, so from its own session it means the pose is over.
                if expires_at is None and actor == "agent" and not foreign:
                    session.hold = None
                session.state = new_state
            self._write_state(key, session, ts, actor, state, session_id)
            return new_state

    def clear_expressive_state(
        self,
        advisor: str,
        *,
        session_id: str | None = None,
        active_sessions: Collection[str] = (),
        keep_hold: bool = False,
        now: datetime | None = None,
    ) -> SessionState:
        """Back to `working`. Drops the pose too, unless told to keep it or it is another's."""
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            session = self._read_session(key, ts)
            if not keep_hold and not self._foreign_hold(session, session_id, active_sessions):
                session.hold = None
            session.state = SessionState(
                current="working", session_id=session_id, updated_at=format_iso(ts)
            )
            self._write_state(key, session, ts, "engine", "working", session_id)
            return session.state

    @staticmethod
    def _foreign_hold(
        session: SessionBoard, session_id: str | None, active_sessions: Collection[str]
    ) -> SessionState | None:
        hold = session.hold
        if hold is None or hold.session_id == session_id:
            return None
        return hold if hold.session_id in active_sessions else None

    def _write_state(
        self,
        key: str,
        session: SessionBoard,
        now: datetime,
        actor: str,
        state: str,
        session_id: str | None,
    ) -> None:
        self.ensure_runtime_gitignore()
        atomic_write_json(self.session_path(key), session.model_dump(mode="json"))
        self._log(key, "state", now, actor, details={"state": state, "session_id": session_id})

    # ── the operator's reading, expiry ────────────────────────────────────

    def mark_viewed(self, advisor: str, *, now: datetime | None = None) -> ViewerState:
        key = self._key(advisor)
        ts = now or utc_now()
        with self._lock(key):
            self._prune(key, ts)
            viewer = read_model(self.viewer_path(key), ViewerState) or ViewerState()
            viewer.last_viewed_at = format_iso(ts)
            viewer.expired_unread_count = 0
            self.ensure_runtime_gitignore()
            atomic_write_json(self.viewer_path(key), viewer.model_dump(mode="json"))
            return viewer

    def prune_expired(self, advisor: str, *, now: datetime | None = None) -> list[BoardItem]:
        key = self._key(advisor)
        with self._lock(key):
            return self._prune(key, now or utc_now())

    def _prune(self, key: str, now: datetime) -> list[BoardItem]:
        if not self.session_path(key).is_file():
            return []
        pair = self._load(key, now)
        expired = [it for it in pair.session.items if _is_expired(it, now)]
        if not expired:
            return []
        viewer = read_model(self.viewer_path(key), ViewerState) or ViewerState()
        seen_at = parse_iso(viewer.last_viewed_at) if viewer.last_viewed_at else None
        # `updated_at`, not `created_at`: a card refreshed with --replace keeps its birthday.
        unread = sum(1 for it in expired if seen_at is None or parse_iso(it.updated_at) > seen_at)
        for it in expired:
            self._log(
                key, "expired", now, "engine", item_id=it.id, snapshot=it.model_dump(mode="json")
            )
            pair.drop(it)
        self._save(key, pair)
        if unread:
            viewer.expired_unread_count += unread
            atomic_write_json(self.viewer_path(key), viewer.model_dump(mode="json"))
        return expired

    # ── reading ───────────────────────────────────────────────────────────

    def load_merged(
        self,
        advisor: str,
        *,
        now: datetime | None = None,
        include_hidden: bool = True,
        avatar: AvatarRef | None = None,
    ) -> MergedBoardView:
        """Everything on the board. Never raises on a damaged file: it says so in `damaged`."""
        key = self._key(advisor)
        ts = now or utc_now()
        damaged: list[str] = []
        try:
            board = self._read_durable(key)
        except BoardDamagedError as exc:
            board = None
            damaged.append(str(exc))
        try:
            session = self._read_session(key, ts)
        except BoardDamagedError as exc:
            session = SessionBoard(advisor=key, state=SessionState(updated_at=format_iso(ts)))
            damaged.append(str(exc))
        try:
            viewer = read_model(self.viewer_path(key), ViewerState) or ViewerState()
        except BoardDamagedError as exc:
            viewer = ViewerState()
            damaged.append(str(exc))
        pair = _Boards(
            board=board or self._new_board(key), session=session, board_exists=board is not None
        )
        items = [
            it
            for it in [*pair.board.items, *pair.session.items]
            if not _is_expired(it, ts) and (include_hidden or not it.hidden_from_peers)
        ]
        for it in items:
            if not it.by:
                it.by = "user" if it.author == "user" else self._default_author(key)
        positions = {it.id: pair.places[it.id] for it in items if it.id in pair.places}
        homeless = [it for it in items if it.id not in positions]
        if homeless:
            positions.update(
                auto_place(
                    homeless, self._taken(pair), floor=self.auto_floor, lettering=pair.board.theme.lettering
                )
            )
        archived = sum(
            1 for ev in self._read_events(key) if ev.event in ("expired", "unpin", "user_delete")
        )
        return MergedBoardView(
            advisor=key,
            project_id=getattr(pair.board, "project_id", None),
            theme=pair.board.theme,
            default_session_ttl_hours=pair.board.default_session_ttl_hours,
            items=items,
            positions=positions,
            state=session.state,
            hold=session.hold,
            damaged="; ".join(damaged) or None,
            archived_count=archived,
            expired_unread_count=viewer.expired_unread_count,
            user_sticky_count=sum(1 for it in items if it.author == "user"),
            avatar=avatar,
        )

    def read_archive(
        self,
        advisor: str,
        *,
        include_hidden: bool = True,
        limit: int = 100,
    ) -> list[BoardEvent]:
        events = [
            ev
            for ev in self._read_events(self._key(advisor))
            if include_hidden
            or not any(copy and copy.get("hidden_from_peers") for copy in (ev.snapshot, ev.before))
        ]
        return events[-limit:] if limit > 0 else events

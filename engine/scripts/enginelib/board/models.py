"""enginelib.board.models — Pydantic v2 data models for Spec 123 (v1 lean slice)."""
from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SURFACE_CHOICES: tuple[str, ...] = ("plain", "cork", "kraft", "chalkboard", "whiteboard")
FRAME_CHOICES: tuple[str, ...] = ("walnut", "oak", "steel", "black", "none")
FASTENER_CHOICES: tuple[str, ...] = ("pin", "tape", "magnet", "none")
LETTERING_CHOICES: tuple[str, ...] = ("serif", "sans", "mono")
ITEM_FRAMES: tuple[str, ...] = ("paper", "sticker")
ITEM_KINDS: tuple[str, ...] = ("sticky", "card", "checklist", "sketch_svg")
ITEM_SCOPES: tuple[str, ...] = ("permanent", "session")
ITEM_COLORS: tuple[str, ...] = ("butter", "mint", "rose", "sky", "paper", "cream")
DEFAULT_SESSION_TTL_HOURS = 168  # 7 days
MAX_SPEECH_CHARS = 140
MAX_COMMENT_CHARS = 280
#: A comment under a data sticker keeps the value it was written about, cut to this.
MAX_ABOUT_CHARS = 200
MAX_SUMMARY_CHARS = 1200
#: A card hangs folded, so its heading has to carry the point. Longer ones get a warning.
MAX_HEADING = 60
#: What can be put under a note. Checked on writing only: a board from a newer engine still opens.
REACTIONS: tuple[str, ...] = ("👍", "❤️", "😄", "🎉", "🤔", "👀")
HEX_COLOR = r"^#[0-9a-fA-F]{6}$"

#: Persisted records keep fields they do not know, so an older engine rewriting a newer
#: board cannot strip it.
_KEEP_UNKNOWN = ConfigDict(extra="allow")

#: Stands in for a `source` that could not be written out again; `live.read_source` refuses it.
UNREADABLE_SOURCE: dict[str, str] = {"type": "unreadable"}
#: A real source is three levels deep; pydantic stops serializing at a few hundred.
_MAX_SOURCE_DEPTH = 32

SurfaceKind = Literal["plain", "cork", "kraft", "chalkboard", "whiteboard"]
ItemKind = Literal["sticky", "card", "checklist", "sketch_svg"]
ItemScope = Literal["permanent", "session"]
ItemAuthor = Literal["agent", "user"]
ItemColor = Literal["butter", "mint", "rose", "sky", "paper", "cream"]
AvatarFormat = Literal["modular_svg", "custom", "raster", "svg"]
EventActor = Literal["agent", "user", "engine", "operator"]

CUSTOM_LAYER_NAMES: tuple[str, ...] = (
    "under-figure",
    "back-hair",
    "legs",
    "torso",
    "neck",
    "chest",
    "head",
    "front-arms",
    "overlay",
)
CustomLayerName = Literal[
    "under-figure",
    "back-hair",
    "legs",
    "torso",
    "neck",
    "chest",
    "head",
    "front-arms",
    "overlay",
]
CustomLayerMode = Literal["overlay", "replace", "under"]


class CustomLayerSpec(BaseModel):
    """Freeform SVG fragment layered onto (or replacing) an SVG-1 anatomical layer."""

    model_config = ConfigDict(extra="ignore")

    layer: CustomLayerName
    mode: CustomLayerMode = "overlay"
    file: str | None = None
    svg: str | None = None
    states: list[str] = Field(default_factory=list)


class Placement(BaseModel):
    """Where the figure or the speech stands on the 1600 x 900 board."""

    model_config = _KEEP_UNKNOWN

    x: float
    y: float
    w: float


class BoardTheme(BaseModel):
    """The look of a board. The defaults are a bare board: the engine decorates nothing."""

    model_config = _KEEP_UNKNOWN

    surface: SurfaceKind = "plain"
    tint: str = Field(default="", pattern=r"^(#[0-9a-fA-F]{6})?$")
    frame: Literal["walnut", "oak", "steel", "black", "none"] = "none"
    fastener: Literal["pin", "tape", "magnet", "none"] = "none"
    lettering: Literal["serif", "sans", "mono"] = "sans"
    accent: str = Field(default="#6c655c", pattern=HEX_COLOR)
    motto: str = ""
    backdrop_svg: str = ""
    figure: Placement = Field(default_factory=lambda: Placement(x=40, y=262, w=400))
    speech: Placement = Field(default_factory=lambda: Placement(x=470, y=78, w=640))


class ChecklistEntry(BaseModel):
    model_config = _KEEP_UNKNOWN

    text: str
    done: bool = False


class LayoutRect(BaseModel):
    model_config = _KEEP_UNKNOWN

    x: float
    y: float
    w: float = 280.0
    h: float = 180.0
    rotation: float = 0.0
    z: int = 1


class BoardComment(BaseModel):
    model_config = _KEEP_UNKNOWN

    id: str
    author: ItemAuthor
    by: str
    body: str = Field(min_length=1, max_length=MAX_COMMENT_CHARS)
    created_at: str
    edited_at: str | None = None
    #: The value a data sticker showed then. No limit here: a longer one must still load.
    about: str = ""


class BoardReaction(BaseModel):
    model_config = _KEEP_UNKNOWN

    emoji: str
    author: ItemAuthor
    by: str
    created_at: str


def _shallow(value: Any, depth: int = 0) -> bool:
    if depth > _MAX_SOURCE_DEPTH:
        return False
    if isinstance(value, dict):
        value = [*value.keys(), *value.values()]
    return not isinstance(value, (list, tuple)) or all(_shallow(v, depth + 1) for v in value)


class BoardItem(BaseModel):
    """What hangs on a board. Its place sits beside it, in the `positions` of the same file."""

    model_config = _KEEP_UNKNOWN

    id: str
    scope: ItemScope = "session"
    author: ItemAuthor = "agent"
    by: str = ""
    session_id: str | None = None
    kind: ItemKind = "sticky"
    frame: Literal["paper", "sticker"] = "paper"
    title: str = ""
    body: str = ""
    checklist: list[ChecklistEntry] | None = None
    color: ItemColor = "butter"
    tags: list[str] = Field(default_factory=list)
    hidden_from_peers: bool = False
    comments: list[BoardComment] = Field(default_factory=list)
    reactions: list[BoardReaction] = Field(default_factory=list)
    #: What fills a data sticker (spec 126). Kept raw, whatever it is, and checked by
    #: `live.read_source`: a typed field would let one bad source damage the whole board file.
    source: Any = None
    created_at: str
    updated_at: str
    expires_at: str | None = None

    @field_validator("source")
    @classmethod
    def _source_can_be_written(cls, value: Any) -> Any:
        """Every write and view serializes the whole board, so one item's source must not fail."""
        if _shallow(value):
            try:
                json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
                return value
            except (TypeError, ValueError):
                pass
        return dict(UNREADABLE_SOURCE)

    @model_validator(mode="after")
    def _sticker_is_a_drawing(self) -> BoardItem:
        if self.frame == "sticker" and self.kind != "sketch_svg":
            raise ValueError("frame 'sticker' is only for kind 'sketch_svg'")
        return self


class BoardFile(BaseModel):
    """The part every git-tracked board shares, personal or project."""

    model_config = _KEEP_UNKNOWN

    schema_version: int = 1
    theme: BoardTheme = Field(default_factory=BoardTheme)
    default_session_ttl_hours: int = Field(default=DEFAULT_SESSION_TTL_HOURS, ge=1)
    items: list[BoardItem] = Field(default_factory=list)
    positions: dict[str, LayoutRect] = Field(default_factory=dict)


class DurableBoard(BoardFile):
    """Git-tracked persona board (`boards/<advisor>.json`).

    Avatar recipe lives in `memory/avatar.yaml` (single source of truth), never duplicated here.
    """

    project_id: str | None = None
    advisor: str


class ProjectSummary(BaseModel):
    model_config = _KEEP_UNKNOWN

    body: str = Field(default="", max_length=MAX_SUMMARY_CHARS)
    by: str = ""
    updated_at: str | None = None


class ProjectBoard(BoardFile):
    """Git-tracked shared board (`boards/project/<project_id>.json`)."""

    project_id: str
    summary: ProjectSummary = Field(default_factory=ProjectSummary)


class SessionState(BaseModel):
    model_config = _KEEP_UNKNOWN

    current: str = "offline"
    session_id: str | None = None
    source: Literal["engine", "agent"] = "engine"
    speech: str = ""
    updated_at: str
    expires_at: str | None = None

    @field_validator("speech")
    @classmethod
    def _validate_speech_length(cls, value: str) -> str:
        if len(value) > MAX_SPEECH_CHARS:
            raise ValueError(
                f"speech must be <= {MAX_SPEECH_CHARS} characters (got {len(value)})"
            )
        return value


class SessionBoard(BaseModel):
    """Gitignored volatile runtime board (`.runtime/<advisor>.session.json`).

    `state` is the passing mood; `hold` is a question to the operator (`waiting`, `stuck`,
    `objecting`, `handoff`). Two slots, because one slot let a joke erase the question.
    """

    model_config = _KEEP_UNKNOWN

    schema_version: int = 1
    advisor: str
    state: SessionState
    hold: SessionState | None = None
    comments_seen_at: str | None = None
    #: What this advisor was last shown of the project board, see `project_store.shown_marks`.
    project_seen: list[str] = Field(default_factory=list)
    items: list[BoardItem] = Field(default_factory=list)
    positions: dict[str, LayoutRect] = Field(default_factory=dict)


class ViewerState(BaseModel):
    """Gitignored operator read tracker (`.runtime/<advisor>.viewer.json`)."""

    model_config = _KEEP_UNKNOWN

    last_viewed_at: str | None = None
    expired_unread_count: int = 0


class BoardEvent(BaseModel):
    model_config = _KEEP_UNKNOWN

    event: str
    ts: str
    actor: str
    item_id: str | None = None
    snapshot: dict[str, Any] | None = None
    before: dict[str, Any] | None = None
    reason: str | None = None
    details: dict[str, Any] | None = None


class AvatarRef(BaseModel):
    """What `memory/avatar.yaml` says. Without the file: `persisted=False` and no recipe."""

    model_config = ConfigDict(extra="ignore")

    format: AvatarFormat = "modular_svg"
    id: str | None = None
    display_name: str | None = None
    recipe: dict[str, Any] | None = None
    path: str | None = None
    custom_layers: list[CustomLayerSpec] = Field(default_factory=list)
    persisted: bool = True
    #: 1 was written by engines that filled traits in by themselves; 2 is all the advisor's choice.
    schema_version: int = 2
    error: str | None = None


class MergedBoardView(BaseModel):
    model_config = ConfigDict(extra="ignore")

    advisor: str
    project_id: str | None = None
    theme: BoardTheme
    default_session_ttl_hours: int
    items: list[BoardItem]
    positions: dict[str, LayoutRect] = Field(default_factory=dict)
    state: SessionState
    hold: SessionState | None = None
    damaged: str | None = None
    archived_count: int = 0
    expired_unread_count: int = 0
    user_sticky_count: int = 0
    avatar: AvatarRef | None = None

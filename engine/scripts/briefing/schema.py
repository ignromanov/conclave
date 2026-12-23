"""schema.py — pydantic v2 models for the ops page types.

One frozen BaseModel per type (spec §4): 10 models, 10 registry entries. `brief` is the
eleventh page type and is excluded from both — it is a compiled artifact with no
frontmatter schema requirement. The counts are stated because they are a cache over the
file below; `TestPageTypesRegistry` is what keeps them honest.

snake_case keys throughout (Obsidian Bases requires bracket-notation for hyphens;
pydantic needs no alias generator for snake_case). `type` is required on every page
because directory location is lost on promotion/copy to wiki.

`schema_version` is an integer (`1`), not a string — internal iteration counter,
not a public SemVer (see research/frontmatter-source-of-truth.md §R6a).

`created` is `datetime` (YYYY-MM-DDTHH:MM:SS) for session/handoff/meeting
(same-day ordering matters); `date` (YYYY-MM-DD) for the rest.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, Strict, model_validator

# StrictInt rejects string coercion — `"1"` does not silently become `1`.
# Spec §4 and research R6a: schema_version is an integer iteration counter.
StrictInt = Annotated[int, Strict()]


class Spec(BaseModel, frozen=True):
    """ops/specs/###-*/spec.md"""

    type: Literal["spec"]
    status: Literal[
        "proposed",
        "approved",
        "in_progress",
        "in-progress",
        "in-review",
        "done",
        "archived",
        "cancelled",
        "superseded",
        "abandoned",
        "backlog",
    ]
    id: str
    created: date
    updated: date
    owner: str
    schema_version: StrictInt
    # Optional fields
    related: list[str] | None = None
    retention: str | None = None
    frozen: bool | None = None
    tags: list[str] | None = None
    aliases: list[str] | None = None


class Session(BaseModel, frozen=True):
    """agent-memory/advisors/sessions/ — immutable; no `updated`."""

    type: Literal["session"]
    owner: str | None = None
    advisor: str | None = None
    created: datetime | None = None
    date_: date | None = Field(default=None, alias="date")
    schema_version: StrictInt
    # Optional fields
    duration: str | None = None
    sources: list[str] | None = None
    related: list[str] | None = None
    tags: list[str] | None = None

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _require_owner_and_timestamp(self) -> Session:
        if not (self.owner or self.advisor):
            raise ValueError("owner or advisor is required")
        if self.created is None and self.date_ is None:
            raise ValueError("created or date is required")
        return self


class Checkpoint(BaseModel, frozen=True):
    """agent-memory/advisors/checkpoints/ — an OPEN session record (spec 117 §6).

    A sibling of `sessions/`, never inside it: 16 consumers read `sessions/` and 7 break
    on a second shape there. Being a sibling does not exempt it from this registry —
    `validate_tree` walks `agent-memory/` recursively, so an unregistered type would make
    every checkpoint an ERROR wherever it sat.

    Immutable like `Session`, and for the same reason: lines are appended during the
    session and `close_session` folds the file into `sessions/` rather than editing it.
    `session` is the `CLAUDE_CODE_SESSION_ID[:8]` token that names the destination.
    """

    type: Literal["checkpoint"]
    owner: str
    created: datetime
    session: str
    schema_version: StrictInt
    # Optional fields
    related: list[str] | None = None
    tags: list[str] | None = None


class Decision(BaseModel, frozen=True):
    """agent-memory/advisors/decisions/ — status adds `rejected` vs spec 077."""

    type: Literal["decision"]
    status: Literal["active", "proposed", "approved", "promoted", "superseded", "reverted", "rejected"]
    owner: str | None = None
    by: str | None = None
    created: date | None = None
    date_: date | None = Field(default=None, alias="date")
    confidence: str | None = None
    contested: bool | None = None
    promoted_to: str | None = None
    schema_version: StrictInt
    # Optional fields
    sources: list[str] | None = None
    related: list[str] | None = None
    retention: str | None = None
    tags: list[str] | str | None = None
    aliases: list[str] | None = None

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _require_owner_and_date(self) -> Decision:
        if not (self.owner or self.by):
            raise ValueError("owner or by is required")
        if self.created is None and self.date_ is None:
            raise ValueError("created or date is required")
        return self


class Mention(BaseModel, frozen=True):
    """agent-memory/advisors/mentions/"""

    type: Literal["mention"]
    source_session: str | None = None
    from_: str | None = Field(default=None, alias="from")
    target_advisor: str | None = None
    to: str | None = None
    # Derived from live data (mention.sh writes "open"; resolve-mention.sh writes "resolved").
    status: Literal["open", "resolved"]
    created: datetime | date
    schema_version: StrictInt
    # Optional fields
    related: list[str] | None = None
    tags: list[str] | None = None

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _require_endpoints(self) -> Mention:
        if not (self.source_session or self.from_):
            raise ValueError("source_session or from is required")
        if not (self.target_advisor or self.to):
            raise ValueError("target_advisor or to is required")
        return self


class Feedback(BaseModel, frozen=True):
    """agent-memory/advisors/feedback/ — status adds `wontfix`."""

    type: Literal["feedback"]
    severity: str
    target: str
    # Derived from spec §4 + Iris followup: open / resolved / archived / wontfix.
    status: Literal["open", "resolved", "archived", "wontfix"]
    created: date
    schema_version: StrictInt
    # Optional fields
    related: list[str] | None = None
    tags: list[str] | None = None


class Handoff(BaseModel, frozen=True):
    """ops/handoffs/ — `from` is a reserved keyword; aliased as `from_`."""

    type: Literal["handoff"]
    # `from` is a Python keyword — use alias in serialization.
    from_: str = Field(alias="from")
    to: str
    created: datetime
    priority: str
    status: str
    schema_version: StrictInt
    # Optional fields
    state_at_handoff: str | None = None
    related: list[str] | None = None
    tags: list[str] | None = None

    model_config = {"populate_by_name": True}


class Retro(BaseModel, frozen=True):
    """ops/retros/"""

    type: Literal["retro"]
    spec: str
    owner: str
    created: date
    schema_version: StrictInt
    # Optional fields
    what_worked: str | None = None
    what_didnt: str | None = None
    tags: list[str] | None = None


class OpenQuestion(BaseModel, frozen=True):
    """ops/open-questions/"""

    type: Literal["open-question"]
    status: Literal["open", "answered", "abandoned", "superseded"]
    opened: date
    owner: str
    schema_version: StrictInt
    # Optional fields
    spec: str | None = None
    answered_by: str | None = None
    related: list[str] | None = None
    tags: list[str] | None = None


class Meeting(BaseModel, frozen=True):
    """ops/meetings/ — immutable."""

    type: Literal["meeting"]
    attendees: list[str]
    created: datetime
    schema_version: StrictInt
    # Optional fields
    agenda: list[str] | None = None
    outcomes: list[str] | None = None
    related: list[str] | None = None
    tags: list[str] | None = None


# Registry mapping `type` frontmatter value → model class.
# `brief` is intentionally excluded — compiled output, no frontmatter schema.
PAGE_TYPES: dict[str, type[BaseModel]] = {
    "spec": Spec,
    "session": Session,
    "checkpoint": Checkpoint,
    "decision": Decision,
    "mention": Mention,
    "feedback": Feedback,
    "handoff": Handoff,
    "retro": Retro,
    "open-question": OpenQuestion,
    "meeting": Meeting,
}

# Where each type's records live, relative to the DATA root — spec 084 §4's own second
# column, which until now existed only in the spec.
#
# The registry carries it because the validator has to walk SOMETHING, and walking
# `agent-memory/` + `ops/` entire — which is what it did — is a walk far wider than the
# contract it enforces. Measured 2026-09-15 on this instance: that walk reaches 908 files
# while these locations hold 581, so 327 files were being judged against a schema that
# never claimed them, at ERROR severity. An instrument whose scope exceeds its contract
# does not report more; it reports noise, and noise is why nothing ran it.
#
# Keyed identically to PAGE_TYPES and gated by a test that the two key sets are equal, so
# a type cannot be added in one place and forgotten in the other. A location that does not
# exist is NOT skipped quietly: `validate_tree` reports it, because a contract naming a
# place the corpus does not have is a fact about the contract, and five of these ten were
# written before spec 086 re-homed feedback and spec 103 moved the trees.
PAGE_LOCATIONS: dict[str, tuple[str, ...]] = {
    "spec": ("ops/specs",),
    "session": ("agent-memory/advisors/sessions",),
    "checkpoint": ("agent-memory/advisors/checkpoints",),
    "decision": ("agent-memory/advisors/decisions", "ops/decisions"),
    "mention": ("agent-memory/advisors/mentions",),
    "feedback": ("agent-memory/advisors/feedback",),
    "handoff": ("ops/handoffs",),
    "retro": ("ops/retros",),
    "open-question": ("ops/open-questions",),
    "meeting": ("ops/meetings",),
}

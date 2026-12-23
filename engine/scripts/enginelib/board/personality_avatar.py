"""enginelib.board.personality_avatar — `memory/avatar.yaml` + 1-line pointer in `personality.md`.

`memory/personality.md` is loaded into every advisor session, so the full SVG-1 YAML
recipe lives next to it in `memory/avatar.yaml` (single source of truth), while
`personality.md` carries only a compact 1-line `## Avatar` pointer.

An advisor makes its own avatar. Nothing here invents one: with no file there is no avatar, and
the room shows an empty outline.
"""
from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from enginelib import paths
from enginelib.board.avatar_compose import validate_custom_layer_svg
from enginelib.board.files import BoardDamagedError, atomic_write_text, explain
from enginelib.board.models import AvatarRef, CustomLayerSpec
from enginelib.board.svg1_recipe import ModularSvgRecipe, missing_traits
from enginelib.lock import lock_path_for, with_lock

_CARD_ROW_RE = re.compile(r"^\|\s*\*\*(?P<field>[^*]+)\*\*\s*\|(?P<value>[^|]*)\|\s*$")
_AVATAR_SECTION_RE = re.compile(
    r"(?m)^## Avatar\s*\n(?:.*?\n)*?(?=^## |\Z)"
)


def _skills_base(data_root: Path) -> Path:
    return Path(data_root) / ".claude" / "skills"


def find_personality_path(advisor_id: str, data_root: Path) -> Path:
    """Resolve `memory/personality.md` across `conclave-<id>` and legacy `team.<id>`."""
    skill_dir = paths.advisor_skill_dir(
        advisor_id,
        skills_base=_skills_base(data_root),
        artifact="memory/personality.md",
    )
    return skill_dir / "memory" / "personality.md"


def find_avatar_yaml_path(advisor_id: str, data_root: Path) -> Path:
    """Resolve `memory/avatar.yaml` next to `memory/personality.md`."""
    base = _skills_base(data_root)
    skill_dir = paths.advisor_skill_dir(advisor_id, skills_base=base, artifact="memory/avatar.yaml")
    if (skill_dir / "memory" / "avatar.yaml").exists():
        return skill_dir / "memory" / "avatar.yaml"
    persona_dir = paths.advisor_skill_dir(
        advisor_id, skills_base=base, artifact="memory/personality.md"
    )
    return persona_dir / "memory" / "avatar.yaml"


def read_identity_card(text: str) -> dict[str, str]:
    """Parse `| **Field** | Value |` rows from `personality.md`."""
    rows: dict[str, str] = {}
    for line in text.splitlines():
        m = _CARD_ROW_RE.match(line)
        if m:
            rows[m.group("field").strip()] = m.group("value").strip()
    return rows


def _pointer_line(avatar: AvatarRef) -> str:
    n_custom = len(avatar.custom_layers)
    custom_note = (
        f", +{n_custom} custom layer{'s' if n_custom != 1 else ''}" if n_custom else ""
    )
    if avatar.format == "custom" and avatar.path:
        return (
            f"`memory/avatar.yaml` — custom (`{avatar.path}`{custom_note}). "
            "Edit via `engine avatar assign`."
        )
    recipe = avatar.recipe or {}
    return (
        f"`memory/avatar.yaml` — SVG-1 (`{recipe['outfit']}`, `{recipe['prop']}`{custom_note}). "
        "Edit via `engine avatar init` / `layer-add`."
    )


def _update_personality_pointer(personality_path: Path, avatar: AvatarRef) -> None:
    if not personality_path.is_file():
        return
    with with_lock(lock_path_for(personality_path)):
        text = personality_path.read_text(encoding="utf-8")
        section = f"## Avatar\n\n{_pointer_line(avatar)}\n"
        if _AVATAR_SECTION_RE.search(text):
            updated = _AVATAR_SECTION_RE.sub(section + "\n", text, count=1)
        else:
            sep = "\n\n" if not text.endswith("\n\n") else ""
            if text.endswith("\n") and not text.endswith("\n\n"):
                sep = "\n"
            updated = text + sep + section
        if updated != text:
            atomic_write_text(personality_path, updated)


def read_avatar_file(path: Path) -> AvatarRef | None:
    """`None` when absent; `BoardDamagedError` when an advisor's file cannot be understood.

    It is hand-edited, so mistakes are expected, and a mistake must not read as "no avatar".
    """
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise BoardDamagedError(path, " ".join(str(exc).split())) from None
    if not isinstance(raw, dict):
        raise BoardDamagedError(path, "not a YAML mapping")
    try:
        recipe = raw.get("recipe")
        ref = AvatarRef(
            format=raw.get("format", "modular_svg"),
            id=str(raw.get("id") or "") or None,
            display_name=str(raw.get("display_name") or "") or None,
            custom_layers=[
                CustomLayerSpec.model_validate(entry) for entry in raw.get("custom_layers") or []
            ],
            persisted=True,
            schema_version=raw.get("schema_version", 1),
        )
        if ref.format == "modular_svg":
            ref.recipe = checked_recipe(recipe)
        else:
            ref.path = str(raw.get("path") or "") or None
    except (TypeError, ValueError) as exc:
        raise BoardDamagedError(path, explain(exc)) from None
    return ref


def checked_recipe(recipe: Any) -> dict[str, Any]:
    """The recipe, validated. Names every missing trait at once and fills in none of them."""
    if not isinstance(recipe, dict):
        raise ValueError("recipe is missing")
    missing = missing_traits(recipe)
    if missing:
        raise ValueError(f"not chosen yet: {', '.join(missing)}")
    return ModularSvgRecipe.model_validate(recipe).model_dump()


def write_avatar_file(advisor_id: str, data_root: Path, avatar: AvatarRef) -> Path:
    """Atomically write `memory/avatar.yaml` and refresh the 1-line pointer in `personality.md`."""
    avatar_path = find_avatar_yaml_path(advisor_id, data_root)
    read_avatar_file(avatar_path)  # refuses to write over a file it cannot read
    payload: dict[str, Any] = {
        "schema_version": avatar.schema_version,
        "id": avatar.id or f"{advisor_id}-modular",
        "format": avatar.format,
    }
    if avatar.display_name:
        payload["display_name"] = avatar.display_name
    if avatar.format == "modular_svg":
        recipe_dict = checked_recipe(avatar.recipe)
        payload["recipe"] = recipe_dict
        avatar = avatar.model_copy(update={"recipe": recipe_dict, "persisted": True})
    elif avatar.path:
        payload["path"] = avatar.path

    if avatar.custom_layers:
        payload["custom_layers"] = [
            layer.model_dump(exclude_none=True) for layer in avatar.custom_layers
        ]

    rendered = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    with with_lock(lock_path_for(avatar_path)):
        atomic_write_text(avatar_path, rendered)

    personality_path = find_personality_path(advisor_id, data_root)
    _update_personality_pointer(personality_path, avatar)
    return avatar_path


def resolve_advisor_avatar_readonly(
    advisor_id: str, data_root: Path
) -> tuple[AvatarRef, dict[str, str]]:
    """Read `memory/avatar.yaml` + identity card metadata. Writes nothing and invents nothing."""
    p_path = find_personality_path(advisor_id, data_root)
    card: dict[str, str] = {}
    if p_path.is_file():
        try:
            card = read_identity_card(p_path.read_text(encoding="utf-8"))
        except OSError:
            card = {}

    av_path = find_avatar_yaml_path(advisor_id, data_root)
    error: str | None = None
    try:
        existing = read_avatar_file(av_path)
        if existing is not None:
            return existing, card
    except BoardDamagedError as exc:
        error = str(exc)

    return AvatarRef(persisted=False, error=error), card


def resolve_custom_layers(
    advisor_id: str,
    data_root: Path,
    avatar: AvatarRef,
    *,
    problems: list[str] | None = None,
) -> list[tuple[CustomLayerSpec, str]]:
    """Resolve and validate `custom_layers` SVG fragments jailed inside `memory/`.

    A layer that cannot be used is left out; pass `problems` to learn which and why.
    """
    skipped = problems if problems is not None else []
    if not avatar.custom_layers:
        return []
    av_path = find_avatar_yaml_path(advisor_id, data_root)
    memory_root = av_path.parent.resolve()
    resolved: list[tuple[CustomLayerSpec, str]] = []
    for spec in avatar.custom_layers:
        name = spec.file or f"inline {spec.layer}"
        fragment = spec.svg or ""
        if not fragment and spec.file:
            target = (memory_root / spec.file.strip()).resolve()
            if not target.is_relative_to(memory_root) or target.suffix.lower() != ".svg":
                skipped.append(f"layer {name}: must be an .svg inside memory/")
                continue
            try:
                fragment = target.read_text(encoding="utf-8")
            except (OSError, ValueError) as exc:
                skipped.append(f"layer {name}: {explain(exc)}")
                continue
        errors = validate_custom_layer_svg(fragment)
        if errors:
            skipped.append(f"layer {name}: {'; '.join(errors)}")
            continue
        resolved.append((spec, fragment))
    return resolved


def retire_avatar(
    advisor_id: str, data_root: Path, backup_root: Path, *, now: datetime
) -> Path | None:
    """Move the avatar out of the project and drop its pointer. Returns the backup, if any.

    The backup lives outside the project on purpose: an old face lying in `memory/` is a
    prototype for the next one. The file is moved unread, so a damaged one can be retired too.
    """
    avatar_path = find_avatar_yaml_path(advisor_id, data_root)
    pack = Path(data_root) / "agent-memory" / "advisors" / "avatars" / advisor_id
    found = [p for p in (avatar_path, avatar_path.parent / "avatar-layers", pack) if p.exists()]
    if not found:
        return None
    backup = Path(backup_root) / f"{advisor_id}-{now:%Y%m%dT%H%M%SZ}"
    backup.mkdir(parents=True)
    for source in found:
        name = "pack" if source == pack else source.name
        shutil.move(str(source), str(backup / name))
    personality_path = find_personality_path(advisor_id, data_root)
    if personality_path.is_file():
        with with_lock(lock_path_for(personality_path)):
            text = personality_path.read_text(encoding="utf-8")
            updated = _AVATAR_SECTION_RE.sub("", text, count=1).rstrip("\n") + "\n"
            if updated != text:
                atomic_write_text(personality_path, updated)
    return backup

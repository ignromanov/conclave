"""enginelib.board.personality_avatar — `memory/avatar.yaml` + 1-line pointer in `personality.md`.

`memory/personality.md` is loaded into every advisor session, so the full SVG-1 YAML
recipe lives next to it in `memory/avatar.yaml` (single source of truth), while
`personality.md` carries only a compact 1-line `## Avatar` pointer.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from enginelib import paths
from enginelib.board.avatar_compose import validate_custom_layer_svg
from enginelib.board.files import BoardDamagedError, atomic_write_text, explain
from enginelib.board.models import AvatarRef, CustomLayerSpec
from enginelib.board.svg1_recipe import ModularSvgRecipe, seed_modular_svg_recipe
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
    outfit = recipe.get("outfit", "chore-jacket")
    prop = recipe.get("prop", "notebook")
    return (
        f"`memory/avatar.yaml` — SVG-1 (`{outfit}`, `{prop}`{custom_note}). "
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

    It is hand-edited, so mistakes are expected — and answering one with `None` made the next
    session start cast a new face over the drawn one.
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
        )
        if ref.format == "modular_svg":
            if recipe is not None:
                ref.recipe = ModularSvgRecipe.model_validate(recipe).model_dump()
        else:
            ref.path = str(raw.get("path") or "") or None
    except (TypeError, ValueError) as exc:
        raise BoardDamagedError(path, explain(exc)) from None
    return ref


def write_avatar_file(advisor_id: str, data_root: Path, avatar: AvatarRef) -> Path:
    """Atomically write `memory/avatar.yaml` and refresh the 1-line pointer in `personality.md`."""
    avatar_path = find_avatar_yaml_path(advisor_id, data_root)
    read_avatar_file(avatar_path)  # refuses to write over a file it cannot read
    payload: dict[str, Any] = {
        "schema_version": 1,
        "id": avatar.id or f"{advisor_id}-modular",
        "format": avatar.format,
    }
    if avatar.display_name:
        payload["display_name"] = avatar.display_name
    if avatar.format == "modular_svg":
        recipe_dict = (
            ModularSvgRecipe.model_validate(avatar.recipe).model_dump()
            if avatar.recipe is not None
            else seed_modular_svg_recipe(advisor_id).model_dump()
        )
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


def collect_team_recipes(data_root: Path, *, exclude: str | None = None) -> list[dict[str, Any]]:
    """Collect existing `modular_svg` recipes across teammates in this project."""
    base = _skills_base(data_root)
    if not base.is_dir():
        return []
    recipes: list[dict[str, Any]] = []
    for bare_id, _skill_md in paths.iter_advisor_skills(base):
        if exclude and bare_id == exclude:
            continue
        av_path = find_avatar_yaml_path(bare_id, data_root)
        try:
            ref = read_avatar_file(av_path)
        except BoardDamagedError:
            continue  # one advisor's typo is not a teammate's problem
        if ref and ref.format == "modular_svg" and ref.recipe:
            recipes.append(ref.recipe)
    return recipes


def ensure_personality_avatar(
    advisor_id: str,
    data_root: Path,
    *,
    role: str = "",
    color: str = "",
    avatar: AvatarRef | None = None,
) -> tuple[AvatarRef, bool]:
    """Return existing `memory/avatar.yaml` or create a teammate-distinct SVG-1 file + pointer."""
    av_path = find_avatar_yaml_path(advisor_id, data_root)
    if avatar is None:
        existing = read_avatar_file(av_path)
        if existing is not None:
            return existing, False

    if avatar is None:
        p_path = find_personality_path(advisor_id, data_root)
        card: dict[str, str] = {}
        if p_path.is_file():
            card = read_identity_card(p_path.read_text(encoding="utf-8"))
        eff_role = role or card.get("Role", "")
        eff_color = color or card.get("Color", "")
        name = card.get("Name") or advisor_id
        teammates = collect_team_recipes(data_root, exclude=advisor_id)
        recipe = seed_modular_svg_recipe(
            advisor_id, role=eff_role, color=eff_color, existing=teammates
        )
        avatar = AvatarRef(
            format="modular_svg",
            id=f"{advisor_id}-modular",
            display_name=f"{name} (SVG-1)",
            recipe=recipe.model_dump(),
            persisted=True,
        )

    write_avatar_file(advisor_id, data_root, avatar)
    return avatar.model_copy(update={"persisted": True}), True


def resolve_advisor_avatar_readonly(
    advisor_id: str, data_root: Path
) -> tuple[AvatarRef, dict[str, str]]:
    """Read `memory/avatar.yaml` + identity card metadata without writing any git-tracked file."""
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

    recipe = seed_modular_svg_recipe(
        advisor_id,
        role=card.get("Role", ""),
        color=card.get("Color", ""),
        existing=collect_team_recipes(data_root, exclude=advisor_id),
    )
    fallback = AvatarRef(
        format="modular_svg",
        id=f"{advisor_id}-modular",
        display_name=f"{card.get('Name') or advisor_id} (SVG-1)",
        recipe=recipe.model_dump(),
        persisted=False,
        error=error,
    )
    return fallback, card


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


def backfill_missing_avatars(
    data_root: Path, *, only_advisor: str | None = None
) -> list[str]:
    """Create `memory/avatar.yaml` + 1-line pointer for advisors missing one."""
    base = _skills_base(data_root)
    if not base.is_dir():
        return []
    created: list[str] = []
    if only_advisor:
        p_path = find_personality_path(only_advisor, data_root)
        if p_path.is_file():
            _, was_created = ensure_personality_avatar(only_advisor, data_root)
            if was_created:
                created.append(only_advisor)
        return created

    for bare_id, _skill_md in paths.iter_advisor_skills(base):
        p_path = find_personality_path(bare_id, data_root)
        if not p_path.is_file():
            continue
        _, was_created = ensure_personality_avatar(bare_id, data_root)
        if was_created:
            created.append(bare_id)
    return created

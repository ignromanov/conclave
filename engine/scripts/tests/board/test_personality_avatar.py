"""Tests for Task 3: `memory/avatar.yaml` + 1-line pointer in `memory/personality.md`."""
from __future__ import annotations

from pathlib import Path

from enginelib.board.models import AvatarRef
from enginelib.board.personality_avatar import (
    backfill_missing_avatars,
    ensure_personality_avatar,
    find_avatar_yaml_path,
    read_avatar_file,
    resolve_advisor_avatar_readonly,
    write_avatar_file,
)
from enginelib.board.svg1_recipe import seed_modular_svg_recipe


def _write_persona(data_root: Path, advisor: str, *, prefix: str = "conclave-", role: str = "CTO", color: str = "blue") -> Path:
    p = data_root / ".claude" / "skills" / f"{prefix}{advisor}" / "memory" / "personality.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    skill = p.parents[1] / "SKILL.md"
    skill.write_text(f"---\nname: {prefix}{advisor}\n---\n", encoding="utf-8")
    content = (
        f"# {advisor} — Personality\n\n"
        "## Background\n\nExperienced advisor.\n\n"
        "## Identity card\n\n"
        "| Field | Value |\n|---|---|\n"
        f"| **Name** | {advisor.title()} |\n"
        f"| **Role** | {role} |\n"
        f"| **Color** | {color} |\n"
    )
    p.write_text(content, encoding="utf-8")
    return p


def test_write_avatar_file_writes_yaml_and_one_line_pointer_preserving_prose(tmp_path: Path) -> None:
    p_path = _write_persona(tmp_path, "kai-cto", role="CTO", color="blue")
    original = p_path.read_text(encoding="utf-8")
    recipe = seed_modular_svg_recipe("kai-cto", role="CTO", color="blue", overrides={"prop": "blueprint"})

    av_path = write_avatar_file(
        "kai-cto",
        tmp_path,
        AvatarRef(format="modular_svg", id="kai-cto-modular", recipe=recipe.model_dump()),
    )
    assert av_path.name == "avatar.yaml"
    assert av_path.is_file()
    loaded = read_avatar_file(av_path)
    assert loaded is not None and loaded.recipe is not None
    assert loaded.recipe["prop"] == "blueprint"

    updated = p_path.read_text(encoding="utf-8")
    assert updated.startswith(original)
    assert "## Avatar" in updated
    assert "memory/avatar.yaml" in updated
    assert "blueprint" in updated
    assert "#202326" not in updated  # no bloated YAML/hex inlined in personality.md


def test_write_avatar_file_updates_pointer_in_place(tmp_path: Path) -> None:
    p_path = _write_persona(tmp_path, "lumen-cro", role="Growth", color="emerald")
    r1 = seed_modular_svg_recipe("lumen-cro", overrides={"prop": "lens"})
    write_avatar_file("lumen-cro", tmp_path, AvatarRef(format="modular_svg", recipe=r1.model_dump()))
    r2 = seed_modular_svg_recipe("lumen-cro", overrides={"prop": "lamp"})
    write_avatar_file("lumen-cro", tmp_path, AvatarRef(format="modular_svg", recipe=r2.model_dump()))

    text = p_path.read_text(encoding="utf-8")
    assert text.count("## Avatar") == 1
    assert "lamp" in text
    assert "lens" not in text


def test_personality_avatar_resolves_legacy_team_dot_layout(tmp_path: Path) -> None:
    _write_persona(tmp_path, "legacy-adv", prefix="team.", role="Privacy", color="red")
    av_path = find_avatar_yaml_path("legacy-adv", tmp_path)
    assert "team.legacy-adv" in str(av_path)
    ref, created = ensure_personality_avatar("legacy-adv", tmp_path)
    assert created is True
    assert av_path.is_file()
    assert ref.recipe is not None


def test_backfill_creates_distinct_avatars_for_existing_advisors(tmp_path: Path) -> None:
    _write_persona(tmp_path, "adv-one", role="Growth", color="emerald")
    _write_persona(tmp_path, "adv-two", role="Growth", color="emerald")

    created = backfill_missing_avatars(tmp_path)
    assert sorted(created) == ["adv-one", "adv-two"]
    r1 = read_avatar_file(find_avatar_yaml_path("adv-one", tmp_path))
    r2 = read_avatar_file(find_avatar_yaml_path("adv-two", tmp_path))
    assert r1 is not None and r2 is not None and r1.recipe and r2.recipe
    assert (r1.recipe["prop"], r1.recipe["outfit"], r1.recipe["hair"]) != (
        r2.recipe["prop"], r2.recipe["outfit"], r2.recipe["hair"]
    )
    # Second run is a no-op
    assert backfill_missing_avatars(tmp_path) == []


def test_resolve_advisor_avatar_readonly_never_writes(tmp_path: Path) -> None:
    _write_persona(tmp_path, "ghost-adv", role="CTO", color="blue")
    ref, card = resolve_advisor_avatar_readonly("ghost-adv", tmp_path)
    assert ref.persisted is False
    assert card["Role"] == "CTO"
    assert not find_avatar_yaml_path("ghost-adv", tmp_path).exists()

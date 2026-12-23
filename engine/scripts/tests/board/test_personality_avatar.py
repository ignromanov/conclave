"""Tests for Task 3: `memory/avatar.yaml` + 1-line pointer in `memory/personality.md`."""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from enginelib.board.look import unmade_parts
from enginelib.board.models import AvatarRef, BoardTheme
from enginelib.board.personality_avatar import (
    find_avatar_yaml_path,
    read_avatar_file,
    resolve_advisor_avatar_readonly,
    retire_avatar,
    write_avatar_file,
)
from enginelib.board.svg1_recipe import TRAITS
from tests.board.sample_look import recipe as full_recipe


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

    av_path = write_avatar_file(
        "kai-cto",
        tmp_path,
        AvatarRef(format="modular_svg", id="kai-cto-modular", recipe=full_recipe(prop="blueprint")),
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
    write_avatar_file("lumen-cro", tmp_path, AvatarRef(format="modular_svg", recipe=full_recipe(prop="lens")))
    write_avatar_file("lumen-cro", tmp_path, AvatarRef(format="modular_svg", recipe=full_recipe(prop="lamp")))

    text = p_path.read_text(encoding="utf-8")
    assert text.count("## Avatar") == 1
    assert "lamp" in text
    assert "lens" not in text


def test_personality_avatar_resolves_legacy_team_dot_layout(tmp_path: Path) -> None:
    _write_persona(tmp_path, "legacy-adv", prefix="team.", role="Privacy", color="red")
    av_path = find_avatar_yaml_path("legacy-adv", tmp_path)
    assert "team.legacy-adv" in str(av_path)
    write_avatar_file("legacy-adv", tmp_path, AvatarRef(recipe=full_recipe()))
    assert av_path.is_file()


def test_without_a_file_there_is_no_avatar_and_nothing_is_written(tmp_path: Path) -> None:
    _write_persona(tmp_path, "ghost-adv", role="CTO", color="blue")
    ref, card = resolve_advisor_avatar_readonly("ghost-adv", tmp_path)
    assert (ref.persisted, ref.recipe, ref.error) == (False, None, None)
    assert card["Role"] == "CTO"
    assert not find_avatar_yaml_path("ghost-adv", tmp_path).exists()


def test_every_missing_trait_is_named_and_none_is_filled_in(tmp_path: Path) -> None:
    _write_persona(tmp_path, "kai-cto")
    with pytest.raises(ValueError, match="not chosen yet") as caught:
        write_avatar_file("kai-cto", tmp_path, AvatarRef(recipe={"hair": "buzz"}))
    named = str(caught.value).split(": ")[1].split(", ")
    assert sorted([*named, "hair"]) == sorted(TRAITS)
    assert not find_avatar_yaml_path("kai-cto", tmp_path).exists()


def test_retired_avatar_leaves_the_project_whole_even_when_damaged(tmp_path: Path) -> None:
    root = tmp_path / "data"
    persona = _write_persona(root, "kai-cto")
    before = persona.read_text(encoding="utf-8")
    path = write_avatar_file("kai-cto", root, AvatarRef(recipe=full_recipe()))
    layers = path.parent / "avatar-layers"
    layers.mkdir()
    (layers / "cape.svg").write_text("<g/>", encoding="utf-8")
    pack = root / "agent-memory" / "advisors" / "avatars" / "kai-cto"
    pack.mkdir(parents=True)
    path.write_text("recipe: {hair: [", encoding="utf-8")

    now = datetime(2026, 1, 2, tzinfo=UTC)
    backup = retire_avatar("kai-cto", root, tmp_path / "backups", now=now)
    assert backup is not None
    assert sorted(p.name for p in backup.iterdir()) == ["avatar-layers", "avatar.yaml", "pack"]
    assert (backup / "avatar.yaml").read_text(encoding="utf-8") == "recipe: {hair: ["
    assert not (path.exists() or layers.exists() or pack.exists())
    assert persona.read_text(encoding="utf-8") == before
    assert retire_avatar("kai-cto", root, tmp_path / "backups", now=now) is None


def test_unmade_parts_tell_an_own_look_from_a_given_one(tmp_path: Path) -> None:
    _write_persona(tmp_path, "kai-cto")
    own = BoardTheme(surface="kraft", motto="Mine")
    assert unmade_parts("kai-cto", tmp_path, BoardTheme()) == ["no avatar", "bare board"]
    path = write_avatar_file("kai-cto", tmp_path, AvatarRef(recipe=full_recipe()))
    assert unmade_parts("kai-cto", tmp_path, own) == []

    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("schema_version: 2", "schema_version: 1"), encoding="utf-8")
    given = BoardTheme(
        surface="cork", frame="walnut", fastener="pin", lettering="serif", accent="#2f5d8c"
    )
    assert all("older engine" in part for part in unmade_parts("kai-cto", tmp_path, given))
    assert len(unmade_parts("kai-cto", tmp_path, given)) == 2

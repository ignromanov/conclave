"""Tests for Task 3: 16-state fallback, strict SVG-1 recipe schema, pack validator & slicer."""
from __future__ import annotations

import builtins
from pathlib import Path

import pytest

from enginelib.board.avatar import FALLBACK_CHAINS, resolve_pose, validate_pack
from enginelib.board.slicer import slice_sheet
from enginelib.board.state import CANONICAL_STATES
from enginelib.board.svg1_recipe import ModularSvgRecipe, seed_modular_svg_recipe


def test_error_fallback_chain_passes_through_stuck_and_thinking() -> None:
    for state in CANONICAL_STATES:
        assert state in FALLBACK_CHAINS
    assert FALLBACK_CHAINS["error"] == ("stuck", "thinking", "idle")


def test_strict_svg1_recipe_rejects_unknown_trait_and_bad_hex() -> None:
    with pytest.raises(ValueError):
        ModularSvgRecipe(hair="spiky-anime")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ModularSvgRecipe(accent="not-a-hex")
    valid = ModularSvgRecipe(hair="wavy-mid", outfit="chore-jacket", prop="lamp")
    assert valid.hair_color.startswith("#")


def test_seed_modular_svg_recipe_deterministic_with_overrides() -> None:
    r1 = seed_modular_svg_recipe("lumen-cro", role="Growth & Monetization", color="emerald")
    r2 = seed_modular_svg_recipe("lumen-cro", role="Growth & Monetization", color="emerald")
    assert r1 == r2

    r_other = seed_modular_svg_recipe(
        "iris-cro", role="Growth & Monetization", color="emerald", existing=[r1.model_dump()]
    )
    assert r_other.prop != r1.prop or r_other.outfit != r1.outfit

    r_ov = seed_modular_svg_recipe("lumen-cro", overrides={"prop": "lamp", "hair": "wavy-mid"})
    assert r_ov.prop == "lamp"
    assert r_ov.hair == "wavy-mid"


def test_validate_pack_rejects_sprite_sheet_traversal_oversize_and_bad_svg(tmp_path: Path) -> None:
    ss = tmp_path / "sheet"
    ss.mkdir()
    (ss / "avatar.yaml").write_text("format: sprite_sheet\n", encoding="utf-8")
    assert any("slice-sheet" in e for e in validate_pack(ss))

    trav = tmp_path / "trav"
    trav.mkdir()
    (trav / "avatar.yaml").write_text(
        "format: raster\nstates:\n  idle: ../secret.png\n", encoding="utf-8"
    )
    assert validate_pack(trav)

    bad_magic = tmp_path / "magic"
    (bad_magic / "poses").mkdir(parents=True)
    (bad_magic / "poses" / "idle.png").write_bytes(b"not a png at all")
    (bad_magic / "avatar.yaml").write_text(
        "format: raster\nstates:\n  idle: poses/idle.png\n", encoding="utf-8"
    )
    assert any("magic" in e for e in validate_pack(bad_magic))

    bad_svg = tmp_path / "badsvg"
    (bad_svg / "poses").mkdir(parents=True)
    (bad_svg / "poses" / "idle.svg").write_text(
        "<svg><script>alert(1)</script></svg>", encoding="utf-8"
    )
    (bad_svg / "avatar.yaml").write_text(
        "format: svg\nstates:\n  idle: poses/idle.svg\n", encoding="utf-8"
    )
    assert any("script" in e for e in validate_pack(bad_svg))


def test_resolve_pose_falls_back_through_error_chain(tmp_path: Path) -> None:
    from enginelib.board.avatar import AvatarManifest

    m = AvatarManifest(
        format="raster",
        id="demo",
        states={"idle": "poses/idle.webp", "thinking": "poses/thinking.webp"},
    )
    state, rel = resolve_pose(m, "error")
    assert state == "thinking"
    assert rel == "poses/thinking.webp"


def test_slice_sheet_raises_clear_hint_when_pillow_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("No module named 'PIL'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(RuntimeError, match="media"):
        slice_sheet(
            tmp_path / "sheet.png",
            cols=2,
            rows=1,
            mapping={"idle": (0, 0)},
            out_dir=tmp_path / "out",
            pack_id="demo",
        )


def test_slice_sheet_flood_fill_preserves_inner_white_shirt(tmp_path: Path) -> None:
    PIL = pytest.importorskip("PIL.Image")
    sheet = PIL.new("RGB", (40, 20), (255, 255, 255))
    # Left cell: dark outline enclosing a white shirt rectangle
    for x in range(4, 16):
        sheet.putpixel((x, 4), (20, 20, 20))
        sheet.putpixel((x, 15), (20, 20, 20))
    for y in range(4, 16):
        sheet.putpixel((4, y), (20, 20, 20))
        sheet.putpixel((15, y), (20, 20, 20))
    sheet_path = tmp_path / "sheet.png"
    sheet.save(sheet_path)

    out_dir = slice_sheet(
        sheet_path,
        cols=2,
        rows=1,
        mapping={"idle": (0, 0), "working": (1, 0)},
        out_dir=tmp_path / "pack",
        pack_id="demo",
        key_color="#FFFFFF",
        tolerance=10,
        flood_fill=True,
    )
    assert validate_pack(out_dir) == []
    sliced = PIL.open(out_dir / "poses" / "idle.webp").convert("RGBA")
    assert sliced.getpixel((0, 0))[3] == 0  # outer background keyed out
    assert sliced.getpixel((10, 10))[3] == 255  # inner white shirt preserved

"""Tests for freeform custom SVG avatar layers and local visual PNG rendering (Spec 123)."""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from engine.avatar_render import rasterize_svg_to_png, render_base_svg1
from enginelib.board.avatar import has_valid_raster_magic
from enginelib.board.avatar_compose import (
    add_calibration_grid,
    apply_custom_layers,
    validate_custom_layer_svg,
)
from enginelib.board.models import AvatarRef, CustomLayerSpec
from enginelib.board.personality_avatar import write_avatar_file
from tests.board.sample_look import recipe
from tests.cmd.helpers import run_engine


def _setup_project(tmp_path: Path, advisor: str = "kai-cto") -> Path:
    data_root = tmp_path / "proj" / ".conclave"
    sk = data_root / ".claude" / "skills" / f"conclave-{advisor}"
    (sk / "memory").mkdir(parents=True)
    (data_root / "roster.yaml").write_text("project:\n  name: Demo\n", encoding="utf-8")
    (sk / "SKILL.md").write_text(f"---\nname: conclave-{advisor}\n---\n", encoding="utf-8")
    (sk / "memory" / "personality.md").write_text(
        f"# {advisor}\n\n## Identity card\n\n| Field | Value |\n|---|---|\n"
        f"| **Name** | Kai |\n| **Role** | CTO |\n| **Color** | blue |\n",
        encoding="utf-8",
    )
    write_avatar_file(advisor, data_root, AvatarRef(recipe=recipe()))
    return data_root


def test_kit_draws_an_empty_outline_for_nobody_and_refuses_a_recipe_with_gaps() -> None:
    drawings = {render_base_svg1(None, state, "t").split(">", 1)[1] for state in ("working", "error")}
    assert len(drawings) == 1, "the outline is the same in every state"
    with pytest.raises(RuntimeError, match="missing or unknown .*hair"):
        render_base_svg1({"prop": "key"}, "working", "t")


def test_a_layer_on_an_empty_chest_is_drawn() -> None:
    base = render_base_svg1(recipe(accessory="none", lapel_pin="none"), "working", "t")
    layers = [(CustomLayerSpec(layer="chest"), '<path id="badge" d="M0 0h9"/>')]
    assert 'id="badge"' in apply_custom_layers(base, layers, state="working")


def test_apply_custom_layers_overlay_under_replace_and_state_filter() -> None:
    base = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 360">'
        '<g id="u-figure">'
        '<g data-layer="back-hair"><path id="bh"/></g>'
        '<g data-layer="torso"><g><rect id="orig-torso"/></g></g>'
        '<g data-layer="front-arms"><path id="fa"/></g>'
        "</g></svg>"
    )
    layers = [
        (CustomLayerSpec(layer="under-figure", mode="overlay"), '<circle id="wing" fill="{{accent}}"/>'),
        (CustomLayerSpec(layer="torso", mode="replace"), '<path id="custom-coat" fill="{{jacket}}"/>'),
        (CustomLayerSpec(layer="overlay", mode="overlay", states=["eureka"]), '<line id="spark"/>'),
    ]
    pal = {"accent": "#2f5d8c", "jacket": "#5b636a"}

    working = apply_custom_layers(base, layers, state="working", palette=pal)
    assert 'id="wing" fill="#2f5d8c"' in working
    assert working.index('id="wing"') < working.index('data-layer="back-hair"')
    assert 'id="orig-torso"' not in working
    assert 'id="custom-coat" fill="#5b636a"' in working
    assert 'id="spark"' not in working

    eureka = apply_custom_layers(base, layers, state="eureka", palette=pal)
    assert 'id="spark"' in eureka
    assert eureka.index('data-layer="front-arms"') < eureka.index('id="spark"')

    gridded = add_calibration_grid(eureka)
    assert 'data-qa-grid="true"' in gridded
    assert "shoulders 122" in gridded


def test_custom_layer_validator_rejects_script_and_external_href() -> None:
    assert validate_custom_layer_svg("<g><path d='M0 0 L10 10'/></g>") == []
    assert any(
        "script" in e
        for e in validate_custom_layer_svg("<g><script>alert(1)</script></g>")
    )
    assert any(
        "external" in e
        for e in validate_custom_layer_svg('<g><image href="https://evil.example/a.png"/></g>')
    )
    assert any(
        "on*" in e
        for e in validate_custom_layer_svg('<rect width="10" height="10" onclick="x()"/>')
    )


def test_cli_layer_add_list_remove_and_pointer_update(tmp_path: Path) -> None:
    data_root = _setup_project(tmp_path)
    scripts_dir = Path(__file__).resolve().parents[2]
    env = {**os.environ, "CONCLAVE_AI_ROOT": str(data_root), "PYTHONPATH": str(scripts_dir)}

    cloak = (
        '<g stroke="{{ink}}" stroke-width="2">'
        '<path d="M82 122 Q120 144 158 122 L168 164 Q120 182 72 164 Z" fill="{{accent}}"/>'
        "</g>"
    )
    r_add = subprocess.run(
        [
            sys.executable, "-m", "engine",
            "avatar", "layer-add",
            "--advisor", "kai-cto",
            "--layer", "torso",
            "--mode", "overlay",
            "--name", "cloak-collar",
            "--stdin",
        ],
        input=cloak,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert r_add.returncode == 0, r_add.stderr
    assert Path(r_add.stdout.strip()).is_file()

    persona = data_root / ".claude" / "skills" / "conclave-kai-cto" / "memory" / "personality.md"
    assert "+1 custom layer" in persona.read_text(encoding="utf-8")

    r_list = run_engine(
        "avatar", "layers", "--advisor", "kai-cto", "--json",
        env={"CONCLAVE_AI_ROOT": str(data_root)},
    )
    assert r_list.returncode == 0, r_list.stderr
    listed = json.loads(r_list.stdout)
    assert len(listed) == 1
    assert listed[0]["file"] == "avatar-layers/cloak-collar.svg"

    r_rm = run_engine(
        "avatar", "layer-remove", "--advisor", "kai-cto", "--index", "1",
        env={"CONCLAVE_AI_ROOT": str(data_root)},
    )
    assert r_rm.returncode == 0, r_rm.stderr
    assert "+1 custom layer" not in persona.read_text(encoding="utf-8")


def test_cli_avatar_render_single_grid_and_contact_sheet_png(tmp_path: Path) -> None:
    data_root = _setup_project(tmp_path)
    scripts_dir = Path(__file__).resolve().parents[2]
    env = {**os.environ, "CONCLAVE_AI_ROOT": str(data_root), "PYTHONPATH": str(scripts_dir)}

    # Draw a custom cloak/cape behind shoulders + an eureka halo
    cloak = (
        '<g stroke="{{ink}}" stroke-width="2" stroke-linejoin="round">'
        '<path d="M84 122 Q120 144 156 122 L172 198 Q120 218 68 198 Z" fill="{{accent}}"/>'
        "</g>"
    )
    halo = (
        '<g stroke="{{secondary}}" stroke-width="3" stroke-linecap="round">'
        '<line x1="120" y1="16" x2="120" y2="32"/>'
        '<line x1="78" y1="28" x2="90" y2="42"/>'
        '<line x1="162" y1="28" x2="150" y2="42"/>'
        "</g>"
    )
    subprocess.run(
        [
            sys.executable, "-m", "engine", "avatar", "layer-add",
            "--advisor", "kai-cto", "--layer", "under-figure", "--name", "cape", "--stdin",
        ],
        input=cloak, capture_output=True, text=True, env=env, check=True,
    )
    subprocess.run(
        [
            sys.executable, "-m", "engine", "avatar", "layer-add",
            "--advisor", "kai-cto", "--layer", "overlay", "--name", "halo",
            "--states", "eureka", "--stdin",
        ],
        input=halo, capture_output=True, text=True, env=env, check=True,
    )

    def _render(out: Path, *extra: str) -> None:
        result = run_engine(
            "avatar", "render",
            "--advisor", "kai-cto",
            "--states", "working,sarcastic,eureka",
            "--grid",
            "--out", str(out),
            *extra,
            env={"CONCLAVE_AI_ROOT": str(data_root)},
        )
        assert result.returncode == 0, result.stderr

    out_svg = tmp_path / "sheet.svg"
    _render(out_svg, "--format", "svg")
    sheet = out_svg.read_text(encoding="utf-8")
    assert sheet.count("M84 122 Q120 144 156 122") == 3, "the cape is worn in every state"
    assert sheet.count('x1="120" y1="16"') == 1, "the halo belongs to eureka only"

    if not any(map(shutil.which, ("resvg", "rsvg-convert", "magick", "qlmanage"))):
        pytest.skip("no SVG rasterizer on this machine: the PNG half did not run")
    out_png = tmp_path / "sheet.png"
    _render(out_png)
    assert out_png.is_file()
    assert has_valid_raster_magic(out_png)
    assert out_png.stat().st_size > 2000


def _pixel(png: bytes, x: int, y: int) -> tuple[int, ...]:
    """One pixel, laid on white, of the 8-bit RGB(A) PNG that resvg and rsvg-convert write.

    rsvg-convert leaves the paper edge around the figure transparent; resvg paints it.
    """
    pos, data, width, channels = 8, b"", 0, 0
    while pos < len(png):
        size, kind = struct.unpack(">I4s", png[pos : pos + 8])
        body = png[pos + 8 : pos + 8 + size]
        if kind == b"IHDR":
            width, _height, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", body)
            assert (depth, interlace) == (8, 0) and color in (2, 6)
            channels = 4 if color == 6 else 3
        elif kind == b"IDAT":
            data += body
        pos += size + 12
    raw, stride = zlib.decompress(data), width * channels
    prev = bytearray(stride)
    for row in range(y + 1):
        start = row * (stride + 1)
        mode, line = raw[start], bytearray(raw[start + 1 : start + 1 + stride])
        for i in range(stride):
            a = line[i - channels] if i >= channels else 0
            b, c = prev[i], prev[i - channels] if i >= channels else 0
            p = a + b - c
            paeth = min((abs(p - a), 0, a), (abs(p - b), 1, b), (abs(p - c), 2, c))[2]
            line[i] = (line[i] + (0, a, b, (a + b) // 2, paeth)[mode]) & 255
        prev = line
    alpha = prev[x * channels + 3] if channels == 4 else 255
    return tuple(255 - (255 - v) * alpha // 255 for v in prev[x * channels : x * channels + 3])


def _contrast(one: tuple[int, ...], two: tuple[int, ...]) -> float:
    def luminance(rgb: tuple[int, ...]) -> float:
        lin = [v / 3294.6 if v <= 10 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    high, low = sorted((luminance(one), luminance(two)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_offline_figure_keeps_a_dark_face_apart_from_the_paper(tmp_path: Path) -> None:
    if not any(map(shutil.which, ("resvg", "rsvg-convert"))):
        pytest.skip("no resvg or rsvg-convert on this machine: nothing was rendered")
    svg = render_base_svg1(recipe(hair="bald", skin="#8a5638", ink="#22231f"), "offline", "t")
    png, _backend = rasterize_svg_to_png(svg, tmp_path / "offline.png", scale=1)
    forehead = _pixel(png.read_bytes(), 116, 68)
    paper = (255, 253, 249)
    assert _contrast(forehead, paper) >= 4, f"the face is washed out: {forehead}"


@pytest.mark.parametrize("bottoms", ["wide-culottes", "pleated-trousers", "cargo-pants", "midi-skirt"])
def test_bottoms_are_no_wider_than_the_shirt_at_the_waist(tmp_path: Path, bottoms: str) -> None:
    if not any(map(shutil.which, ("resvg", "rsvg-convert"))):
        pytest.skip("no resvg or rsvg-convert on this machine: nothing was rendered")
    slim = recipe(
        body_build="slim", outfit="turtleneck", bottoms=bottoms, pants="#ff00ff", ink="#22231f",
        accent="#b5472f", secondary="#d09a3a",
    )
    svg = render_base_svg1(slim, "eureka", "t")  # the left arm is up, so nothing hides the waist
    png, _backend = rasterize_svg_to_png(svg, tmp_path / "waist.png", scale=1)
    beside_the_shirt = _pixel(png.read_bytes(), 98, 206)
    # Paper under the tinted print shadow is 174 or more; cloth and its outline are 34 or less.
    assert min(beside_the_shirt) > 120, f"cloth sticks out past the shirt: {beside_the_shirt}"

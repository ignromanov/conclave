"""engine/avatar_render.py — local SVG-1 + custom-layer rendering & PNG rasterization.

Lives outside `enginelib/` because it shells out to `node` (for `svg1-kit.js`) and a local
SVG rasterizer (`resvg`, `rsvg-convert`, `magick`, or `qlmanage`) so advisors can visually
inspect what they drew.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from enginelib.board.avatar import load_manifest, resolve_pose
from enginelib.board.avatar_compose import (
    add_calibration_grid,
    apply_custom_layers,
    build_contact_sheet_svg,
)
from enginelib.board.personality_avatar import (
    resolve_advisor_avatar_readonly,
    resolve_custom_layers,
)

SHIPPED_KIT = Path(__file__).resolve().parents[2] / "assets" / "svg1-kit" / "svg1-kit.js"


def find_svg1_kit_path() -> Path:
    """Locate `svg1-kit.js`: `CONCLAVE_SVG1_KIT_PATH`, else the copy shipped with the engine."""
    env = os.environ.get("CONCLAVE_SVG1_KIT_PATH", "").strip()
    kit = Path(env) if env else SHIPPED_KIT
    if not kit.is_file():
        raise FileNotFoundError(f"svg1-kit.js not found at {kit}")
    return kit


def _node_binary() -> str:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("`node` is required to render SVG-1 via svg1-kit.js")
    return node


def render_base_svg1(
    recipe: dict[str, Any] | None,
    state: str,
    uid: str,
    *,
    kit_path: Path | None = None,
) -> str:
    """Invoke `renderModularSvg(recipe, state, uid)` via Node. No recipe draws an empty outline."""
    kit = (kit_path or find_svg1_kit_path()).resolve()
    kit_uri = "file://" + quote(str(kit))
    script = (
        f"import {{ renderModularSvg }} from {json.dumps(kit_uri)};\n"
        "let data = '';\n"
        "for await (const chunk of process.stdin) data += chunk;\n"
        "const { recipe, state, uid } = JSON.parse(data);\n"
        "process.stdout.write(renderModularSvg(recipe, state, uid));\n"
    )
    payload = json.dumps({"recipe": recipe, "state": state, "uid": uid})
    proc = subprocess.run(
        [_node_binary(), "--input-type=module", "-e", script],
        input=payload,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"svg1-kit render failed: {proc.stderr.strip()}")
    return proc.stdout


def render_advisor_svg(
    advisor_id: str,
    data_root: Path,
    *,
    state: str = "working",
    uid: str = "av",
    grid: bool = False,
    kit_path: Path | None = None,
) -> str:
    """Render an advisor's live SVG (SVG-1 + custom layers, or custom SVG pose)."""
    avatar, _card = resolve_advisor_avatar_readonly(advisor_id, data_root)
    if avatar.format in ("custom", "svg") and avatar.path:
        pack_dir = Path(avatar.path)
        if not pack_dir.is_absolute():
            pack_dir = Path(data_root) / pack_dir
        manifest = load_manifest(pack_dir)
        if manifest.format == "svg":
            _resolved_state, rel = resolve_pose(manifest, state)
            svg = (pack_dir / rel).read_text(encoding="utf-8")
            return add_calibration_grid(svg) if grid else svg
        if manifest.format != "modular_svg":
            raise ValueError(
                f"advisor {advisor_id!r} uses non-SVG format {manifest.format!r}; cannot render SVG"
            )
        recipe = manifest.recipe
    else:
        recipe = avatar.recipe

    base_svg = render_base_svg1(recipe, state, uid, kit_path=kit_path)
    resolved_layers = resolve_custom_layers(advisor_id, data_root, avatar)
    composed = apply_custom_layers(base_svg, resolved_layers, state=state, palette=recipe)
    return add_calibration_grid(composed) if grid else composed


def render_advisor_contact_sheet_svg(
    advisor_id: str,
    data_root: Path,
    *,
    states: list[str],
    grid: bool = False,
    cols: int = 3,
    kit_path: Path | None = None,
) -> str:
    """Render multiple states side-by-side into one studio contact sheet SVG."""
    cells: list[tuple[str, str]] = []
    for idx, st in enumerate(states):
        cell_svg = render_advisor_svg(
            advisor_id,
            data_root,
            state=st,
            uid=f"av_{idx}",
            grid=grid,
            kit_path=kit_path,
        )
        cells.append((st, cell_svg))
    return build_contact_sheet_svg(cells, cols=cols)


def rasterize_svg_to_png(
    svg: str,
    out_png: Path,
    *,
    scale: int = 2,
) -> tuple[Path, str]:
    """Rasterize an SVG string to PNG using the best available local backend."""
    target = Path(out_png)
    target.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="conclave-svg-") as tmp_dir:
        tmp = Path(tmp_dir)
        in_svg = tmp / "input.svg"
        in_svg.write_text(svg, encoding="utf-8")
        tmp_png = tmp / "output.png"

        resvg = shutil.which("resvg")
        if resvg:
            proc = subprocess.run(
                [resvg, "--zoom", str(scale), str(in_svg), str(tmp_png)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0 and tmp_png.is_file():
                os.replace(tmp_png, target)
                return target, "resvg"

        rsvg = shutil.which("rsvg-convert")
        if rsvg:
            proc = subprocess.run(
                [rsvg, "-z", str(scale), "-f", "png", "-o", str(tmp_png), str(in_svg)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0 and tmp_png.is_file():
                os.replace(tmp_png, target)
                return target, "rsvg-convert"

        magick = shutil.which("magick")
        if magick:
            density = 96 * max(1, scale)
            proc = subprocess.run(
                [magick, "-density", str(density), "-background", "none", str(in_svg), str(tmp_png)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0 and tmp_png.is_file():
                os.replace(tmp_png, target)
                return target, "magick"

        qlmanage = shutil.which("qlmanage")
        if qlmanage:
            proc = subprocess.run(
                [qlmanage, "-t", "-s", str(240 * max(1, scale) * 2), "-o", str(tmp), str(in_svg)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            ql_out = tmp / "input.svg.png"
            if proc.returncode == 0 and ql_out.is_file():
                os.replace(ql_out, target)
                return target, "qlmanage"

    raise RuntimeError(
        "no SVG rasterizer succeeded (tried resvg, rsvg-convert, magick, qlmanage). "
        "Install `resvg` or `librsvg`, or pass `--format svg`."
    )

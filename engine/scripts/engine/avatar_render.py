"""engine/avatar_render.py — local SVG-1 + custom-layer rendering & PNG rasterization.

Lives outside `enginelib/` because it shells out to `node` (for `svg1-kit.js`) and a local
SVG rasterizer (`resvg`, `rsvg-convert`, `magick`, or `qlmanage`) so advisors can visually
inspect what they drew.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yaml

from enginelib.board.avatar import MAX_SVG_POSE_BYTES, load_manifest, resolve_pose
from enginelib.board.avatar_compose import (
    add_calibration_grid,
    apply_custom_layers,
    build_contact_sheet_svg,
)
from enginelib.board.motion import motion_errors
from enginelib.board.personality_avatar import (
    resolve_advisor_avatar_readonly,
    resolve_custom_layers,
)
from enginelib.board.validators import validate_sketch_svg

SHIPPED_KIT = Path(__file__).resolve().parents[2] / "assets" / "svg1-kit" / "svg1-kit.js"


def find_svg1_kit_path() -> Path:
    """Locate `svg1-kit.js`: `CONCLAVE_SVG1_KIT_PATH`, else the copy shipped with the engine."""
    env = os.environ.get("CONCLAVE_SVG1_KIT_PATH", "").strip()
    kit = Path(env) if env else SHIPPED_KIT
    if not kit.is_file():
        raise FileNotFoundError(f"svg1-kit.js not found at {kit}")
    return kit


def load_recipe_file(recipe_path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(recipe_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"recipe file must contain a YAML mapping: {recipe_path}")
    inner = raw.get("recipe")
    if isinstance(inner, dict):
        return inner
    return raw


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


_IMAGE_TYPES = {
    ".svg": "image/svg+xml", ".png": "image/png", ".webp": "image/webp",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
}


def render_options_sheet_svg(options: list[Path], *, state: str = "idle") -> str:
    """Drafts side by side, numbered from 1: drawings, or kit recipes (`.yaml`) in `state`.

    Each draft is embedded as an image, so ids that repeat between drafts stay apart.
    """
    cells: list[tuple[str, str]] = []
    for number, path in enumerate(options, start=1):
        suffix = path.suffix.lower()
        if suffix in (".yaml", ".yml"):
            data = render_base_svg1(load_recipe_file(path), state, f"opt_{number}").encode()
            kind = _IMAGE_TYPES[".svg"]
        elif suffix in _IMAGE_TYPES:
            data, kind = path.read_bytes(), _IMAGE_TYPES[suffix]
            if suffix == ".svg":
                text = data.decode("utf-8")
                errors = validate_sketch_svg(text, max_bytes=MAX_SVG_POSE_BYTES) or motion_errors(text)
                if errors:
                    raise ValueError(f"{path}: " + "; ".join(errors))
        else:
            raise ValueError(f"{path}: an option is a drawing (.svg, .png, .webp, .jpg) or a .yaml recipe")
        href = f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}"
        cells.append((
            str(number),
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 360">'
            f'<image width="240" height="360" href="{href}"/></svg>',
        ))
    return build_contact_sheet_svg(cells, cols=len(cells))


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

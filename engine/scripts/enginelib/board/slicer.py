"""enginelib.board.slicer — lazy-Pillow `slice_sheet` with edge flood-fill background keying."""
from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

import yaml

from enginelib.board.avatar import validate_pack


def _parse_hex_rgb(color: str) -> tuple[int, int, int]:
    raw = color.strip().lstrip("#")
    if len(raw) != 6:
        raise ValueError(f"invalid key_color {color!r} (expected #RRGGBB)")
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def _color_close(px: tuple[int, int, int], key: tuple[int, int, int], tol: int) -> bool:
    return (
        abs(px[0] - key[0]) <= tol
        and abs(px[1] - key[1]) <= tol
        and abs(px[2] - key[2]) <= tol
    )


def _apply_keying(img: Any, key_rgb: tuple[int, int, int], tolerance: int, flood_fill: bool) -> Any:
    rgba = img.convert("RGBA")
    w, h = rgba.size
    pixels = rgba.load()
    if not flood_fill:
        for y in range(h):
            for x in range(w):
                r, g, b, a = pixels[x, y]
                if a > 0 and _color_close((r, g, b), key_rgb, tolerance):
                    pixels[x, y] = (r, g, b, 0)
        return rgba

    # Edge BFS flood-fill so inner white shirts and die-cut borders stay intact.
    visited = bytearray(w * h)
    queue: deque[tuple[int, int]] = deque()
    for x in range(w):
        queue.append((x, 0))
        queue.append((x, h - 1))
    for y in range(h):
        queue.append((0, y))
        queue.append((w - 1, y))

    while queue:
        cx, cy = queue.popleft()
        if cx < 0 or cy < 0 or cx >= w or cy >= h:
            continue
        pos = cy * w + cx
        if visited[pos]:
            continue
        visited[pos] = 1
        r, g, b, a = pixels[cx, cy]
        if a == 0 or _color_close((r, g, b), key_rgb, tolerance):
            pixels[cx, cy] = (r, g, b, 0)
            queue.append((cx + 1, cy))
            queue.append((cx - 1, cy))
            queue.append((cx, cy + 1))
            queue.append((cx, cy - 1))
    return rgba


def slice_sheet(
    sheet_path: Path,
    *,
    cols: int,
    rows: int,
    mapping: dict[str, tuple[int, int]],
    out_dir: Path,
    pack_id: str,
    display_name: str = "",
    key_color: str | None = "#FF00FF",
    tolerance: int = 24,
    flood_fill: bool = True,
) -> Path:
    """Slice a pose sheet into individual transparent WebP poses + `avatar.yaml`."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError(
            "Pillow is required for `engine avatar slice-sheet`. "
            "Install optional extra: uv pip install -e \"engine/scripts[media]\""
        ) from exc

    if cols < 1 or rows < 1:
        raise ValueError("cols and rows must be >= 1")
    if not mapping:
        raise ValueError("mapping must define at least one state=col,row entry")

    src = Image.open(sheet_path)
    cell_w = src.width // cols
    cell_h = src.height // rows
    if cell_w < 1 or cell_h < 1:
        raise ValueError(f"sheet too small ({src.width}x{src.height}) for {cols}x{rows} grid")

    out = Path(out_dir)
    poses_dir = out / "poses"
    poses_dir.mkdir(parents=True, exist_ok=True)
    key_rgb = _parse_hex_rgb(key_color) if key_color else None

    states_map: dict[str, str] = {}
    for state_name, (col, row) in mapping.items():
        if col < 0 or col >= cols or row < 0 or row >= rows:
            raise ValueError(f"cell ({col},{row}) out of bounds for {cols}x{rows} grid")
        box = (col * cell_w, row * cell_h, (col + 1) * cell_w, (row + 1) * cell_h)
        cell = src.crop(box)
        if key_rgb is not None:
            cell = _apply_keying(cell, key_rgb, tolerance, flood_fill)
        rel = f"poses/{state_name}.webp"
        cell.save(out / rel, format="WEBP", quality=90)
        states_map[state_name] = rel

    manifest = {
        "schema_version": 1,
        "id": pack_id,
        "display_name": display_name or pack_id,
        "format": "raster",
        "aspect": "2:3",
        "anchor": "bottom-center",
        "states": states_map,
    }
    (out / "avatar.yaml").write_text(
        yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    errs = validate_pack(out)
    if errs:
        raise ValueError("sliced pack failed validation: " + "; ".join(errs))
    return out

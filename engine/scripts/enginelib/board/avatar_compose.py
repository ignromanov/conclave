"""enginelib.board.avatar_compose — pure freeform SVG layer compositor & visual QA grid."""
from __future__ import annotations

import re
from html import escape

from enginelib.board.models import CustomLayerSpec
from enginelib.board.validators import validate_svg_fragment

_PALETTE_KEYS = ("ink", "skin", "hair_color", "jacket", "shirt", "pants", "accent", "secondary")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_TOKEN_RE = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
_SVG_WRAPPER_RE = re.compile(r"^\s*<\s*svg\b[^>]*>(.*)</\s*svg\s*>\s*$", re.IGNORECASE | re.DOTALL)
_GROUP_TAG_RE = re.compile(r"<\s*/?\s*g\b[^>]*>", re.IGNORECASE)


def validate_custom_layer_svg(fragment: str, *, max_bytes: int = 65536) -> list[str]:
    """Validate a freeform SVG fragment (`<g>`, primitives, or `<svg>` wrapper)."""
    return validate_svg_fragment(fragment, max_bytes=max_bytes)


def extract_svg_inner(fragment: str) -> str:
    """Strip an outer `<svg>...</svg>` wrapper if present so fragments compose cleanly."""
    raw = (fragment or "").strip()
    match = _SVG_WRAPPER_RE.match(raw)
    if match:
        return match.group(1).strip()
    return raw


def substitute_palette_tokens(fragment: str, palette: dict[str, str]) -> str:
    """Replace `{{ink}}`, `{{jacket}}`, etc. with validated hex colors from the advisor palette."""

    def _repl(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in _PALETTE_KEYS:
            return match.group(0)
        val = str(palette.get(key) or "").strip()
        if _HEX_RE.match(val):
            return val.lower()
        return match.group(0)

    return _TOKEN_RE.sub(_repl, fragment)


def _find_data_layer_span(svg: str, layer_name: str) -> tuple[int, int, int, int] | None:
    """Locate `(open_start, open_end, close_start, close_end)` of `<g data-layer="<layer_name>">`.

    Walks balanced `<g>` / `</g>` tokens so nested groups inside a layer never truncate early.
    """
    needle = re.compile(
        rf'<g\b[^>]*\bdata-layer="{re.escape(layer_name)}"[^>]*>', re.IGNORECASE
    )
    start_match = needle.search(svg)
    if not start_match:
        return None
    open_start = start_match.start()
    open_end = start_match.end()
    depth = 1
    for tag in _GROUP_TAG_RE.finditer(svg, pos=open_end):
        tok = tag.group(0)
        if tok.startswith("</"):
            depth -= 1
            if depth == 0:
                return open_start, open_end, tag.start(), tag.end()
        elif tok.endswith("/>"):
            continue
        else:
            depth += 1
    return None


def apply_custom_layers(
    base_svg: str,
    resolved_layers: list[tuple[CustomLayerSpec, str]],
    *,
    state: str,
    palette: dict[str, str] | None = None,
) -> str:
    """Compose freeform SVG layers into an SVG-1 character string inside `#<uid>-figure`."""
    if not resolved_layers:
        return base_svg
    pal = palette or {}
    out = base_svg

    for idx, (spec, raw_fragment) in enumerate(resolved_layers):
        if spec.states and state not in spec.states:
            continue
        inner = extract_svg_inner(raw_fragment)
        inner = substitute_palette_tokens(inner, pal)
        wrapped = (
            f'<g data-custom-layer="{escape(spec.layer)}" data-custom-mode="{escape(spec.mode)}" '
            f'data-custom-index="{idx}">{inner}</g>'
        )

        if spec.layer == "under-figure":
            fig_match = re.search(r'<g\b[^>]*\bid="[^"]+-figure"[^>]*>', out, re.IGNORECASE)
            if fig_match is not None:
                out = out[: fig_match.end()] + wrapped + out[fig_match.end() :]
            else:
                span = _find_data_layer_span(out, "back-hair") or _find_data_layer_span(
                    out, "legs"
                )
                if span is not None:
                    out = out[: span[0]] + wrapped + out[span[0] :]
            continue

        if spec.layer == "overlay":
            span = _find_data_layer_span(out, "front-arms")
            if span is not None:
                out = out[: span[3]] + wrapped + out[span[3] :]
            continue

        span = _find_data_layer_span(out, spec.layer)
        if span is None:
            continue
        open_start, open_end, close_start, close_end = span
        if spec.mode == "replace":
            open_tag = out[open_start:open_end]
            close_tag = out[close_start:close_end]
            out = out[:open_start] + open_tag + wrapped + close_tag + out[close_end:]
        elif spec.mode == "under":
            out = out[:open_end] + wrapped + out[open_end:]
        else:  # overlay
            out = out[:close_start] + wrapped + out[close_start:]

    return out


def add_calibration_grid(svg: str) -> str:
    """Overlay a crisp 20px calibration grid + anatomical anchor labels for visual self-check."""
    lines: list[str] = []
    for x in range(20, 240, 20):
        strong = x == 120
        stroke = "#b24131" if strong else "#2f5d8c"
        op = "0.55" if strong else "0.22"
        sw = "0.9" if strong else "0.5"
        lines.append(
            f'<line x1="{x}" y1="0" x2="{x}" y2="360" stroke="{stroke}" '
            f'stroke-opacity="{op}" stroke-width="{sw}"/>'
        )
        if x % 40 == 0 or x == 120:
            lines.append(
                f'<text x="{x + 1}" y="10" font-family="monospace" font-size="6.5" '
                f'fill="{stroke}" opacity="0.8">{x}</text>'
            )
    for y in range(20, 360, 20):
        lines.append(
            f'<line x1="0" y1="{y}" x2="240" y2="{y}" stroke="#2f5d8c" '
            f'stroke-opacity="0.22" stroke-width="0.5"/>'
        )
        if y % 40 == 0:
            lines.append(
                f'<text x="2" y="{y - 2}" font-family="monospace" font-size="6.5" '
                f'fill="#2f5d8c" opacity="0.78">{y}</text>'
            )

    anchors = (
        (82, "eyes 82"),
        (122, "shoulders 122"),
        (208, "waist 208"),
        (334, "feet 334"),
    )
    for y, label in anchors:
        lines.append(
            f'<line x1="0" y1="{y}" x2="240" y2="{y}" stroke="#b24131" '
            f'stroke-opacity="0.55" stroke-width="0.8" stroke-dasharray="3 2"/>'
        )
        lines.append(
            f'<text x="237" y="{y - 2}" text-anchor="end" font-family="monospace" '
            f'font-size="6.5" fill="#b24131" font-weight="bold">{escape(label)}</text>'
        )

    overlay = '<g data-qa-grid="true" pointer-events="none">' + "".join(lines) + "</g>"
    close_idx = svg.rfind("</svg>")
    if close_idx == -1:
        return svg
    return svg[:close_idx] + overlay + svg[close_idx:]


def build_contact_sheet_svg(cells: list[tuple[str, str]], *, cols: int = 3) -> str:
    """Tile multiple `(state, svg)` cells into one `#f3efe7` studio contact sheet."""
    if not cells:
        raise ValueError("contact sheet requires at least one state cell")
    eff_cols = max(1, min(cols, len(cells)))
    rows = (len(cells) + eff_cols - 1) // eff_cols
    cell_w, cell_h, pad, cap_h = 240, 360, 18, 28
    total_w = eff_cols * cell_w + (eff_cols + 1) * pad
    total_h = rows * (cell_h + cap_h) + (rows + 1) * pad

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total_w} {total_h}" '
        f'width="{total_w}" height="{total_h}">',
        f'<rect width="{total_w}" height="{total_h}" fill="#f3efe7"/>',
    ]
    for idx, (label, cell_svg) in enumerate(cells):
        col = idx % eff_cols
        row = idx // eff_cols
        x = pad + col * (cell_w + pad)
        y = pad + row * (cell_h + cap_h + pad)
        parts.append(
            f'<rect x="{x}" y="{y}" width="{cell_w}" height="{cell_h}" rx="10" '
            f'fill="#faf8f3" stroke="#d6cebe" stroke-width="1.2"/>'
        )
        # Nest SVG with explicit x/y/width/height so each cell keeps its own viewBox & scoped defs.
        def _place_nested(match: re.Match[str], _x: int = x, _y: int = y) -> str:
            attrs = re.sub(r'\s(?:x|y|width|height)="[^"]*"', "", match.group(1))
            return f'<svg x="{_x}" y="{_y}" width="{cell_w}" height="{cell_h}"{attrs}>'

        nested = re.sub(
            r"^\s*<\s*svg\b([^>]*)>",
            _place_nested,
            cell_svg.strip(),
            count=1,
            flags=re.IGNORECASE,
        )
        parts.append(nested)
        parts.append(
            f'<text x="{x + cell_w // 2}" y="{y + cell_h + 18}" text-anchor="middle" '
            f'font-family="monospace" font-size="13" font-weight="bold" fill="#1d1915">'
            f'{escape(label)}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)

"""enginelib.board.motion — the parts of a drawing that the room moves.

A drawing only names a part, `<g id="do-wave-1" transform-origin="178 178">`; what the name does and
how often is decided in web/src/motion.css and web/src/motion.ts. A misspelled name would be a part
that silently never moves, so it is refused where the drawing is checked.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

#: Names that turn, swing or squeeze around a point the drawing has to give.
_TURNING = tuple(
    "blink lid nod twitch-l twitch-r sway swing wave snip snipback scan rock level write lean "
    "strike tap flicker flap".split()
)
#: Names that slide, fade or are drawn anew.
_FREE = tuple("look fall draw smoke cast".split())
MOTION_PARTS = _TURNING + _FREE

_ID_RE = re.compile(r"^do-(" + "|".join(MOTION_PARTS) + r")(?:-.*)?$")
_ORIGIN_RE = re.compile(r"^\s*-?[\d.]+(?:px)?[\s,]+-?[\d.]+(?:px)?\s*$")


def part_name(element_id: str) -> str | None:
    """The part an id names: `do-twitch-l-1` is `twitch-l`; None when it names none."""
    match = _ID_RE.match(element_id)
    return match.group(1) if match else None


def motion_errors(svg: str) -> list[str]:
    """What keeps the named parts of a valid drawing from moving as named."""
    root = ET.fromstring(f'<x xmlns:xlink="http://www.w3.org/1999/xlink">{svg.strip()}</x>')
    errors: list[str] = []
    for el in root.iter():
        element_id = el.get("id", "")
        if not element_id.startswith("do-"):
            continue
        name = part_name(element_id)
        if name is None:
            errors.append(f"unknown moving part '{element_id}' (known: {', '.join(MOTION_PARTS)})")
            continue
        if el.get("transform") is not None:
            errors.append(
                f"'{element_id}' has its own transform, which the motion replaces: "
                "put the transform on a <g> around it"
            )
        if name in _TURNING and not _ORIGIN_RE.match(el.get("transform-origin", "")):
            errors.append(f"'{element_id}' needs transform-origin=\"x y\", the point it turns around")
        if name == "draw" and el.get("pathLength") != "1":
            errors.append(f"'{element_id}' needs pathLength=\"1\" on the line itself")
    return errors

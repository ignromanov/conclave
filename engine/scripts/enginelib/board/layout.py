"""enginelib.board.layout — the 1600 x 900 scene: natural sizes, free spots, frame checks."""
from __future__ import annotations

import math
import re

from enginelib.board.models import BoardItem, LayoutRect

SCENE_W = 1600.0
SCENE_H = 900.0
#: On a project board the team stands below this line…
PROJECT_FLOOR = 600.0
#: …and its speech grows up from there: five lines of it reach here.
PROJECT_SPEECH_TOP = 460.0
MIN_SIDE = 40.0
_MARGIN = 40
_GAP = 16.0
_STEP = 20
_VIEWBOX_RE = re.compile(r"viewBox\s*=\s*['\"]\s*\S+[\s,]+\S+[\s,]+([\d.]+)[\s,]+([\d.]+)")


def drawing_height(item: BoardItem, w: float) -> float:
    """A drawing keeps its proportions, so its width decides its height."""
    box = _VIEWBOX_RE.search(item.body)
    ratio = 0.6
    if box and float(box.group(1)) > 0:
        ratio = float(box.group(2)) / float(box.group(1))
    return round(w * ratio + (0 if item.frame == "sticker" else 60))


def natural_size(item: BoardItem) -> tuple[float, float]:
    """Width by kind, height estimated from the content (the browser lays text out for real)."""
    if item.kind == "sketch_svg":
        w = 200.0 if item.frame == "sticker" else 380.0
        return w, min(420.0, max(80.0, drawing_height(item, w)))
    w = 290.0 if item.kind == "sticky" else 330.0
    per_line = w / 11
    texts = [item.title, *item.body.splitlines(), *(e.text for e in item.checklist or [])]
    lines = sum(math.ceil(len(t) / per_line) for t in texts if t)
    return w, min(420.0, max(110.0, 40.0 + 27.0 * lines))


def overlap_area(a: LayoutRect, b: LayoutRect, *, gap: float = 0.0) -> float:
    dx = min(a.x + a.w, b.x + b.w) - max(a.x, b.x) + gap
    dy = min(a.y + a.h, b.y + b.h) - max(a.y, b.y) + gap
    return dx * dy if dx > 0 and dy > 0 else 0.0


def auto_place(
    items: list[BoardItem], taken: list[LayoutRect], *, floor: float = SCENE_H
) -> dict[str, LayoutRect]:
    """First free spot for each item, scanning rows from the top left; least overlap when full."""
    placed: dict[str, LayoutRect] = {}
    busy = list(taken)
    for item in items:
        w, h = natural_size(item)
        z = 1 + max((r.z for r in busy), default=0)
        best: tuple[float, LayoutRect] | None = None
        for y in range(_MARGIN, int(floor - h) + 1, _STEP):
            for x in range(_MARGIN, int(SCENE_W - w) - _MARGIN + 1, _STEP):
                rect = LayoutRect(x=x, y=y, w=w, h=h, z=z)
                cost = sum(overlap_area(rect, other, gap=_GAP) for other in busy)
                if best is None or cost < best[0]:
                    best = (cost, rect)
                if cost == 0:
                    break
            if best is not None and best[0] == 0:
                break
        assert best is not None  # natural_size keeps h far below either floor
        placed[item.id] = best[1]
        busy.append(best[1])
    return placed


def check_in_frame(rect: LayoutRect, *, floor: float = SCENE_H) -> None:
    # Written as `not (inside)` so that NaN, which JSON input can carry, is refused too.
    inside = (
        rect.w >= MIN_SIDE
        and rect.h >= MIN_SIDE
        and rect.x >= 0
        and rect.y >= 0
        and rect.x + rect.w <= SCENE_W
        and rect.y + rect.h <= floor
        and abs(rect.rotation) <= 180
        and 0 <= rect.z <= 100_000
    )
    if not inside:
        raise ValueError(
            f"out of frame: x={rect.x:g} y={rect.y:g} w={rect.w:g} h={rect.h:g} must fit "
            f"{SCENE_W:g} x {floor:g} (sides >= {MIN_SIDE:g}, rotation within 180)"
        )

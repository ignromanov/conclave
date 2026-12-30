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
_GAP = 28.0  # room for the slip that says how many comments a card has
_STEP = 20
_VIEWBOX_RE = re.compile(r"viewBox\s*=\s*['\"]\s*\S+[\s,]+\S+[\s,]+([\d.]+)[\s,]+([\d.]+)")


def drawing_height(item: BoardItem, w: float) -> float:
    """A drawing keeps its proportions, so its width decides its height."""
    box = _VIEWBOX_RE.search(item.body)
    ratio = 0.6
    if box and float(box.group(1)) > 0:
        ratio = float(box.group(2)) / float(box.group(1))
    return round(w * ratio + (0 if item.frame == "sticker" else 60))


#: A card hangs folded: its heading and the start of the text. The room opens the rest on a click.
#: These follow `Folded` in web/src/Board.tsx. A long text with no title hangs as five lines, no higher than this.
_TITLE_LINES, _TEXT_LINES, _LIST_TEXT_LINES, _LIST_ROWS, _HEADING = 2, 3, 2, 2, 70

#: Average width of a letter on a card, by the lettering of the board, measured in the browser.
_LETTER_W = {"serif": 9.6, "sans": 9.8, "mono": 12.0}

#: A data sticker hangs 110 to 250 high by its value, which the layout does not see.
DATA_STICKER_H = 260.0


def natural_size(
    item: BoardItem, *, lettering: str = "serif", max_h: float = 420.0
) -> tuple[float, float]:
    """Width by kind, height estimated from the content (the browser lays text out for real)."""
    if item.kind == "sketch_svg":
        w = 200.0 if item.frame == "sticker" else 380.0
        return w, min(420.0, max(80.0, drawing_height(item, w)))
    w = 290.0 if item.kind == "sticky" else 330.0
    if item.source is not None:
        return w, min(max_h, DATA_STICKER_H)
    letter = _LETTER_W.get(lettering, _LETTER_W["mono"])
    # The sheet of style.css: 18 of padding on each side, 25 more for the box of a checklist line.
    title, text = item.title, item.body
    if not title:  # the start of the text becomes the heading
        title, text = text[:_HEADING], text[_HEADING:]
    lines = min(
        _LIST_TEXT_LINES if item.checklist else _TEXT_LINES,
        sum(math.ceil(len(t) * letter / (w - 36)) for t in text.splitlines() if t),
    )
    todo = [e for e in item.checklist or [] if not e.done][:_LIST_ROWS]
    lines += sum(min(2, math.ceil(len(e.text) * letter / (w - 61))) for e in todo)
    heading = 30 * min(_TITLE_LINES, math.ceil(len(title) * 11 / (w - 36)))
    return w, min(max_h, max(90.0, 66.0 + heading + 27.0 * lines))


def overlap_area(a: LayoutRect, b: LayoutRect, *, gap: float = 0.0) -> float:
    dx = min(a.x + a.w, b.x + b.w) - max(a.x, b.x) + gap
    dy = min(a.y + a.h, b.y + b.h) - max(a.y, b.y) + gap
    return dx * dy if dx > 0 and dy > 0 else 0.0


def auto_place(
    items: list[BoardItem], taken: list[LayoutRect], *, floor: float = SCENE_H, lettering: str = "serif"
) -> dict[str, LayoutRect]:
    """First free spot for each item, scanning rows from the top left; least overlap when full."""
    placed: dict[str, LayoutRect] = {}
    busy = list(taken)
    for item in items:
        w, h = natural_size(item, lettering=lettering, max_h=floor - 2 * _MARGIN)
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
        assert best is not None  # max_h leaves room above either floor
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

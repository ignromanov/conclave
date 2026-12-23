"""The estimated height of a text card must follow the lettering of the board it hangs on."""
from __future__ import annotations

import pytest

from enginelib.board.layout import auto_place, natural_size
from enginelib.board.models import BoardItem


def _item(**part) -> BoardItem:
    stamp = "2026-12-23T00:00:00Z"
    return BoardItem.model_validate(
        {"id": "itm_1", "scope": "permanent", "author": "agent", "by": "kai-cto", "kind": "card",
         "created_at": stamp, "updated_at": stamp, **part}
    )


# Heights the browser gave to cards of the same size on live boards (2026-12-23).
@pytest.mark.parametrize(
    ("lettering", "title", "length", "rendered"),
    [("mono", 20, 117, 289), ("mono", 20, 100, 228), ("mono", 15, 145, 281), ("sans", 20, 91, 182)],
)
def test_estimate_is_close_to_the_browser(lettering, title, length, rendered):
    _, h = natural_size(_item(title="t" * title, body="x" * length), lettering=lettering)
    assert abs(h - rendered) <= 60


def test_wide_lettering_makes_a_taller_card():
    item = _item(body="x" * 200)
    assert natural_size(item, lettering="mono")[1] > natural_size(item, lettering="serif")[1]


def test_a_long_card_keeps_the_next_one_off_its_text():
    long, short = _item(body="x" * 420), _item(id="itm_2", body="short")
    placed = auto_place([long, short], [], lettering="mono")
    a, b = placed["itm_1"], placed["itm_2"]
    assert a.h > 420
    assert b.x >= a.x + a.w or b.y >= a.y + a.h


def test_a_card_never_outgrows_the_project_board():
    placed = auto_place([_item(body="x" * 2000)], [], floor=460.0)
    rect = placed["itm_1"]
    assert rect.y + rect.h <= 460

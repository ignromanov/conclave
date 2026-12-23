"""A card hangs folded: its estimated height follows the heading and the start of the text."""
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


def test_a_long_card_takes_no_more_room_than_its_fold():
    assert natural_size(_item(title="Plan", body="x" * 2000)) == natural_size(
        _item(title="Plan", body="x" * 200)
    )
    assert natural_size(_item(title="Plan", body="x" * 2000), lettering="mono")[1] <= 200


def test_only_the_next_open_lines_of_a_checklist_count():
    rows = [{"text": "done", "done": True}] * 6 + [{"text": "open", "done": False}] * 6
    two = [{"text": "open", "done": False}] * 2
    assert natural_size(_item(kind="checklist", checklist=rows)) == natural_size(
        _item(kind="checklist", checklist=two)
    )


def test_wide_lettering_makes_a_taller_card():
    item = _item(title="Plan", body="x" * 60)
    assert natural_size(item, lettering="mono")[1] > natural_size(item, lettering="serif")[1]


@pytest.mark.parametrize("floor", [460.0, 900.0])
def test_cards_do_not_cover_each_other(floor):
    placed = auto_place(
        [_item(body="x" * 420), _item(id="itm_2", body="short")], [], lettering="mono", floor=floor
    )
    a, b = placed["itm_1"], placed["itm_2"]
    assert b.x >= a.x + a.w or b.y >= a.y + a.h
    assert a.y + a.h <= floor

"""Task 10: the board's look, stickers, and places that stay put."""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from enginelib.board import BoardStore, format_iso
from enginelib.board.layout import auto_place, overlap_area
from enginelib.board.models import LayoutRect
from tests.board.test_board_safety import T0, _item, _pin

SVG = '<svg viewBox="0 0 90 60"><path d="M0 0h9" fill="#fff"/></svg>'


def test_old_board_file_loads_with_defaults(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    ts = format_iso(T0)
    note = {"id": "itm_old", "scope": "permanent", "created_at": ts, "updated_at": ts}
    path = store.durable_path("kai-cto")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({
        "schema_version": 1, "advisor": "kai-cto", "theme": {"surface": "kraft"},
        "items": [note, {**note, "id": "itm_user", "author": "user"}],
    }), encoding="utf-8")
    before = path.read_bytes()

    view = store.load_merged("kai-cto", now=T0)
    assert view.damaged is None
    assert (view.theme.frame, view.theme.fastener, view.theme.lettering) == ("walnut", "pin", "serif")
    assert (view.theme.figure.x, view.theme.figure.y, view.theme.speech.w) == (40, 262, 640)
    assert [it.by for it in view.items] == ["kai-cto", "user"]
    assert set(view.positions) == {"itm_old", "itm_user"}
    assert view.positions == store.load_merged("kai-cto", now=T0).positions
    assert path.read_bytes() == before  # reading places them on screen, not on disk


def test_pin_stores_position_and_it_stays_when_neighbours_come_and_expire(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    brief = _pin(store, expires_at=format_iso(T0 + timedelta(hours=1)))
    kept = _pin(store, scope="permanent")
    place = store.load_merged("kai-cto", now=T0).positions[kept.id]
    assert kept.id in json.loads(store.durable_path("kai-cto").read_text())["positions"]
    _pin(store)
    after = T0 + timedelta(hours=2)
    assert [it.id for it in store.prune_expired("kai-cto", now=after)] == [brief.id]
    view = store.load_merged("kai-cto", now=after)
    assert view.positions[kept.id] == place
    assert brief.id not in store.session_path("kai-cto").read_text()


def test_new_notes_overlap_nothing_until_the_board_is_full(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    for _ in range(8):
        _pin(store, body="A couple of lines of ordinary text on a note")
    rects = list(store.load_merged("kai-cto", now=T0).positions.values())
    fixed = store._obstacles(store._new_board("kai-cto"))
    for i, a in enumerate(rects):
        assert all(overlap_area(a, b) == 0 for b in rects[i + 1:] + fixed)


def test_auto_place_is_deterministic_and_survives_a_full_board() -> None:
    items = [_item(id=f"i{n}", body="x" * 300) for n in range(40)]
    first = auto_place(items, [])
    assert first == auto_place(items, [])
    assert len(first) == 40
    assert all(r.x + r.w <= 1600 and r.y + r.h <= 900 for r in first.values())
    assert auto_place([_item(id="a")], [LayoutRect(x=0, y=0, w=1600, h=900)])["a"]


def test_promote_and_demote_carry_position_and_unpin_drops_it(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store)
    rect, _ = store.place("kai-cto", item.id, {"x": 700, "y": 500, "rotation": -2})
    store.promote_item("kai-cto", item.id, now=T0)
    assert store.load_merged("kai-cto", now=T0).positions[item.id] == rect
    assert item.id not in store.session_path("kai-cto").read_text()
    store.demote_item("kai-cto", item.id, now=T0)
    assert store.load_merged("kai-cto", now=T0).positions[item.id] == rect
    assert item.id not in store.durable_path("kai-cto").read_text()
    store.unpin_item("kai-cto", item.id, now=T0)
    assert item.id not in store.session_path("kai-cto").read_text()


def test_place_refuses_out_of_frame_and_unknown_id_and_warns_on_overlap(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    a, b = _pin(store), _pin(store)
    before = store.load_merged("kai-cto", now=T0).positions
    for bad in ({"x": 1500}, {"y": -1}, {"w": 5}, {"x": float("nan")}, {"rotation": 999}):
        with pytest.raises(ValueError, match="out of frame"):
            store.place("kai-cto", a.id, bad)
    with pytest.raises(KeyError):
        store.place("kai-cto", "itm_nope", {"x": 1})
    assert store.load_merged("kai-cto", now=T0).positions == before
    spot = before[b.id]
    _, warnings = store.place("kai-cto", a.id, {"x": spot.x, "y": spot.y})
    assert any(b.id in w for w in warnings)


def test_figure_and_speech_move_and_keep_their_bounds(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    store.place("kai-cto", "figure", {"x": 1170})
    store.place("kai-cto", "speech", {"w": 500})
    theme = store.load_merged("kai-cto").theme
    assert (theme.figure.x, theme.figure.w, theme.speech.w) == (1170, 400, 500)
    for bad in ({"w": 100}, {"w": 441}, {"y": 600}):
        with pytest.raises(ValueError):
            store.place("kai-cto", "figure", bad)


def test_theme_fields_change_one_at_a_time_and_refuse_strangers(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    store.set_theme("kai-cto", surface="chalkboard", tint="#204030", fastener="magnet")
    store.set_theme("kai-cto", lettering="mono", tint="")
    theme = store.load_merged("kai-cto").theme
    assert (theme.surface, theme.tint, theme.fastener, theme.lettering) == (
        "chalkboard", "", "magnet", "mono")
    for bad in ({"frame": "gold"}, {"tint": "red"}, {"figure": {"x": 1}}, {"font": "x"}):
        with pytest.raises(ValueError):
            store.set_theme("kai-cto", **bad)


def test_backdrop_and_sticker_pass_the_svg_validator(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    store.set_theme("kai-cto", backdrop_svg=SVG)
    assert _pin(store, kind="sketch_svg", frame="sticker", body=SVG).frame == "sticker"
    bad = SVG.replace("fill", "onload")
    with pytest.raises(ValueError, match="backdrop"):
        store.set_theme("kai-cto", backdrop_svg=bad)
    with pytest.raises(ValueError, match="sketch_svg"):
        _pin(store, kind="sketch_svg", frame="sticker", body=bad)
    store.set_theme("kai-cto", backdrop_svg="")
    assert store.load_merged("kai-cto").theme.backdrop_svg == ""


def test_sticker_frame_requires_sketch(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    with pytest.raises(ValueError, match="sticker"):
        _item(frame="sticker")
    sticker = _pin(store, kind="sketch_svg", frame="sticker", body=SVG)
    note, _ = store.pin_item("kai-cto", _item(kind="sticky", body="x"), replace_id=sticker.id)
    assert note.frame == "paper"

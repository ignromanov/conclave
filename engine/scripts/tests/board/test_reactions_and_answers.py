"""Reactions, corrected comments, and a note hung where the operator pointed."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from enginelib.board import BoardStore, TerritoryError
from enginelib.board.project_store import (
    ProjectBoardStore,
    new_comments,
    project_news,
    shown_marks,
)
from tests.board.test_board_safety import T0, _item, _pin, _project


def _only(store: BoardStore):
    return store.list_items("kai-cto", now=T0)[0]


def test_a_reaction_is_one_per_person_and_can_be_taken_back(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store)
    for _ in range(2):
        store.react("kai-cto", item.id, "👍", by="lumen-cro")
    store.react("kai-cto", item.id, "👍", by="user", actor="user")
    assert [(r.by, r.author) for r in _only(store).reactions] == [
        ("lumen-cro", "agent"), ("user", "user")]
    assert _only(store).updated_at == item.updated_at
    store.react("kai-cto", item.id, "👍", by="lumen-cro", on=False)
    assert [r.by for r in _only(store).reactions] == ["user"]


def test_an_unknown_reaction_and_a_hidden_note_are_refused(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store, hidden_from_peers=True)
    with pytest.raises(ValueError, match="no such reaction"):
        store.react("kai-cto", item.id, "x", by="kai-cto")
    with pytest.raises(KeyError):
        store.react("kai-cto", item.id, "👍", by="lumen-cro")


def test_only_the_author_corrects_a_comment(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store)
    c = store.add_comment("kai-cto", item.id, by="user", body="Frday", actor="user")
    with pytest.raises(TerritoryError):
        store.edit_comment("kai-cto", item.id, c.id, by="kai-cto", body="mine")
    with pytest.raises(ValueError):
        store.edit_comment("kai-cto", item.id, c.id, by="user", body="x" * 281, actor="user")
    store.edit_comment("kai-cto", item.id, c.id, by="user", body="Friday", actor="user")
    got = _only(store).comments
    assert [(g.id, g.body, g.created_at) for g in got] == [(c.id, "Friday", c.created_at)]
    assert got[0].edited_at


def test_a_corrected_comment_is_new_again_for_the_advisor(tmp_path: Path) -> None:
    root = _project(tmp_path, "kai-cto", "lumen-cro")
    store = BoardStore(root)
    item = _pin(store, scope="permanent")  # `new_comments` reads the real clock
    c = store.add_comment("kai-cto", item.id, by="user", body="No", actor="user", now=T0)
    store.mark_comments_seen("kai-cto", now=T0 + timedelta(minutes=1))
    assert new_comments(root, "kai-cto") == []
    store.edit_comment(
        "kai-cto", item.id, c.id, by="user", body="Yes", actor="user", now=T0 + timedelta(minutes=2)
    )
    assert [x.body for _, x in new_comments(root, "kai-cto")] == ["Yes"]

    shared = ProjectBoardStore(root)
    key = shared.project_id
    note, _ = shared.pin_item(key, _item(scope="permanent"), actor="user")
    c = shared.add_comment(key, note.id, by="user", body="No", actor="user")
    store.mark_project_seen("kai-cto", shown_marks(shared.list_items(key)))
    assert project_news(root, "kai-cto", shared.list_items(key)).comments == []
    shared.edit_comment(key, note.id, c.id, by="user", body="Yes", actor="user")
    assert len(project_news(root, "kai-cto", shared.list_items(key)).comments) == 1


def test_a_note_hangs_where_the_operator_pointed_but_inside_the_board(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    here, _ = store.pin_item("kai-cto", _item(id=""), at=(700, 300), actor="user")
    edge, _ = store.pin_item("kai-cto", _item(id=""), at=(5000, -40), actor="user")
    places = store.load_merged("kai-cto", now=T0).positions
    assert (places[here.id].x, places[here.id].y) == (700, 300)
    assert (places[edge.id].x + places[edge.id].w, places[edge.id].y) == (1600, 0)

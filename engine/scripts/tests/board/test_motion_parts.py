"""The parts of a drawing that the room moves: a wrong mark is named, not silently still."""
from __future__ import annotations

from pathlib import Path

import pytest

from enginelib.board import BoardStore
from enginelib.board.avatar import validate_pack
from enginelib.board.motion import MOTION_PARTS, motion_errors, part_name

REPO = Path(__file__).resolve().parents[4]


def _svg(inner: str) -> str:
    return f'<svg viewBox="0 0 240 360">{inner}</svg>'


@pytest.mark.parametrize(
    ("element_id", "part"),
    [("do-wave", "wave"), ("do-twitch-l-1", "twitch-l"), ("do-snipback-b", "snipback"),
     ("do-snip-a", "snip"), ("do-waves", None), ("do-twitch-lh", None), ("undo-wave", None)],
)
def test_a_part_is_named_exactly(element_id: str, part: str | None) -> None:
    assert part_name(element_id) == part


@pytest.mark.parametrize(
    ("inner", "says"),
    [
        ('<g id="do-wawe-1" transform-origin="1 2"/>', "unknown moving part 'do-wawe-1'"),
        ('<g id="do-wave-1"/>', "needs transform-origin"),
        ('<g id="do-wave-1" transform-origin="1 2" transform="rotate(3)"/>', "its own transform"),
        ('<path id="do-draw" d="M0 0H9"/>', "pathLength"),
    ],
)
def test_a_mark_that_would_not_move_is_named(inner: str, says: str) -> None:
    assert any(says in e for e in motion_errors(_svg(inner)))


def test_a_sound_mark_and_a_plain_drawing_pass() -> None:
    assert motion_errors(_svg(
        '<g transform="translate(3 4)"><g id="do-wave-1" transform-origin="178 178"/></g>'
        '<g id="do-look-1"/><path id="do-draw-1" pathLength="1" d="M0 0H9"/><g id="alert"/>'
    )) == []


def test_validate_and_the_board_theme_refuse_a_wrong_mark(tmp_path: Path) -> None:
    bad = _svg('<g id="do-wawe"><circle r="1"/></g>')
    (tmp_path / "idle.svg").write_text(bad, encoding="utf-8")
    (tmp_path / "avatar.yaml").write_text("format: svg\nstates:\n  idle: idle.svg\n", encoding="utf-8")
    assert any("do-wawe" in e for e in validate_pack(tmp_path))
    with pytest.raises(ValueError, match="do-wawe"):
        BoardStore(tmp_path).set_theme("kai-cto", backdrop_svg=bad)


def test_the_protocol_names_every_part() -> None:
    text = (REPO / "skills" / "advisor-board" / "references" / "motion.md").read_text(encoding="utf-8")
    assert [part for part in MOTION_PARTS if f"`{part}`" not in text] == []

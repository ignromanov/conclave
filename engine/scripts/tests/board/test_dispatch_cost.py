"""The board nouns load pydantic; a call that names another noun must not pay for that."""
from __future__ import annotations

import pytest

from engine.__main__ import _build_parser
from tests.cmd.helpers import run_engine


def test_help_and_a_mistyped_noun_still_name_the_board_nouns() -> None:
    assert {"board", "avatar", "room"} <= set(run_engine("--help").stdout.replace(",", " ").split())
    wrong = run_engine("bord")
    assert wrong.returncode == 2
    assert "board" in wrong.stderr


@pytest.mark.parametrize("noun", ["board", "avatar", "room"])
def test_a_board_noun_is_registered_when_it_is_the_one_called(noun: str) -> None:
    assert run_engine(noun, "--help").returncode == 0


def test_a_light_noun_skips_the_board_adapters() -> None:
    choices = _build_parser(["mention"])._subparsers._group_actions[0].choices  # type: ignore[union-attr]
    assert "mention" in choices and "board" not in choices
    assert "board" in _build_parser()._subparsers._group_actions[0].choices  # type: ignore[union-attr]

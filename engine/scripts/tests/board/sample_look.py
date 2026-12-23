"""A complete SVG-1 recipe for tests. Test data only: not a model for anybody's avatar."""
from __future__ import annotations

from typing import Any

from enginelib.board.svg1_recipe import TRAITS


def recipe(**chosen: Any) -> dict[str, Any]:
    """The first value of every trait and one gray, then whatever the test cares about."""
    return {name: values[0] if values else "#777777" for name, values in TRAITS.items()} | chosen

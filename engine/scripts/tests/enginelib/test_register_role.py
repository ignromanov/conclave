"""The Custom-Agents table shows what a description says, or `—` when there is none (#80)."""
from __future__ import annotations

import pytest

from enginelib.register import advisor_role


@pytest.mark.parametrize(("line", "expected"), [
    ("description: Owns architecture. More here.", "Owns architecture."),
    ("description: CTO of the engine: owns architecture.", "CTO of the engine: owns architecture."),
    ("description: [draft] CTO", "[draft] CTO"),
    ("description: 2026-13-45", "2026-13-45"),
    ("description: Handles infra, e.g. CI and deploys. Second.", "Handles infra, e.g. CI and deploys."),
    ("description: >-\n  Folded\n  text. Second.", "Folded text."),
    ("description:", "—"),
    ("description: >-", "—"),
    ("name: x", "—"),
])
def test_role(tmp_path, line, expected):
    f = tmp_path / "a.md"
    f.write_text(f"---\nname: a\n{line}\n---\nbody\n", encoding="utf-8")
    assert advisor_role(f) == expected

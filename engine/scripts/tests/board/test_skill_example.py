"""The board guide (skills/advisor-board) as an advisor with nothing else follows it (Spec 126)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from enginelib.board.live import parse_result
from tests.cmd.helpers import run_engine

_SKILL = Path(__file__).resolve().parents[4] / "skills" / "advisor-board" / "SKILL.md"


def _section() -> str:
    text = _SKILL.read_text(encoding="utf-8")
    return text.split("\n## 1.", 1)[1].split("\n## 2.", 1)[0]


def _example() -> str:
    blocks = re.findall(r"```python\n(.*?)```", _section(), re.S)
    assert len(blocks) == 1, "section 1 gives one complete script"
    return blocks[0]


def _run(tmp_path: Path, data: Path) -> str:
    script = tmp_path / "specs.py"
    script.write_text(_example(), encoding="utf-8")
    env = {"PATH": os.environ["PATH"], "CONCLAVE_DATA": str(data)}
    done = subprocess.run(
        [sys.executable, str(script)], env=env, capture_output=True, text=True, check=True, cwd=tmp_path
    )
    return done.stdout


def test_the_example_runs_as_printed(tmp_path: Path) -> None:
    for name in ("001-a", "002-b"):
        spec = tmp_path / "data" / "ops" / "specs" / name / "spec.md"
        spec.parent.mkdir(parents=True)
        spec.write_text("# invented\n", encoding="utf-8")
    result = parse_result(_run(tmp_path, tmp_path / "data"))
    assert (result.show, result.value) == ("number", 2)


def test_the_example_says_what_it_could_not_measure(tmp_path: Path) -> None:
    assert parse_result(_run(tmp_path, tmp_path / "empty")).show == "absent"


@pytest.mark.skipif(not shutil.which("srt"), reason="srt is not installed")
def test_the_example_hangs_and_runs_without_any_access(tmp_path: Path) -> None:
    root = tmp_path / "proj" / ".conclave"
    skill = root / ".claude" / "skills" / "conclave-kai-cto"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: conclave-kai-cto\n---\n", encoding="utf-8")
    (root / "roster.yaml").write_text("project:\n  name: Demo\n", encoding="utf-8")
    spec = root / "ops" / "specs" / "001-a" / "spec.md"
    spec.parent.mkdir(parents=True)
    spec.write_text("# invented\n", encoding="utf-8")
    folder = root / "agent-memory" / "advisors" / "boards" / "scripts" / "kai-cto"
    folder.mkdir(parents=True)
    (folder / "specs.py").write_text(_example(), encoding="utf-8")
    env = {
        "CONCLAVE_AI_ROOT": str(root),
        "CONCLAVE_ROOM_HOME": str(tmp_path / "room"),
        "CONCLAVE_RUN_LOG_DIR": str(tmp_path / "runlog"),
    }
    added = run_engine(
        "board", "data", "add", "--advisor", "kai-cto", "--file", "specs.py",
        "--title", "Specs", "--every", "1h", env=env,
    )
    assert added.returncode == 0, added.stdout + added.stderr
    item = added.stdout.split()[0]
    ran = run_engine("board", "data", "run", item, "--advisor", "kai-cto", env=env)
    assert ran.returncode == 0 and "1" in ran.stdout, ran.stdout + ran.stderr


@pytest.mark.parametrize(
    "words",
    [
        "then write one script of your own",
        "status card holds words",
        "do not count toward the 5 permanent notes",
        "`not measured` now but will have a value later",
    ],
)
def test_the_guide_says(words: str) -> None:
    assert words in " ".join(_section().split())


def test_the_guide_does_not_ask_for_typed_figures() -> None:
    assert "Cite numbers with source and date" not in _SKILL.read_text(encoding="utf-8")

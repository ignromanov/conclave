"""The engine starts where only `engine` and `enginelib` are installed, as the wheel has them
(`pyproject.toml`): the other folders of `engine/scripts` are imported only by what needs them.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2]
OTHERS = sorted(
    p.name for p in SCRIPTS.iterdir()
    if p.is_dir() and p.name not in ("engine", "enginelib", "tests") and any(p.glob("*.py"))
)
# Refuses those folders even where an installed copy of them could be found.
BLOCK = f"""
import runpy, sys
class Absent:
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] in {set(OTHERS)!r}:
            raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)
sys.meta_path.insert(0, Absent())
"""


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("installed")
    for name in ("engine", "enginelib"):
        shutil.copytree(SCRIPTS / name, folder / name,
                        ignore=shutil.ignore_patterns("__pycache__"))
    return folder


def _python(installed: Path, tmp_path: Path, code: str, *args: str) -> subprocess.CompletedProcess[str]:
    root = tmp_path / "proj" / ".conclave"
    skill = root / ".claude" / "skills" / "conclave-kai-cto"
    skill.mkdir(parents=True, exist_ok=True)
    (root / "roster.yaml").write_text("project:\n  name: Demo\n", encoding="utf-8")
    (skill / "SKILL.md").write_text("---\nname: conclave-kai-cto\n---\n", encoding="utf-8")
    env = {
        **os.environ, "PYTHONPATH": str(installed), "CONCLAVE_AI_ROOT": str(root),
        "CONCLAVE_ROOM_HOME": str(tmp_path / "room"), "ADVISOR_NAME": "",
    }
    env.pop("CLAUDE_PLUGIN_DATA", None)
    return subprocess.run(
        [sys.executable, "-c", BLOCK + code, *args], cwd=tmp_path, env=env,
        capture_output=True, text=True,
    )


ENGINE = "runpy.run_module('engine', run_name='__main__', alter_sys=True)\n"


@pytest.mark.parametrize("args", [
    ("--help",), ("board", "--help"), ("room", "--help"), ("room", "projects"),
    ("board", "data", "list"), ("board", "read", "--advisor", "kai-cto"),
], ids=" ".join)
def test_a_command_starts(installed: Path, tmp_path: Path, args: tuple[str, ...]) -> None:
    done = _python(installed, tmp_path, ENGINE, *args)
    assert "No module named" not in done.stderr, done.stderr
    assert done.returncode == 0, done.stderr


def test_the_room_server_loads(installed: Path, tmp_path: Path) -> None:
    done = _python(installed, tmp_path, "import engine.room_server.server\n")
    assert done.returncode == 0, done.stderr


def test_a_built_in_that_needs_another_folder_says_so(installed: Path, tmp_path: Path) -> None:
    code = """
import json
from pathlib import Path
from engine.live.builtins import BUILTINS, Subject
import os
root = Path(os.environ["CONCLAVE_AI_ROOT"])
(root / "agent-memory" / "gh-cache").mkdir(parents=True)
(root / "agent-memory" / "gh-cache" / "kai-cto.md").write_text("x")
(root / "ops" / "handoffs").mkdir(parents=True)
(root / "ops" / "specs" / "001-a").mkdir(parents=True)
(root / "ops" / "specs" / "001-a" / "spec.md").write_text("x")
(root / "ops" / "feedback" / "_index").mkdir(parents=True)
(root / "ops" / "feedback" / "_index" / "index.jsonl").write_text("")
subject = Subject(project_id="p", data_root=root, code_root=None, advisor="kai-cto")
print(json.dumps({name: BUILTINS[name].run(subject, {}).model_dump(mode="json")
                  for name in ("queue", "unfinished", "feedback", "specs", "rhythm")}))
"""
    done = _python(installed, tmp_path, code)
    assert done.returncode == 0, done.stderr
    said = json.loads(done.stdout)
    for name, folder in (("queue", "briefing"), ("unfinished", "briefing"),
                         ("feedback", "feedback"), ("specs", "briefing")):
        assert said[name]["show"] == "absent", (name, said[name])
        assert folder in said[name]["reason"] and "not installed" in said[name]["reason"]

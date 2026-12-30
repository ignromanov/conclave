"""Building the parser imports every noun's adapter, so one adapter that imports a heavy
library at module level charges it to every `engine` call — each hook, each lifecycle step and
each of the suite's CLI tests. `cmd/duty.py` did that with pydantic: 0.34 s of CPU per call
against 0.11 s without it.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]


def test_an_ordinary_call_does_not_import_pydantic():
    proc = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "engine", "mention", "--help"],
        cwd=SCRIPTS_ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    imported = {ln.rsplit("|", 1)[-1].strip() for ln in proc.stderr.splitlines() if "|" in ln}
    assert "engine.cmd.duty" in imported, "the import trace is empty — this test sees nothing"
    assert "pydantic" not in imported, (
        "a cmd module imports pydantic at module level — move the import into the verb that uses it"
    )


# `frontmatter` is one of the engine's own packages: a Python without them, a hook's system
# `python3` for one, must still get every command it had.
WITHOUT_FRONTMATTER = """
import runpy, sys
sys.modules["frontmatter"] = None  # any import of it now fails
sys.argv = ["engine", *sys.argv[1:]]
runpy.run_module("engine", run_name="__main__")
"""


def _without_frontmatter(code: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code, *args], cwd=SCRIPTS_ROOT, capture_output=True, text=True,
    )


@pytest.mark.parametrize("command", [
    ["--help"], ["board", "--help"], ["room", "--help"], ["board", "data", "--help"],
])
def test_registering_the_commands_needs_no_frontmatter(command):
    proc = _without_frontmatter(WITHOUT_FRONTMATTER, *command)
    assert proc.returncode == 0, proc.stderr[-2000:]


@pytest.mark.parametrize("module", ["engine.room_server.server", "engine.live.runner"])
def test_the_room_and_its_runs_load_without_frontmatter(module):
    proc = _without_frontmatter(
        f"import sys\nsys.modules['frontmatter'] = None\nimport {module}\n"
    )
    assert proc.returncode == 0, proc.stderr[-2000:]


def test_the_sandbox_check_reports_without_frontmatter():
    proc = _without_frontmatter(WITHOUT_FRONTMATTER, "room", "sandbox-check")
    assert "the sandbox tool is installed" in proc.stdout, proc.stderr[-2000:]

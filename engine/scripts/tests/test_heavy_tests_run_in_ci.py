"""`heavy` tests are off by default, so CI has to ask for them, or they run nowhere (GH#105)."""
import configparser
import shlex
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

REPO_ROOT = Path(__file__).resolve().parents[3]


def _marker_expression(command: str) -> str | None:
    """The `-m` that pytest obeys: the last one given to it."""
    words = shlex.split(command)
    after_pytest = words[words.index("pytest") + 1 :]
    given = [after_pytest[i + 1] for i, word in enumerate(after_pytest) if word == "-m"]
    return given[-1] if given else None


def test_the_default_run_leaves_heavy_tests_out():
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(REPO_ROOT / "pytest.ini", encoding="utf-8")
    assert _marker_expression("pytest " + ini["pytest"]["addopts"]) == "not heavy"


def test_ci_runs_every_test():
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    suite = [step["run"] for step in workflow["jobs"]["suite"]["steps"] if step.get("name") == "Suite"]
    assert [_marker_expression(run) for run in suite] == [""]

"""A cloud session clones the repositories side by side; `cloud_link.py` makes them one instance.

Measured 2026-12-26: without it `session_init.py --advisor sage-cto` answered "not in instance
registry. Known: (none hired)" on an instance with four hired advisors.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from init import cloud_link

SCRIPT = Path(cloud_link.__file__)


def _instance(parent: Path, name: str, main_repo: str, *advisors: str, code: bool = True) -> Path:
    data = parent / name
    (data / "agent-memory").mkdir(parents=True)
    (data / ".claude" / "agents").mkdir(parents=True)
    (data / "roster.yaml").write_text(f"github:\n  owner: acme\n  main_repo: {main_repo}\n")
    for advisor in advisors:
        (data / ".claude" / "agents" / f"{advisor}.md").write_text("---\nname: x\n---\n")
    if code:
        (parent / main_repo).mkdir()
        subprocess.run(["git", "init", "-q"], cwd=parent / main_repo, check=True)
        (parent / main_repo / ".gitignore").write_text(".conclave/\n")
    return data


def _run(cwd: Path, home: Path, *args: str, remote: str = "true") -> subprocess.CompletedProcess:
    home.mkdir(exist_ok=True)
    # User site-packages live under HOME, so keep the ones this interpreter already sees.
    env = {**os.environ, "HOME": str(home), "CLAUDE_CODE_REMOTE": remote,
           "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, env=env,
                          capture_output=True, text=True)


def test_the_linked_instance_knows_its_advisors(tmp_path, monkeypatch):
    work = tmp_path / "work"
    data = _instance(work, "acme-ai", "app", "vera-cto")
    done = _run(work, tmp_path / "home", "--advisor", "vera-cto")
    assert done.returncode == 0, done.stderr

    from enginelib.advisors import known_advisors
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(work / "app"))
    assert known_advisors(data) == {"vera-cto"}


def test_the_links_do_not_show_in_git_status(tmp_path):
    """`.conclave/` in .gitignore matches a directory and not a link."""
    work = tmp_path / "work"
    _instance(work, "acme-ai", "app", "vera-cto")
    _run(work, tmp_path / "home", "--advisor", "vera-cto")
    status = subprocess.run(["git", "status", "--short"], cwd=work / "app", capture_output=True, text=True)
    assert status.stdout == "?? .gitignore\n"


def test_a_second_run_changes_nothing(tmp_path):
    work, home = tmp_path / "work", tmp_path / "home"
    _instance(work, "acme-ai", "app", "vera-cto")
    exclude = work / "app" / ".git" / "info" / "exclude"
    _run(work, home, "--advisor", "vera-cto")
    first = (exclude.read_text(), (home / ".conclave-env").read_text())
    assert _run(work / "app", home, "--advisor", "vera-cto").returncode == 0
    assert (exclude.read_text(), (home / ".conclave-env").read_text()) == first


def test_the_env_file_makes_the_engine_importable_from_anywhere(tmp_path):
    work, home = tmp_path / "work", tmp_path / "home"
    _instance(work, "acme-ai", "app", "vera-cto")
    _run(work, home, "--advisor", "vera-cto")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    out = subprocess.run(
        ["bash", "-c", f". {home / '.conclave-env'}; {sys.executable} -m engine --help"],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert out.returncode == 0, out.stderr


def test_the_advisor_picks_the_instance(tmp_path):
    _instance(tmp_path / "work", "a-ai", "a", "sage-cto")
    b = _instance(tmp_path / "work", "b-ai", "b", "vera-cto")
    assert cloud_link.choose_data_root(cloud_link.find_data_roots(tmp_path / "work"), "vera-cto") == b


def test_forge_does_not_pick_the_one_instance_that_defines_it(tmp_path):
    """Forge ships everywhere; one instance also keeping a definition of it proves nothing."""
    _instance(tmp_path / "work", "a-ai", "a", "forge-chro")
    _instance(tmp_path / "work", "b-ai", "b", "vera-cto")
    with pytest.raises(cloud_link.LinkError, match="more than one instance"):
        cloud_link.choose_data_root(cloud_link.find_data_roots(tmp_path / "work"), "forge-chro")


def test_the_attached_project_settles_a_tie(tmp_path):
    _instance(tmp_path / "work", "a-ai", "a", code=False)
    b = _instance(tmp_path / "work", "b-ai", "b")
    assert cloud_link.choose_data_root(cloud_link.find_data_roots(tmp_path / "work"), "forge-chro") == b


def test_a_real_directory_is_never_replaced(tmp_path):
    work = tmp_path / "work"
    _instance(work, "acme-ai", "app", "vera-cto")
    (work / "app" / ".conclave").mkdir()
    done = _run(work, tmp_path / "home", "--advisor", "vera-cto")
    assert done.returncode == 1
    assert "nothing changed" in done.stderr
    assert not (work / "app" / ".conclave").is_symlink()


def test_a_missing_project_clone_is_named(tmp_path):
    work = tmp_path / "work"
    _instance(work, "acme-ai", "app", "vera-cto", code=False)
    done = _run(work, tmp_path / "home", "--advisor", "vera-cto")
    assert done.returncode == 1
    assert f"{work / 'app'} is missing" in done.stderr


def test_it_does_nothing_on_a_computer(tmp_path):
    work, home = tmp_path / "work", tmp_path / "home"
    _instance(work, "acme-ai", "app", "vera-cto")
    done = _run(work, home, "--advisor", "vera-cto", remote="")
    assert done.returncode == 0
    assert not (work / "app" / ".conclave").exists()
    assert not (home / ".conclave-env").exists()


def test_the_requirements_match_the_manifest():
    import tomllib

    from enginelib.provision import REQUIREMENTS
    manifest = tomllib.loads((SCRIPT.parents[1] / "pyproject.toml").read_text())
    assert sorted(REQUIREMENTS.values()) == sorted(manifest["project"]["dependencies"])

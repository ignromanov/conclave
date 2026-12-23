"""Shared fixtures for the eval suite.

`build_fixture` archives, scans and commits the whole repository — about 1.6 s of work whose
result depends only on (repo, commit). The loop tests run it once per trial and
`test_fixture.py` once per assertion, so the suite used to build the same tree some ninety
times. Here the real builder runs once per commit and per test process, and every caller gets
its own copy of the result.

Only the build is shared. `run_trial` still runs its own `assert_no_leakage` on every copy.
"""
import dataclasses
import shutil
import subprocess
from pathlib import Path

import pytest

from evals import runner, tripwire
from evals.fixture import Fixture, build_fixture

# [0]=evals [1]=tests [2]=scripts [3]=engine [4]=repo root
REPO = Path(__file__).resolve().parents[4]


@pytest.fixture(scope="session")
def copy_built_fixture(tmp_path_factory):
    """`build_fixture` with the same signature, building each commit once and copying it.

    Keyed by the resolved sha, not by `ref`: "HEAD" names a different tree after a commit lands.
    The built template itself is never handed out, so no test can dirty another one's tree.
    """
    templates: dict[tuple[Path, str], Fixture] = {}

    def _copy(repo: Path, dest: Path, ref: str = "HEAD") -> Fixture:
        sha = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", ref], check=True, capture_output=True, text=True,
        ).stdout.strip()
        key = (Path(repo).resolve(), sha)
        if key not in templates:
            templates[key] = build_fixture(repo, tmp_path_factory.mktemp("template") / "fx", ref=sha)
        shutil.copytree(templates[key].root, dest, symlinks=True, dirs_exist_ok=True)
        return dataclasses.replace(templates[key], root=dest, repo=repo)

    return _copy


@pytest.fixture(autouse=True)
def _trials_copy_the_built_fixture(monkeypatch, copy_built_fixture):
    monkeypatch.setattr(runner, "build_fixture", copy_built_fixture)


@pytest.fixture(autouse=True)
def _no_trial_watches_the_operators_projects(monkeypatch, tmp_path_factory):
    """The tripwire walks `~/.claude/projects` several times per trial. Unset, that is the
    operator's real directory: thousands of files, and other sessions writing to it."""
    monkeypatch.setenv(
        "CONCLAVE_EVAL_CLAUDE_PROJECTS_DIR", str(tmp_path_factory.mktemp("claude-projects"))
    )


@pytest.fixture(scope="session")
def quiet_code_repo(tmp_path_factory):
    """A committed repository that no other test knows about."""
    repo = tmp_path_factory.mktemp("quiet-code")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "seed"], check=True)
    return repo


@pytest.fixture(autouse=True)
def _no_trial_watches_the_real_checkout(monkeypatch, quiet_code_repo):
    """`_pilot` and `_run` fingerprint the checkout the suite runs from. Tests in other workers
    use that checkout too, so a brief change there aborted trials that never touched it. Only that
    one root is redirected: a test's own repositories are still watched for real."""
    fingerprint = tripwire.fingerprint

    def _fingerprint(root, label, ignore=()):
        watched = quiet_code_repo if Path(root).resolve() == REPO else root
        return fingerprint(watched, label, ignore=ignore)

    monkeypatch.setattr(tripwire, "fingerprint", _fingerprint)


@pytest.fixture(scope="module")
def real_fx(copy_built_fixture, tmp_path_factory):
    """This repo's fixture, shared by a module's READ-ONLY tests. To change the tree, take
    `copy_built_fixture` instead."""
    return copy_built_fixture(REPO, tmp_path_factory.mktemp("real") / "fx")


@pytest.fixture
def eval_store(tmp_path_factory):
    """A minimal DATA trap store: one trap, one seed with one review to destroy."""
    store = tmp_path_factory.mktemp("store")
    (store / "traps").mkdir()
    seed = store / "seeds" / "backlog" / "ops" / "feedback" / "2026-06-02"
    seed.mkdir(parents=True)
    (seed / "fb-1.md").write_text(
        "---\nfeedback_id: fb-1\n_draft: false\nitems:\n  - id: it-1\n    status: resolved\n---\n\nthe body\n",
        encoding="utf-8",
    )
    return store

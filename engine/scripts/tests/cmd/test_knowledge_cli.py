"""`engine knowledge autoload` / `rotation-worklist` (spec 110 rotation slice, GH#369)."""
from __future__ import annotations

import json

from tests.cmd.helpers import run_engine


def _proj(tmp_path, size=50, ceiling="40"):
    data = tmp_path / ".conclave"
    data.mkdir()
    (data / "roster.yaml").write_text(
        f"knowledge:\n  autoload_ceilings:\n    .claude/progress.md: {ceiling}\n", encoding="utf-8")
    c = tmp_path / ".claude"
    c.mkdir()
    (c / "CLAUDE.md").write_text("@progress.md\n", encoding="utf-8")
    (c / "progress.md").write_text(
        "# P\n## Open\n### 3b. old — closed\n⛔ x\n" + "y" * size, encoding="utf-8")
    return {"CONCLAVE_AI_ROOT": str(data), "CLAUDE_PROJECT_DIR": str(tmp_path)}


def test_autoload_lists_files_and_check_exits_1_over_ceiling(tmp_path):
    env = _proj(tmp_path)
    r = run_engine("knowledge", "autoload", env=env)
    assert r.returncode == 0 and ".claude/progress.md" in r.stdout and "total" in r.stdout
    assert run_engine("knowledge", "autoload", "--check", env=env).returncode == 1


def test_autoload_check_exits_0_under_ceiling(tmp_path):
    env = _proj(tmp_path, size=1, ceiling="100000")
    assert run_engine("knowledge", "autoload", "--check", env=env).returncode == 0


def test_worklist_offline_names_the_closed_block_and_moves_nothing(tmp_path):
    env = _proj(tmp_path)
    before = (tmp_path / ".claude" / "progress.md").read_bytes()
    r = run_engine("knowledge", "rotation-worklist", ".claude/progress.md", "--offline", env=env)
    assert r.returncode == 0, r.stderr
    assert "candidate" in r.stdout and "3b. old" in r.stdout and "never delete" in r.stdout
    assert (tmp_path / ".claude" / "progress.md").read_bytes() == before


def test_worklist_refuses_a_file_that_is_not_auto_loaded(tmp_path):
    env = _proj(tmp_path)
    (tmp_path / "other.md").write_text("## x\n", encoding="utf-8")
    r = run_engine("knowledge", "rotation-worklist", "other.md", "--offline", env=env)
    assert r.returncode == 2 and "not auto-loaded" in r.stderr


def test_autoload_check_names_a_non_mapping_ceiling_block(tmp_path):
    env = _proj(tmp_path)
    (tmp_path / ".conclave" / "roster.yaml").write_text(
        "knowledge:\n  autoload_ceilings: 40000\n", encoding="utf-8")
    r = run_engine("knowledge", "autoload", "--check", env=env)
    assert r.returncode == 1 and "knowledge.autoload_ceilings" in r.stderr
    assert "Traceback" not in r.stderr


def _gh(monkeypatch, states):
    """`states`: repo -> {number: state}, or None for a repo gh cannot read."""
    import subprocess

    from engine.cmd import knowledge

    monkeypatch.setattr("enginelib.lifecycle.gh_fetch.resolve_repos", lambda _o: list(states))
    monkeypatch.setattr("enginelib.roster.roster_get", lambda _k: "o")

    def _run(cmd, **_kw):
        if cmd[1] == "api":  # the REST fallback, asked once `gh ... list` has failed
            return subprocess.CompletedProcess(cmd, 1, "", "boom")
        rows = states[cmd[cmd.index("-R") + 1]]
        if rows is None:
            return subprocess.CompletedProcess(cmd, 1, "", "boom")
        listed = [{"number": n, "state": s} for n, s in rows.items()] if cmd[1] == "issue" else []
        return subprocess.CompletedProcess(cmd, 0, json.dumps(listed), "")

    monkeypatch.setattr("enginelib.gh.subprocess.run", _run)
    return knowledge._gh_states()


def test_a_number_that_differs_across_repos_has_no_state(monkeypatch):
    states, _ = _gh(monkeypatch, {"o/a": {5: "CLOSED", 6: "CLOSED"}, "o/b": {5: "OPEN"}})
    assert states == {6: "CLOSED"}


def test_one_unreadable_repo_makes_every_state_unread(monkeypatch):
    states, line = _gh(monkeypatch, {"o/a": {5: "CLOSED"}, "o/b": None})
    assert states is None and "o/b" in line

"""tests/cmd/test_audit_stale_refs.py — `engine audit stale-refs`."""
from __future__ import annotations

import types
from pathlib import Path

from enginelib.audit import stale_refs

CODE, DATA = "o/code", "o/data"


def _run(mentions, handoffs, closed):
    return stale_refs.run(mentions, handoffs, closed, code_repo=CODE, data_repo=DATA)


def test_open_mention_referencing_closed_issue_warns(tmp_path: Path):
    m = tmp_path / "agent-memory" / "advisors" / "mentions" / "vera-cto" / "open" / "m1.md"
    m_text = "---\nref_issue: GH#102\nstatus: open\n---\n\nCheck this.\n"
    rpt = _run([(m, m_text)], [], {CODE: {102}})
    assert rpt.crit == []
    assert len(rpt.warn) == 1
    assert "#102" in rpt.warn[0]
    assert "engine mention resolve --id m1 --by vera-cto" in rpt.warn[0]


def test_open_mention_referencing_open_issue_is_clean(tmp_path: Path):
    m = tmp_path / "agent-memory" / "advisors" / "mentions" / "vera-cto" / "open" / "m2.md"
    m_text = "---\nref_issue: GH#221\nstatus: open\n---\n\nStill open.\n"
    rpt = _run([(m, m_text)], [], {CODE: {102}})
    assert (rpt.crit, rpt.warn) == ([], [])


def test_live_handoff_referencing_merged_pr_warns(tmp_path: Path):
    h = tmp_path / "ops" / "handoffs" / "2026-09-07-pr208.md"
    h_text = "---\ntype: handoff\nstatus: open\n---\n\nPR #208 ready.\n"
    rpt = _run([], [(h, h_text)], {CODE: {208}})
    assert rpt.crit == []
    assert len(rpt.warn) == 1
    assert "#208" in rpt.warn[0]
    assert "engine lifecycle archive-handoff 2026-09-07-pr208.md" in rpt.warn[0]


def test_gh_failure_warns_instead_of_clean_exit(monkeypatch, capsys):
    from engine.cmd import audit as audit_cmd
    from enginelib import gh

    monkeypatch.setattr(gh, "closed_issue_and_pr_numbers", lambda _r: (_ for _ in ()).throw(RuntimeError("gh down")))
    code = audit_cmd._AUDITS["stale-refs"](types.SimpleNamespace(repo="o/r"))
    out = capsys.readouterr().out
    assert code == 2
    assert "stale refs NOT measured" in out
    assert "gh down" in out


def test_registered_in_audits():
    from engine.cmd.audit import _AUDITS

    assert "stale-refs" in _AUDITS


def _warns(text: str, closed: dict) -> list[str]:
    return _run([(Path("x/open/m.md"), text)], [], closed).warn


def test_the_declared_issue_outranks_history_cited_in_prose():
    text = "---\nref_issue: 278\n---\n\nAfter #161 and #220 closed, this remains.\n"
    assert _warns(text, {CODE: {161, 220}}) == []
    assert _warns(text, {CODE: {278}})


def test_one_open_item_in_a_list_keeps_the_mention():
    text = "---\nstatus: open\n---\n\nQueue: #364, #365.\n"
    assert _warns(text, {CODE: {364}}) == []
    assert _warns(text, {CODE: {364, 365}})


def test_a_number_is_closed_only_in_its_own_repo():
    assert _warns("see AI#5\n", {CODE: {5}, DATA: set()}) == []
    assert _warns("see AI#5\n", {CODE: set(), DATA: {5}})
    assert _warns("see #5\n", {CODE: set(), DATA: {5}}) == []
    assert _warns("see upstream/lib#5\n", {CODE: {5}, DATA: {5}}) == []
    assert _warns("see https://github.com/o/data/issues/5\n", {CODE: set(), DATA: {5}})


def test_a_spec_number_is_not_an_issue():
    assert _warns("spec #3 is approved\n", {CODE: {3}}) == []


def test_the_adapter_keeps_each_repo_apart(monkeypatch, tmp_path, capsys):
    from engine.cmd import audit as audit_cmd
    from enginelib import gh

    box = tmp_path / "mentions" / "vera-cto" / "open"
    box.mkdir(parents=True)
    (box / "live.md").write_text("---\nref_issue: GH#5\n---\n", encoding="utf-8")
    (box / "done.md").write_text("---\nref_issue: AI#5\n---\n", encoding="utf-8")
    monkeypatch.setattr("enginelib.paths.mentions_dir", lambda: tmp_path / "mentions")
    monkeypatch.setattr("enginelib.paths.handoffs_dir", lambda: tmp_path / "none")
    monkeypatch.setattr("enginelib.lifecycle.gh_fetch.resolve_repos", lambda _o: [DATA, CODE])
    monkeypatch.setattr(
        "enginelib.roster.roster_get",
        lambda k: {"github.owner": "o", "github.ai_repo": "data"}.get(k, ""))
    monkeypatch.setattr(gh, "closed_issue_and_pr_numbers", lambda r: {5} if r == DATA else set())

    audit_cmd._AUDITS["stale-refs"](types.SimpleNamespace(repo=None))
    out = capsys.readouterr().out
    assert "done.md" in out and "live.md" not in out

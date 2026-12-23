"""tests/cmd/test_audit_stale_refs.py — `engine audit stale-refs`."""
from __future__ import annotations

import types
from pathlib import Path

from enginelib.audit import stale_refs


def test_open_mention_referencing_closed_issue_warns(tmp_path: Path):
    m = tmp_path / "agent-memory" / "advisors" / "mentions" / "vera-cto" / "open" / "m1.md"
    m_text = "---\nref_issue: GH#102\nstatus: open\n---\n\nCheck this.\n"
    rpt = stale_refs.run([(m, m_text)], [], {102})
    assert rpt.crit == []
    assert len(rpt.warn) == 1
    assert "#102" in rpt.warn[0]
    assert "engine mention resolve --id m1 --by vera-cto" in rpt.warn[0]


def test_open_mention_referencing_open_issue_is_clean(tmp_path: Path):
    m = tmp_path / "agent-memory" / "advisors" / "mentions" / "vera-cto" / "open" / "m2.md"
    m_text = "---\nref_issue: GH#221\nstatus: open\n---\n\nStill open.\n"
    rpt = stale_refs.run([(m, m_text)], [], {102})
    assert (rpt.crit, rpt.warn) == ([], [])


def test_live_handoff_referencing_merged_pr_warns(tmp_path: Path):
    h = tmp_path / "ops" / "handoffs" / "2026-09-07-pr208.md"
    h_text = "---\ntype: handoff\nstatus: open\n---\n\nPR #208 ready.\n"
    rpt = stale_refs.run([], [(h, h_text)], {208})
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

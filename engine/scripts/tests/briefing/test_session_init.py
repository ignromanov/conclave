"""Tests for lifecycle/session-init.py — session initialization helper."""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time
from datetime import datetime
from pathlib import Path

import pytest
import session_init

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(content), encoding="utf-8")


def _make_root(tmp_path: Path) -> Path:
    """Scaffold a minimal .ai-like tmp root."""
    (tmp_path / "ops").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".claude").mkdir(parents=True, exist_ok=True)
    (tmp_path / "agent-memory" / "advisors" / "briefings").mkdir(parents=True, exist_ok=True)
    (tmp_path / "agent-memory" / "advisors" / "sessions").mkdir(parents=True, exist_ok=True)
    (tmp_path / "agent-memory" / "advisors" / "decisions").mkdir(parents=True, exist_ok=True)
    return tmp_path


# ---------------------------------------------------------------------------
# repo_root resolution
# ---------------------------------------------------------------------------

class TestRepoRoot:
    def test_env_override(self, tmp_path, monkeypatch):
        _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(tmp_path))
        result = session_init._repo_root()
        assert result == tmp_path.resolve()

    def test_legacy_alias_alone_raises(self, tmp_path, monkeypatch):
        """session_init reads the env directly rather than through repo_root(), so it
        needs the guard of its own — five of the six alias readers do."""
        _make_root(tmp_path)
        monkeypatch.delenv("CONCLAVE_AI_ROOT", raising=False)
        monkeypatch.setenv("VOIDPAY_AI_ROOT", str(tmp_path))
        with pytest.raises(RuntimeError, match="VOIDPAY_AI_ROOT is set"):
            session_init._repo_root()

    def test_missing_raises(self, tmp_path, monkeypatch):
        monkeypatch.delenv("VOIDPAY_AI_ROOT", raising=False)
        monkeypatch.setattr(session_init, "__file__", str(tmp_path / "x.py"))
        with pytest.raises(RuntimeError, match="cannot locate .ai root"):
            session_init._repo_root()


# ---------------------------------------------------------------------------
# Step 1b — resume scan
# ---------------------------------------------------------------------------

class TestResumeScan:
    def test_empty_dirs(self, tmp_path):
        root = _make_root(tmp_path)
        items, stale = session_init._step1b_resume_scan("kai-cto", root)
        assert items == []
        assert stale == []

    def _checkpoint(self, root: Path, advisor: str, token: str, *entries: tuple[str, str]):
        """Write a checkpoint record the way store.ensure/append would, under `root`."""
        from enginelib.checkpoint import record as _record

        path = root / "agent-memory" / "advisors" / "checkpoints" / f"2026-09-14-{advisor}-{token}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        body = (
            f"---\ntype: checkpoint\nowner: {advisor}\n"
            f"created: 2026-09-14T10:00:00-03:00\nsession: {token}\nschema_version: 1\n---\n\n"
        )
        for kind, text in entries:
            ev = ("commit:3e2f42f",) if kind == _record.KIND_DONE else ()
            body += _record.render(kind, text, evidence=ev) + "\n"
        path.write_text(body, encoding="utf-8")
        return path

    def test_an_earlier_sessions_checkpoint_is_reported_with_its_tally(self, tmp_path, monkeypatch):
        """R8's replacement consumer. The tally is the point: an operator resuming needs to
        know the abandoned session declared three units and finished one, which is exactly
        what no narrative handoff has ever reliably said."""
        from enginelib.checkpoint import record as _record

        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "current1-aaaa")
        root = _make_root(tmp_path)
        self._checkpoint(
            root, "kai-cto", "earlier1",
            (_record.KIND_INTENT, "A"), (_record.KIND_DONE, "A"),
            (_record.KIND_INTENT, "B"), (_record.KIND_INTENT, "C"),
        )
        items, _ = session_init._step1b_resume_scan("kai-cto", root)
        assert any(
            "checkpoint:" in i and "requested 3 · shipped 1 · lost 2" in i for i in items
        ), items

    def test_this_sessions_own_record_is_not_interrupted_work(self, tmp_path, monkeypatch):
        """Mutation: drop the token fence.

        main() creates this session's record BEFORE the scan runs, so without the fence
        every start reports its own empty record back to itself — a resume prompt that
        fires on every session is a resume prompt nobody reads.
        """
        from enginelib.checkpoint import record as _record

        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "current1-aaaa")
        root = _make_root(tmp_path)
        self._checkpoint(root, "kai-cto", "current1", (_record.KIND_INTENT, "current work"))
        items, _ = session_init._step1b_resume_scan("kai-cto", root)
        assert not any("checkpoint:" in i for i in items), items

    def test_an_empty_earlier_checkpoint_is_not_interrupted_work(self, tmp_path, monkeypatch):
        """A frontmatter-only checkpoint with zero entries has nothing to resume."""
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "current1-aaaa")
        root = _make_root(tmp_path)
        self._checkpoint(root, "kai-cto", "earlier1")
        items, _ = session_init._step1b_resume_scan("kai-cto", root)
        assert not any("checkpoint:" in i for i in items), items

    def test_a_checkpoint_with_only_a_torn_line_is_interrupted_work(self, tmp_path, monkeypatch):
        """Killed during its first append: nothing parsed, yet work was in flight."""
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "current1-aaaa")
        root = _make_root(tmp_path)
        path = self._checkpoint(root, "kai-cto", "earlier1")
        path.write_text(path.read_text(encoding="utf-8") + "- [requested: half a li", encoding="utf-8")
        items, _ = session_init._step1b_resume_scan("kai-cto", root)
        assert any("checkpoint:" in i and "torn 1" in i for i in items), items

    def test_a_resume_prompt_file_is_no_longer_read(self, tmp_path, monkeypatch):
        """**A6's instrument.** Restore the `ops/specs/*/resume-prompt.md` glob from git and
        this goes red.

        The glob had no producer — zero such files in DATA's working tree and zero ever
        added in its whole history, while 108's loop-map graded the consumer as working. R8
        gives such a consumer a producer or removes it in the same change. Asserting the
        absence is what stops it coming back the next time someone reads the loop-map.
        """
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "current1-aaaa")
        root = _make_root(tmp_path)
        _write(root / "ops" / "specs" / "085-test" / "resume-prompt.md", "# resume\n")
        items, stale = session_init._step1b_resume_scan("kai-cto", root)
        assert not any("spec-resume" in i for i in items + stale), items + stale

    def test_another_advisors_checkpoint_is_not_reported(self, tmp_path, monkeypatch):
        """Ownership is the `owner:` frontmatter, never the filename — the lesson
        `_detect_first_launch` already carries, so a renamed advisor keeps its history."""
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "current1-aaaa")
        root = _make_root(tmp_path)
        from enginelib.checkpoint import record as _record
        self._checkpoint(root, "nexus-ceo", "earlier1", (_record.KIND_INTENT, "theirs"))
        items, _ = session_init._step1b_resume_scan("kai-cto", root)
        assert not any("checkpoint:" in i for i in items), items

    def test_finds_handoff_for_advisor(self, tmp_path):
        root = _make_root(tmp_path)
        handoffs = root / "ops" / "handoffs"
        handoffs.mkdir(parents=True, exist_ok=True)
        _write(handoffs / f"{datetime.now():%Y-%m-%d}-kai-cto-session.md", "# handoff\n")
        items, _ = session_init._step1b_resume_scan("kai-cto", root)
        assert any("handoff" in i and "kai-cto" in i for i in items)

    def test_a_clone_does_not_refresh_an_old_handoff(self, tmp_path):
        """The file is new on this disk, as every file of a cloud session is; its name says May."""
        root = _make_root(tmp_path)
        handoffs = root / "ops" / "handoffs"
        handoffs.mkdir(parents=True, exist_ok=True)
        _write(handoffs / "2026-05-22-kai-cto-session.md", "# handoff\n")
        items, stale = session_init._step1b_resume_scan("kai-cto", root)
        assert not any("handoff" in i for i in items)
        assert any("handoff" in i and "age=0h" not in i for i in stale)

    def test_skips_other_advisor_handoff(self, tmp_path):
        root = _make_root(tmp_path)
        handoffs = root / "ops" / "handoffs"
        handoffs.mkdir(parents=True, exist_ok=True)
        _write(handoffs / "2026-05-22-nexus-ceo-session.md", "# handoff\n")
        items, stale = session_init._step1b_resume_scan("kai-cto", root)
        assert not any("nexus-ceo" in i for i in items + stale)


# ---------------------------------------------------------------------------
# Step 1c — reflexion extract
# ---------------------------------------------------------------------------

class TestReflexionExtract:
    def test_extracts_reflexion(self, tmp_path):
        f = tmp_path / "session.md"
        _write(f, textwrap.dedent("""\
            ---
            type: session
            owner: kai-cto
            reflexion: "always read briefing before diving into code"
            ---
            body text
        """))
        val = session_init._extract_reflexion(f)
        assert val == "always read briefing before diving into code"

    def test_empty_reflexion_returns_empty(self, tmp_path):
        f = tmp_path / "session.md"
        _write(f, textwrap.dedent("""\
            ---
            type: session
            reflexion: ""
            ---
        """))
        val = session_init._extract_reflexion(f)
        assert val == ""

    def test_dash_reflexion_ignored(self, tmp_path):
        root = _make_root(tmp_path)
        sess = root / "agent-memory" / "advisors" / "sessions"
        _write(sess / "2026-05-22-kai-cto-test.md", textwrap.dedent("""\
            ---
            reflexion: "—"
            ---
        """))
        items = session_init._step1c_reflexion("kai-cto", root)
        assert items == []

    def test_surfaces_non_empty_reflexion(self, tmp_path):
        root = _make_root(tmp_path)
        sess = root / "agent-memory" / "advisors" / "sessions"
        _write(sess / "2026-05-22-kai-cto-test.md", textwrap.dedent("""\
            ---
            reflexion: "check GH cache freshness before gh queries"
            ---
        """))
        items = session_init._step1c_reflexion("kai-cto", root)
        assert len(items) == 1
        assert "check GH cache" in items[0]

    def test_returns_at_most_three(self, tmp_path):
        root = _make_root(tmp_path)
        sess = root / "agent-memory" / "advisors" / "sessions"
        for i in range(5):
            _write(
                sess / f"2026-05-2{i}-kai-cto-sess{i}.md",
                f"---\nreflexion: \"tip {i}\"\n---\n",
            )
        items = session_init._step1c_reflexion("kai-cto", root)
        assert len(items) <= 3


# ---------------------------------------------------------------------------
# Overlay scan
# ---------------------------------------------------------------------------

class TestScanOverlays:
    def test_no_advisor_dir(self, tmp_path):
        root = _make_root(tmp_path)
        overlays = session_init._scan_overlays("kai-cto", root)
        assert overlays == []

    def test_detects_overlay(self, tmp_path, monkeypatch):
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        # D-4 paths: base under skills/advisor-contracts/references/, overlay under agent-memory/
        forge_contracts = root / "skills" / "advisor-contracts" / "references"
        advisor_contracts = root / "agent-memory" / "advisors" / "kai-cto" / "contracts"
        _write(forge_contracts / "session-lifecycle.md", "# base\n")
        _write(advisor_contracts / "session-lifecycle.md", "# overlay\n")
        overlays = session_init._scan_overlays("kai-cto", root)
        assert any("session-lifecycle.md" in o for o in overlays)

    def test_no_overlay_when_file_absent(self, tmp_path, monkeypatch):
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        forge_contracts = root / "skills" / "advisor-contracts" / "references"
        _write(forge_contracts / "session-lifecycle.md", "# base\n")
        # advisor contracts dir exists but doesn't contain the file
        (root / "agent-memory" / "advisors" / "kai-cto" / "contracts").mkdir(parents=True, exist_ok=True)
        overlays = session_init._scan_overlays("kai-cto", root)
        assert overlays == []


# ---------------------------------------------------------------------------
# Advisor discovery (registry-derived, not hardcoded — Forge invariant #7)
# ---------------------------------------------------------------------------

class TestKnownAdvisors:
    def test_discovers_registry_advisors(self, tmp_path):
        root = _make_root(tmp_path)
        # Advisors are now CC-discoverable agents at .claude/agents/<slug>.md (plugin layout)
        for slug in ("privacy-trust", "growth-monetization"):
            _write(root / ".claude" / "agents" / f"{slug}.md", "# advisor\n")
        assert session_init._known_advisors(root) == {"privacy-trust", "growth-monetization"}

    def test_excludes_non_advisor_agents(self, tmp_path):
        """forge-chro and exec-* stems are meta/executor agents — never hired advisors."""
        root = _make_root(tmp_path)
        _write(root / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        _write(root / ".claude" / "agents" / "forge-chro.md", "# meta\n")
        _write(root / ".claude" / "agents" / "exec-coder.md", "# exec\n")
        assert session_init._known_advisors(root) == {"privacy-trust"}

    def test_empty_registry_returns_empty(self, tmp_path):
        root = _make_root(tmp_path)
        assert session_init._known_advisors(root) == set()

    def test_conclave_data_root_uses_sibling_agents(self, tmp_path, monkeypatch):
        """Regression (start-firstrun it-2): when root is a `.conclave` DATA root and
        CLAUDE_PROJECT_DIR is unset, minted advisors live in the SIBLING
        root.parent/.claude/agents — not inside .conclave/."""
        monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
        data_root = tmp_path / ".conclave"
        data_root.mkdir()
        _write(tmp_path / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        assert session_init._known_advisors(data_root) == {"privacy-trust"}


# ---------------------------------------------------------------------------
# CLI arg validation
# ---------------------------------------------------------------------------

class TestMainArgValidation:
    def test_unknown_advisor_exits_1(self, monkeypatch):
        monkeypatch.setenv("CONCLAVE_AI_ROOT", "/nonexistent")
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", "/nonexistent")
        rc = session_init.main(["--advisor", "unknown-xyz"])
        assert rc == 1

    def test_registry_advisor_not_rejected(self, tmp_path, monkeypatch, capsys):
        """A hired advisor present in the instance registry must pass validation —
        regression for the hardcoded CANONICAL_ADVISORS VoidPay roster."""
        root = _make_root(tmp_path)
        # Plugin layout: advisors are now at .claude/agents/<slug>.md
        _write(root / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root))
        # stub heavy post-validation steps — we only assert validation accepts the advisor
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        monkeypatch.setattr(session_init, "_step1b_resume_scan", lambda a, r: ([], []))
        monkeypatch.setattr(session_init, "_step1c_reflexion", lambda a, r: [])
        monkeypatch.setattr(session_init, "_scan_overlays", lambda a, r: [])
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                        lambda: session_init.CadenceGuard([]))
        rc = session_init.main(["--advisor", "privacy-trust"])
        assert rc != 1
        assert "not in instance registry" not in capsys.readouterr().err

    def test_missing_advisor_flag(self):
        with pytest.raises(SystemExit):
            session_init.main([])

    def test_seeds_hot_skeleton_when_missing(self, tmp_path, monkeypatch, capsys):
        """#49b: main() seeds a well-formed hot.md if absent, so the first
        `engine file decision` this session can't crash on a missing section."""
        root = _make_root(tmp_path)
        _write(root / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root))
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        monkeypatch.setattr(session_init, "_step1b_resume_scan", lambda a, r: ([], []))
        monkeypatch.setattr(session_init, "_step1c_reflexion", lambda a, r: [])
        monkeypatch.setattr(session_init, "_scan_overlays", lambda a, r: [])
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                        lambda: session_init.CadenceGuard([]))

        hot = root / "agent-memory" / "hot.md"
        assert not hot.is_file()
        session_init.main(["--advisor", "privacy-trust"])
        assert hot.is_file()
        text = hot.read_text(encoding="utf-8")
        for header in ("## Now", "## Recent decisions", "## Watch"):
            assert header in text

    def _now_bullets(self, hot: Path) -> list[str]:
        out, inside = [], False
        for line in hot.read_text(encoding="utf-8").split("\n"):
            if line == "## Now":
                inside = True
                continue
            if inside and line.startswith("## "):
                break
            if inside and line.startswith("- "):
                out.append(line)
        return out

    def _run(self, root: Path, monkeypatch, advisor: str = "privacy-trust") -> None:
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root))
        monkeypatch.setenv("LOCK_DIR", str(root / "locks"))
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        monkeypatch.setattr(session_init, "_step1b_resume_scan", lambda a, r: ([], []))
        monkeypatch.setattr(session_init, "_step1c_reflexion", lambda a, r: [])
        monkeypatch.setattr(session_init, "_scan_overlays", lambda a, r: [])
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                        lambda: session_init.CadenceGuard([]))
        session_init.main(["--advisor", advisor])

    def test_registers_the_session_in_now(self, tmp_path, monkeypatch):
        """#149: Now's only producer. The structural gate proves the call is written;
        only running main() proves it resolves the same hot.md the seed step wrote —
        append() resolves its own path via enginelib.paths, while the seed above is
        handed an explicit one from session_init's deliberately divergent _repo_root.
        """
        root = _make_root(tmp_path)
        _write(root / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        self._run(root, monkeypatch)

        bullets = self._now_bullets(root / "agent-memory" / "hot.md")
        assert len(bullets) == 1, f"Now should hold exactly this session: {bullets}"
        assert "privacy-trust" in bullets[0]
        assert "waiting for first append" not in bullets[0]

    def test_reopening_refreshes_rather_than_stacks(self, tmp_path, monkeypatch):
        """Re-running session-init for an already-open advisor must not add a second
        line — Now is a set of open sessions, not a log of every start."""
        root = _make_root(tmp_path)
        _write(root / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        self._run(root, monkeypatch)
        self._run(root, monkeypatch)

        bullets = self._now_bullets(root / "agent-memory" / "hot.md")
        assert len(bullets) == 1, f"re-init stacked a duplicate: {bullets}"


class TestUnclosedSessionIsSurfaced:
    """#229 / spec 117 R9+A4: a start may not erase an unclosed session record.

    session_init used to open with an unconditional
    `hot.remove("now", advisor, hot.SESSION_OPEN)`, so every start silently deleted
    whatever the previous one left. Of the 9 `session open` entries this instance ever
    committed to Now, 4 disappeared with no close — the drain is where they went.
    """

    def _bullets(self, hot_md: Path, header: str) -> list[str]:
        out, inside = [], False
        for line in hot_md.read_text(encoding="utf-8").split("\n"):
            if line == header:
                inside = True
                continue
            if inside and line.startswith("## "):
                break
            if inside and line.startswith("- "):
                out.append(line)
        return out

    def _threads(self, hot_md: Path) -> list[str]:
        return self._bullets(hot_md, "## Open threads")

    def _run(self, root: Path, monkeypatch, token: str) -> None:
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root))
        monkeypatch.setenv("LOCK_DIR", str(root / "locks"))
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", token)
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        monkeypatch.setattr(session_init, "_step1b_resume_scan", lambda a, r: ([], []))
        monkeypatch.setattr(session_init, "_step1c_reflexion", lambda a, r: [])
        monkeypatch.setattr(session_init, "_scan_overlays", lambda a, r: [])
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                        lambda: session_init.CadenceGuard([]))
        session_init.main(["--advisor", "privacy-trust"])

    def _root(self, tmp_path: Path) -> Path:
        root = _make_root(tmp_path)
        _write(root / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        return root

    def test_a_session_that_never_closed_survives_the_next_start(self, tmp_path, monkeypatch):
        """The A4 instrument. Restoring the unconditional drain reddens this."""
        root = self._root(tmp_path)
        self._run(root, monkeypatch, "aaaaaaaa-1111")
        self._run(root, monkeypatch, "bbbbbbbb-2222")

        hot_md = root / "agent-memory" / "hot.md"
        threads = self._threads(hot_md)
        assert len(threads) == 1, f"the unclosed session was erased, not superseded: {threads}"
        assert "never closed" in threads[0]
        assert "aaaaaaaa" in threads[0], threads[0]

    def test_the_new_session_is_the_only_one_in_now(self, tmp_path, monkeypatch):
        """Superseding is a move, not a copy: Now stays a set of live sessions."""
        root = self._root(tmp_path)
        self._run(root, monkeypatch, "aaaaaaaa-1111")
        self._run(root, monkeypatch, "bbbbbbbb-2222")

        bullets = self._bullets(root / "agent-memory" / "hot.md", "## Now")
        assert len(bullets) == 1, bullets
        assert "bbbbbbbb" in bullets[0], bullets[0]

    def test_the_unclosed_session_is_printed(self, tmp_path, monkeypatch, capsys):
        """A4: the start *prints* it. Evidence kept in a file nobody reads at start
        is evidence lost more slowly, not evidence kept."""
        root = self._root(tmp_path)
        self._run(root, monkeypatch, "aaaaaaaa-1111")
        capsys.readouterr()
        self._run(root, monkeypatch, "bbbbbbbb-2222")

        captured = capsys.readouterr()
        assert "never closed" in captured.out + captured.err

    def test_the_same_session_reopening_says_nothing(self, tmp_path, monkeypatch, capsys):
        """session-init runs twice per Claude session — the SessionStart hook for every
        advisor, then the bound advisor's skill. A false 'never closed' on every start
        is worse than none, because the operator learns to ignore the true one."""
        root = self._root(tmp_path)
        self._run(root, monkeypatch, "aaaaaaaa-1111")
        capsys.readouterr()
        self._run(root, monkeypatch, "aaaaaaaa-1111")

        captured = capsys.readouterr()
        assert "never closed" not in captured.out + captured.err
        assert self._threads(root / "agent-memory" / "hot.md") == ["- (none)"]


# ---------------------------------------------------------------------------
# Resolved-findings surfacing (G2) — must track the #49b bullet format
# ---------------------------------------------------------------------------

class TestLoadResolvedFindings:
    def test_matches_section_aware_bullet_format(self, tmp_path):
        """#49b: archive writes findings as '- [ts] agent: [RESOLVED …] team.<adv>: …'
        bullets — the surfacing reader must match by substring, not startswith."""
        root = _make_root(tmp_path)
        _write(
            root / "agent-memory" / "hot.md",
            "## Recent decisions\n\n"
            "- [2026-07-06T00:00+0000] quorum: [RESOLVED fb-1] team.kai-cto: fixed X (was low)\n"
            "- [2026-07-06T00:00+0000] quorum: [RESOLVED fb-2] team.other: y (was low)\n",
        )
        found = session_init._load_resolved_findings("kai-cto", root)
        assert len(found) == 1
        assert "team.kai-cto" in found[0]

    def test_matches_bare_agent_slug_format(self, tmp_path):
        """feedback_archive writes '] <slug>:' where <slug> is location.skill OR,
        when absent, the bare agent slug. Real hot.md lines are bare ('] forge:'),
        so the surfacing reader must match the bare form too — not only 'team.<adv>'."""
        root = _make_root(tmp_path)
        _write(
            root / "agent-memory" / "hot.md",
            "## Recent decisions\n\n"
            "- [2026-07-06T00:00+0000] forge: [RESOLVED fb-1] forge: fixed X (was low)\n"
            "- [2026-07-06T00:00+0000] quorum: [RESOLVED fb-2] quorum: y (was low)\n",
        )
        found = session_init._load_resolved_findings("forge", root)
        assert len(found) == 1
        assert "] forge:" in found[0]

    def test_absent_hot_returns_empty(self, tmp_path):
        root = _make_root(tmp_path)
        assert session_init._load_resolved_findings("kai-cto", root) == []


# ---------------------------------------------------------------------------
# Step 1 — load_briefing (mocked subprocess)
# ---------------------------------------------------------------------------


def _patch_engine_run(monkeypatch, *, gh_code=0, briefing_code=0, briefing_stdout="", calls=None):
    """Intercept the `python -m engine …` subprocess calls _step1_load_briefing makes.

    gh-fetch → gh_code, briefing build → briefing_code, git-fetch → 0 (hermetic);
    anything else falls through to the real subprocess.run. Replaces the old
    fake-`gh-fetch.sh` mocking after gh-fetch was ported to the engine module.

    briefing_stdout simulates the build's `wrote=`/`unchanged=` line — the build-and-
    compare result _step1_load_briefing branches on (#14).

    Pass a dict as `calls` to also record the kwargs each intercepted call was given,
    keyed by verb — the command-matching predicates then live in exactly one place.
    """
    _real_run = subprocess.run
    codes = {"gh-fetch": gh_code, "git-fetch": 0, "briefing": briefing_code}
    stdouts = {"gh-fetch": "", "git-fetch": "", "briefing": briefing_stdout}

    def _verb(cmd):
        if cmd[1:5] == ["-m", "engine", "lifecycle", "gh-fetch"]:
            return "gh-fetch"
        if cmd[1:5] == ["-m", "engine", "lifecycle", "git-fetch"]:
            return "git-fetch"
        if cmd[1:4] == ["-m", "engine", "briefing"]:
            return "briefing"
        return None

    def _mock_run(cmd, **kwargs):
        verb = _verb(cmd) if isinstance(cmd, list) else None
        if verb is None:
            return _real_run(cmd, **kwargs)
        if calls is not None:
            calls[verb] = kwargs
        return subprocess.CompletedProcess(
            args=cmd, returncode=codes[verb], stdout=stdouts[verb], stderr=""
        )

    monkeypatch.setattr(session_init.subprocess, "run", _mock_run)


class TestGhFetchRemoteCwd:
    """H6 — gh-fetch must never fall back to the ENGINE's own git origin.

    `gh_fetch.resolve_repos()` layers roster → local git remote → refuse. The middle layer runs
    `git remote get-url origin` in `CONCLAVE_GIT_REMOTE_CWD`, defaulting to the child's cwd. That
    cwd was `engine/scripts`, so an instance with a null roster resolved the engine's own repo and
    fetched a stranger's issue board into the advisor briefing. Pin it to the consumer project.
    """

    def _briefing(self, root: Path) -> None:
        path = root / "agent-memory" / "advisors" / "briefings" / "kai-cto.md"
        path.write_text("# briefing\n", encoding="utf-8")

    def test_pins_remote_cwd_to_claude_project_dir(self, tmp_path, monkeypatch):
        root = _make_root(tmp_path / "data")
        project = tmp_path / "project"
        project.mkdir()
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
        self._briefing(root)

        calls: dict[str, dict] = {}
        _patch_engine_run(monkeypatch, calls=calls)
        session_init._step1_load_briefing("kai-cto", root)

        env = calls["gh-fetch"].get("env")
        assert env is not None, "gh-fetch spawned with inherited env — remote cwd left unpinned"
        assert env.get("CONCLAVE_GIT_REMOTE_CWD") == str(project)

        git_env = calls["git-fetch"].get("env")
        assert git_env is not None, "git-fetch spawned with inherited env — remote cwd left unpinned"
        assert git_env.get("CONCLAVE_GIT_REMOTE_CWD") == str(project)

    def test_falls_back_to_data_root_parent(self, tmp_path, monkeypatch):
        """No CLAUDE_PROJECT_DIR: a `.conclave` DATA root's project is its parent."""
        project = tmp_path / "project"
        root = _make_root(project / ".conclave")
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
        self._briefing(root)

        calls: dict[str, dict] = {}
        _patch_engine_run(monkeypatch, calls=calls)
        session_init._step1_load_briefing("kai-cto", root)

        assert calls["gh-fetch"]["env"].get("CONCLAVE_GIT_REMOTE_CWD") == str(project)
        assert calls["git-fetch"]["env"].get("CONCLAVE_GIT_REMOTE_CWD") == str(project)

    def test_never_points_at_the_engine_checkout(self, tmp_path, monkeypatch):
        """The regression itself: the pinned dir must not be the engine's own tree."""
        root = _make_root(tmp_path / "data")
        project = tmp_path / "project"
        project.mkdir()
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
        self._briefing(root)

        calls: dict[str, dict] = {}
        _patch_engine_run(monkeypatch, calls=calls)
        session_init._step1_load_briefing("kai-cto", root)

        pinned = calls["gh-fetch"]["env"]["CONCLAVE_GIT_REMOTE_CWD"]
        assert pinned != calls["gh-fetch"].get("cwd")

        git_pinned = calls["git-fetch"]["env"]["CONCLAVE_GIT_REMOTE_CWD"]
        assert git_pinned != calls["git-fetch"].get("cwd")

    def test_caller_supplied_value_is_not_overridden(self, tmp_path, monkeypatch):
        """The env var is an existing test/ops seam — pinning must not clobber a deliberate one."""
        root = _make_root(tmp_path / "data")
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path / "project"))
        monkeypatch.setenv("CONCLAVE_GIT_REMOTE_CWD", str(tmp_path / "explicit"))
        self._briefing(root)

        calls: dict[str, dict] = {}
        _patch_engine_run(monkeypatch, calls=calls)
        session_init._step1_load_briefing("kai-cto", root)

        assert calls["gh-fetch"]["env"]["CONCLAVE_GIT_REMOTE_CWD"] == str(tmp_path / "explicit")
        assert calls["git-fetch"]["env"]["CONCLAVE_GIT_REMOTE_CWD"] == str(tmp_path / "explicit")

    def test_empty_value_is_treated_as_unset(self, tmp_path, monkeypatch):
        """`setdefault` kept an empty string, and `_git_remote_slug` reads empty as unset —
        so `export CONCLAVE_GIT_REMOTE_CWD=` silently restored the leak this pin closes."""
        root = _make_root(tmp_path / "data")
        project = tmp_path / "project"
        project.mkdir()
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
        monkeypatch.setenv("CONCLAVE_GIT_REMOTE_CWD", "")
        self._briefing(root)

        calls: dict[str, dict] = {}
        _patch_engine_run(monkeypatch, calls=calls)
        session_init._step1_load_briefing("kai-cto", root)

        assert calls["gh-fetch"]["env"]["CONCLAVE_GIT_REMOTE_CWD"] == str(project)
        assert calls["git-fetch"]["env"]["CONCLAVE_GIT_REMOTE_CWD"] == str(project)

    def test_relative_project_dir_is_resolved_before_the_child_changes_cwd(
        self, tmp_path, monkeypatch
    ):
        """The child runs in engine/scripts, so a relative CLAUDE_PROJECT_DIR must be made
        absolute here — `.` handed over verbatim resolves to the engine checkout."""
        root = _make_root(tmp_path / "data")
        project = tmp_path / "project"
        project.mkdir()
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        monkeypatch.chdir(project)
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", ".")
        monkeypatch.delenv("CONCLAVE_GIT_REMOTE_CWD", raising=False)
        self._briefing(root)

        calls: dict[str, dict] = {}
        _patch_engine_run(monkeypatch, calls=calls)
        session_init._step1_load_briefing("kai-cto", root)

        assert calls["gh-fetch"]["env"]["CONCLAVE_GIT_REMOTE_CWD"] == str(project)
        assert calls["git-fetch"]["env"]["CONCLAVE_GIT_REMOTE_CWD"] == str(project)


class TestStep1LoadBriefing:
    def test_build_unchanged_returns_0(self, tmp_path, monkeypatch):
        """#14: build-and-compare, not mtime — an `unchanged=` build result returns 0
        regardless of how old the briefing file is."""
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        briefing = root / "agent-memory" / "advisors" / "briefings" / "kai-cto.md"
        briefing.write_text("# briefing\n", encoding="utf-8")

        _patch_engine_run(
            monkeypatch, gh_code=0, briefing_stdout=f"[briefing-build] unchanged={briefing}\n"
        )

        code, lines = session_init._step1_load_briefing("kai-cto", root)
        assert code == 0
        assert any("unchanged" in ln for ln in lines)

    def test_gh_refresh_unchanged_briefing_returns_0(self, tmp_path, monkeypatch):
        """Regression (fb-1780512267-6f009e/it-1): a gh cache-refresh (exit 2) on an
        UNCHANGED briefing must still return 0. Exit 2 is reserved for an actual briefing
        regen; leaking gh_code==2 here falsely signals 'briefing regenerated'.
        """
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        briefing = root / "agent-memory" / "advisors" / "briefings" / "kai-cto.md"
        briefing.write_text("# briefing\n", encoding="utf-8")

        _patch_engine_run(
            monkeypatch, gh_code=2, briefing_stdout=f"[briefing-build] unchanged={briefing}\n"
        )

        code, lines = session_init._step1_load_briefing("kai-cto", root)
        assert code == 0, f"unchanged briefing + gh-refresh must return 0, got {code}"
        assert any("unchanged" in ln for ln in lines)
        assert any("briefing-path" in ln for ln in lines)

    def test_content_change_triggers_regen(self, tmp_path, monkeypatch):
        """#14: a `wrote=` build result (real content change) returns 2 — independent
        of the briefing file's age, since mtime is no longer consulted at all."""
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        briefing = root / "agent-memory" / "advisors" / "briefings" / "kai-cto.md"
        briefing.write_text("# old\n", encoding="utf-8")

        _patch_engine_run(
            monkeypatch, gh_code=0, briefing_code=0,
            briefing_stdout=f"[briefing-build] wrote={briefing}\n",
        )

        code, lines = session_init._step1_load_briefing("kai-cto", root)
        assert code == 2
        assert any("regenerated" in ln for ln in lines)

    def test_gh_fetch_failure_does_not_abort_the_step(self, tmp_path, monkeypatch):
        """Was test_gh_fetch_failure_returns_3, which pinned the #76 defect in place:
        it asserted the early `return 3` that starved no-GitHub instances of a briefing.
        See TestGhFetchFailureIsNonFatal for the full contract."""
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))

        _patch_engine_run(monkeypatch, gh_code=1)

        code, lines = session_init._step1_load_briefing("kai-cto", root)
        assert code != 3
        assert any("FAILED" in ln for ln in lines)


# ---------------------------------------------------------------------------
# Cadence guard (feedback triage check)
# ---------------------------------------------------------------------------

# A value only the scaffolded feedback_triage.py can produce, asserted by the two
# absence tests in TestCadenceGuard so that "no skipped line" cannot be satisfied by a
# run in which the fake never executed. Under a no-op seam the REAL feedback_triage.py
# runs against the tmp DATA root, fails, and the guard emits
# `  feedback: warning — feedback_triage.py --check exited 1, skipping cadence check` —
# one string that satisfies every absence assertion in this class. Measured 2026-09-15
# by replacing the `_pin_engine_root` body with `return`: 1 of the 3 tests added with
# the skipped-review banner went red, and both absence controls stayed green.
#
# Deliberately NOT named `CADENCE_FAKE`. That token is the live closing predicate of
# GH#215 (`file-contains`, root `code`, this file), and #215 is about SIX of this
# class's eight tests. Writing the token here would let `feedback_verify --apply`
# auto-close #215 on a file where its own defect survives in the six tests this commit
# does not touch — a predicate satisfied by a string rather than by the fix.
_FAKE_ONLY_UNREACHABLE = 4242


class TestCadenceGuard:
    """Tests for _step_cadence_guard — prints feedback: line when triage is due.

    Every test here scaffolds a fake `feedback_triage.py` and asserts on what the guard
    renders from its output. That shape has one failure mode, and on 2026-09-15 eight of
    this class's fourteen tests had it: when the seam that points the guard at the fake
    breaks, the guard runs the REAL feedback_triage.py instead, that run fails, and the
    guard emits one warning line — a line generic enough to satisfy every loose assertion
    here at once (GH#215). Measured by replacing `_pin_engine_root`'s body with `return`:
    6 of 14 went red and 8 stayed green.

    The proof is therefore taken in an autouse fixture rather than in each test, because
    the defect is precisely that a test can forget to take it. The scaffolded script
    touches a marker when it executes; the fixture asserts the marker exists after the
    test. A test that deliberately scaffolds no script opts out with
    `@pytest.mark.no_fake_triage`, and that opt-out is visible in the test's own source
    instead of being the silent default it used to be.
    """

    _RAN_MARKER = ".the-fake-triage-ran"

    @pytest.fixture(autouse=True)
    def _the_fake_must_have_run(self, request, tmp_path):
        """Fail any test whose scaffolded feedback_triage.py never executed.

        Autouse and post-hoc on purpose: an assertion a test has to remember to make is
        the assertion these eight tests did not make. Checked after the test body so it
        cannot mask the test's own failure — a genuine assertion error surfaces first.
        """
        yield
        if request.node.get_closest_marker("no_fake_triage") is not None:
            return
        marker = tmp_path / "engine" / "scripts" / "feedback" / self._RAN_MARKER
        assert marker.exists(), (
            "the scaffolded feedback_triage.py never ran, so every assertion above was "
            "made about some OTHER engine's output — most likely the real one, whose "
            "failure warning is generic enough to satisfy them (GH#215)"
        )

    @staticmethod
    def _pin_engine_root(monkeypatch, root: Path) -> None:
        """Point the guard at the scaffolded feedback_triage.py under `root`.

        CONCLAVE_ENGINE_ROOT used to be this seam, and is not one any more (GH#187): a
        lifecycle script now dispatches its sibling helpers from its own copy and nothing
        else, because that variable is inherited by every process on the machine and so
        beat `__file__` in exactly the case the fallback existed for. Patching the resolver
        states what these tests actually need — a different helper location — instead of
        borrowing a production override that no longer exists.
        """
        monkeypatch.setattr(session_init, "_engine_root", lambda: root / "engine")

    def _make_triage_marker(self, root: Path, age_days: float) -> Path:
        """Create last-triage marker with given age in days."""
        import os
        marker = root / "ops" / "feedback" / "_index" / "last-triage"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
        old_time = time.time() - age_days * 86400
        os.utime(marker, (old_time, old_time))
        return marker

    def _make_feedback_script(
        self, root: Path, *, triage_due: bool, open_items: int = 5, exit_code: int = 0,
        skipped_invalid: int | None = None, unreachable: int | None = None,
    ) -> Path:
        """Scaffold a fake feedback_triage.py that prints the expected --check output.

        `skipped_invalid=None` omits the key entirely, which is what an engine older
        than 2026-09-15 prints — the guard must render nothing rather than 0 there,
        for the same reason it already drops the new_reviews clause.

        `unreachable` exists for the absence tests below and defaults to omitted, so
        the six older tests see byte-identical output. It is the one key the guard
        renders regardless of `triage_due`, which is what makes it usable as proof
        that this script — and not the real one — produced the lines under assertion.
        """
        scripts = root / "engine" / "scripts"
        feedback_dir = scripts / "feedback"
        feedback_dir.mkdir(parents=True, exist_ok=True)
        due_str = "true" if triage_due else "false"
        skipped_line = (
            "" if skipped_invalid is None
            else f"    print('skipped_invalid_reviews={skipped_invalid}')\n"
        )
        unreachable_line = (
            "" if unreachable is None
            else f"    print('unreachable_accepted={unreachable}')\n"
        )
        script = feedback_dir / "feedback_triage.py"
        script.write_text(
            f"import sys\n"
            f"from pathlib import Path\n"
            # Touched before anything else, so the proof survives a non-zero exit path.
            f"Path(__file__).with_name({self._RAN_MARKER!r}).touch()\n"
            f"if '--check' in sys.argv:\n"
            f"    print('triage_due={due_str}')\n"
            f"    print('open_items={open_items}')\n"
            f"{unreachable_line}"
            f"{skipped_line}"
            f"    sys.exit({exit_code})\n"
            f"sys.exit({exit_code})\n",
            encoding="utf-8",
        )
        return script

    def test_cadence_due_when_marker_stale(self, tmp_path, monkeypatch):
        """mtime > 7 days → feedback: line printed."""
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_triage_marker(root, age_days=8)
        self._make_feedback_script(root, triage_due=True, open_items=3)
        lines = session_init._step_cadence_guard().lines
        assert any("feedback:" in ln for ln in lines)
        assert any("triage due" in ln.lower() for ln in lines)

    def test_cadence_due_when_15_or_more_reviews(self, tmp_path, monkeypatch):
        """≥15 new reviews → feedback: line printed."""
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_triage_marker(root, age_days=1)  # fresh marker, not stale by time
        self._make_feedback_script(root, triage_due=True, open_items=15)
        lines = session_init._step_cadence_guard().lines
        # The rendered clause, not merely "feedback:" — the guard's own failure warning
        # carries that prefix too, which is how this assertion used to hold with the
        # fake never running (GH#215).
        assert any("triage due — 15 open items" in ln for ln in lines), lines

    def test_no_cadence_line_when_not_due(self, tmp_path, monkeypatch):
        """Fresh marker + few reviews → no feedback: line."""
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_triage_marker(root, age_days=1)
        self._make_feedback_script(root, triage_due=False, open_items=2)
        lines = session_init._step_cadence_guard().lines
        assert not any("feedback:" in ln for ln in lines)

    def test_no_marker_means_due(self, tmp_path, monkeypatch):
        """No last-triage marker → triage due."""
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_feedback_script(root, triage_due=True, open_items=0)
        lines = session_init._step_cadence_guard().lines
        assert any("triage due — 0 open items" in ln for ln in lines), lines

    def test_skipped_invalid_reviews_gets_its_own_line(self, tmp_path, monkeypatch):
        """A corpus the run could not fully read must say so, even on a quiet session.

        Before 2026-09-15 triage aborted on a schema-invalid author-complete review and
        this guard rendered "exited 1, skipping cadence check". Triage now continues, so
        without this line the banner would report open_items and new_reviews computed
        from a corpus missing those reviews and claim nothing about the gap — the same
        silence the abort produced, behind a green exit code.
        """
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_triage_marker(root, age_days=1)
        self._make_feedback_script(root, triage_due=False, open_items=2,
                                   skipped_invalid=2)

        lines = session_init._step_cadence_guard().lines

        assert any("2 author-complete review(s) skipped" in ln for ln in lines), lines
        # Independent of triage_due, exactly like the unreachable_accepted clause.
        assert not any("triage due" in ln.lower() for ln in lines), lines
        assert any("--finalize" in ln for ln in lines), lines

    def test_no_skipped_line_when_nothing_was_skipped(self, tmp_path, monkeypatch):
        """The control: a clean run must not print the count.

        `--check` prints `skipped_invalid_reviews=0` unconditionally because it is
        machine-read and an absent key cannot be told from a zero. The banner is the
        opposite consumer: a line reading "0 skipped" at every session start is the
        noise that made the previous warning invisible.

        Paired with a positive assertion on `_FAKE_ONLY_UNREACHABLE` — see that
        constant. An absence assertion alone is satisfied by the guard's own failure
        line, which is GH#215's defect and was reproduced against this test.
        """
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_triage_marker(root, age_days=1)
        self._make_feedback_script(root, triage_due=False, open_items=2,
                                   skipped_invalid=0,
                                   unreachable=_FAKE_ONLY_UNREACHABLE)

        lines = session_init._step_cadence_guard().lines

        assert any(str(_FAKE_ONLY_UNREACHABLE) in ln for ln in lines), (
            f"the scaffolded script is not what ran: {lines}"
        )
        assert not any("skipped" in ln for ln in lines), lines

    def test_older_engine_without_the_key_renders_nothing(self, tmp_path, monkeypatch):
        """An absent key is not a measured zero — drop the clause, do not assert 0.

        Same pairing as the test above: the sentinel proves the engine under assertion
        is the scaffolded one, so "the key was absent" cannot be satisfied by a run in
        which every key was absent because the fake never executed.
        """
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_triage_marker(root, age_days=1)
        self._make_feedback_script(root, triage_due=False, open_items=2,
                                   unreachable=_FAKE_ONLY_UNREACHABLE)

        lines = session_init._step_cadence_guard().lines

        assert any(str(_FAKE_ONLY_UNREACHABLE) in ln for ln in lines), (
            f"the scaffolded script is not what ran: {lines}"
        )
        assert not any("skipped" in ln for ln in lines), lines

    def test_the_captured_diagnosis_reaches_the_banner(self, tmp_path, monkeypatch):
        """GH#266: `capture_output=True` held both streams and the failure branch read
        neither, so the banner told the reader to act on lines it had just discarded.

        The assertion is the one the issue asked for — a token planted in stderr must
        reach the rendered lines — and not "a warning line exists", which was already
        true of the broken code. Measured 2026-09-14: five session-inits printed
        `exited 1, skipping cadence check` and nothing else, while the same command run
        by hand named six rejected files and the field each failed on.
        """
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        feedback_dir = root / "engine" / "scripts" / "feedback"
        feedback_dir.mkdir(parents=True, exist_ok=True)
        (feedback_dir / "feedback_triage.py").write_text(
            f"import sys\nfrom pathlib import Path\n"
            f"Path(__file__).with_name({self._RAN_MARKER!r}).touch()\n"
            f"print('REJECT ops/feedback/x.md: 1 validation error', file=sys.stderr)\n"
            f"sys.exit(1)\n",
            encoding="utf-8")

        lines = session_init._step_cadence_guard().lines

        assert any("REJECT ops/feedback/x.md" in ln for ln in lines), (
            f"the diagnosis was captured and discarded again: {lines}")

    def test_a_long_diagnosis_is_bounded_and_says_so(self, tmp_path, monkeypatch):
        """The control for the test above: the cure must not become the disease.

        This renders at the top of every session, so echoing an unbounded stderr — one
        REJECT block per malformed review, on a corpus that currently has twelve — is the
        noise that made the previous warning invisible in the first place. The overflow
        is reported as a count rather than dropped, because a silently truncated
        diagnosis is the defect this pair exists to close.
        """
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        feedback_dir = root / "engine" / "scripts" / "feedback"
        feedback_dir.mkdir(parents=True, exist_ok=True)
        (feedback_dir / "feedback_triage.py").write_text(
            f"import sys\nfrom pathlib import Path\n"
            f"Path(__file__).with_name({self._RAN_MARKER!r}).touch()\n"
            f"for i in range(20):\n"
            f"    print(f'REJECT line {{i}}', file=sys.stderr)\n"
            f"sys.exit(1)\n",
            encoding="utf-8")

        lines = session_init._step_cadence_guard().lines

        assert len(lines) <= session_init._CADENCE_DETAIL_LINES + 2, (
            f"the banner grew without bound: {lines}")
        assert any("REJECT line 0" in ln for ln in lines), lines
        assert not any("REJECT line 19" in ln for ln in lines), lines
        assert any("17 more line(s)" in ln for ln in lines), (
            f"what was withheld must be counted, not silently dropped: {lines}")

    @pytest.mark.no_fake_triage
    def test_missing_triage_script_returns_warning(self, tmp_path, monkeypatch):
        """If feedback_triage.py doesn't exist → returns a warning line, does not crash.

        The only test here that scaffolds no script, hence the opt-out marker. Its former
        assertion was `isinstance(lines, list)`, which the function's signature already
        guarantees and which therefore held for every possible output including the one
        this test exists to forbid.
        """
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        lines = session_init._step_cadence_guard().lines
        assert any("not found" in ln for ln in lines), lines
        # "not found" and "exited N" are different diagnoses; rendering the second here
        # would mean the guard reached some other engine's script.
        assert not any("exited" in ln for ln in lines), lines

    def test_nonzero_exit_empty_stdout_emits_warning_not_silence(self, tmp_path, monkeypatch):
        """Non-zero exit + empty stdout must surface a warning, not collapse to "nothing due".

        Reproduces the defect: result.returncode was never inspected, so a script that
        exits non-zero (e.g. the interpreter-floor guard firing under a stale system
        python3) produced no triage_due= line, and the guard silently returned [] —
        indistinguishable from "checked, nothing due".
        """
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        scripts = root / "engine" / "scripts"
        feedback_dir = scripts / "feedback"
        feedback_dir.mkdir(parents=True, exist_ok=True)
        script = feedback_dir / "feedback_triage.py"
        # Exit 42, not 1: the real feedback_triage.py also exits 1, so "exited 1" is a
        # string a run of the WRONG script produces just as readily (GH#215). A code no
        # other engine returns makes the assertion name this script and no other.
        script.write_text(
            f"import sys\nfrom pathlib import Path\n"
            f"Path(__file__).with_name({self._RAN_MARKER!r}).touch()\n"
            f"sys.exit(42)\n",
            encoding="utf-8")
        lines = session_init._step_cadence_guard().lines
        assert lines, "a failed check must be reported, never silently equal to []"
        assert any("exited 42" in ln for ln in lines), lines

    def test_nonzero_exit_with_parseable_line_still_warns(self, tmp_path, monkeypatch):
        """Non-zero exit invalidates a parsed triage_due= line, even if one is present.

        A script that exits non-zero has signalled it did not complete correctly;
        trusting partial/incidental stdout from a failed run would let a crash masquerade
        as a real answer. The guard must warn rather than report "triage due" or "not due".
        """
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_feedback_script(root, triage_due=True, open_items=7, exit_code=42)
        lines = session_init._step_cadence_guard().lines
        assert any("exited 42" in ln for ln in lines), lines
        assert not any(ln.startswith("  feedback: triage due") for ln in lines)

    def _make_feedback_script_with_unreachable(
        self, root: Path, *, triage_due: bool, unreachable: int | None,
        open_items: int = 5,
    ) -> Path:
        """Scaffold a fake feedback_triage.py that also prints unreachable_accepted=.

        `unreachable=None` omits the key entirely, simulating an engine older than
        this task — the absent-vs-zero distinction the parser must preserve.
        """
        scripts = root / "engine" / "scripts"
        feedback_dir = scripts / "feedback"
        feedback_dir.mkdir(parents=True, exist_ok=True)
        due_str = "true" if triage_due else "false"
        # The indent belongs to the line, not to the f-string that embeds it. Written the
        # other way round — `f"    {unreachable_line}"` with an unindented value — the
        # `unreachable=None` case left a bare four-space indent glued to the next line and
        # the scaffolded script raised IndentationError at compile time. It had done so
        # since the helper was written: the guard saw a non-zero exit, rendered its generic
        # warning, and both `not any(...)` assertions in that test held over it. Verified
        # against origin/master on 2026-09-15 by compiling the generated source.
        unreachable_line = (
            f"    print('unreachable_accepted={unreachable}')\n"
            if unreachable is not None else ""
        )
        script = feedback_dir / "feedback_triage.py"
        script.write_text(
            f"import sys\n"
            f"from pathlib import Path\n"
            f"Path(__file__).with_name({self._RAN_MARKER!r}).touch()\n"
            f"if '--check' in sys.argv:\n"
            f"    print('triage_due={due_str}')\n"
            f"    print('open_items={open_items}')\n"
            f"{unreachable_line}"
            f"    sys.exit(0)\n"
            f"sys.exit(0)\n",
            encoding="utf-8",
        )
        return script

    def test_session_init_renders_unreachable_line_when_non_zero(self, tmp_path, monkeypatch):
        """The unreachable-accepted line must render even when triage is NOT due —
        this is the property the session_init restructure exists to guarantee. Today's
        live data masks a broken (early-return) implementation because triage happens
        to be due; pinning triage_due=false here is the only way to certify it."""
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_feedback_script_with_unreachable(
            root, triage_due=False, unreachable=30
        )
        lines = session_init._step_cadence_guard().lines
        assert any("reachable by nothing" in ln for ln in lines)
        assert any("30" in ln for ln in lines)
        assert not any(ln.startswith("  feedback: triage due") for ln in lines)

    def test_session_init_drops_the_line_when_the_key_is_absent(self, tmp_path, monkeypatch):
        """No unreachable_accepted= key in --check output → no line, and never a bare
        0 standing in for "not measured" (Global Constraint 3)."""
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_feedback_script_with_unreachable(
            root, triage_due=False, unreachable=None
        )
        lines = session_init._step_cadence_guard().lines
        assert not any("reachable by nothing" in ln for ln in lines)
        # Was `not any("0" in ln ...)`: a bare-character search that would also fire on
        # "10 open items". The claim is about this clause rendering a zero, not about the
        # digit appearing anywhere in the banner.
        assert not any("accepted items" in ln for ln in lines), lines

    def test_session_init_drops_the_line_when_zero(self, tmp_path, monkeypatch):
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_feedback_script_with_unreachable(
            root, triage_due=False, unreachable=0
        )
        lines = session_init._step_cadence_guard().lines
        assert not any("reachable by nothing" in ln for ln in lines)

    def test_uses_sys_executable_not_bare_python3(self, tmp_path, monkeypatch):
        """The invoked interpreter must be sys.executable, matching the sibling subprocess
        calls in this file — not a bare 'python3' that may resolve to a pre-floor interpreter
        off PATH."""
        root = _make_root(tmp_path)
        self._pin_engine_root(monkeypatch, root)
        self._make_feedback_script(root, triage_due=False, open_items=0)
        captured = {}
        real_run = subprocess.run

        def fake_run(cmd, *args, **kwargs):
            captured["cmd"] = cmd
            return real_run(cmd, *args, **kwargs)

        monkeypatch.setattr(session_init.subprocess, "run", fake_run)
        session_init._step_cadence_guard()
        assert captured["cmd"][0] == sys.executable
        # cmd[0] alone is sys.executable whichever script the guard found; naming cmd[1]
        # is what makes this test about the guard's dispatch rather than about Python.
        assert captured["cmd"][1] == str(
            root / "engine" / "scripts" / "feedback" / "feedback_triage.py"), captured


# ---------------------------------------------------------------------------
# render_dashboard — advisor-agnostic string entrypoint
# ---------------------------------------------------------------------------

class TestRenderDashboard:
    def test_empty_data_root_returns_non_crashing_string(self, tmp_path):
        """Empty/uninitialized data root (no advisors) → non-empty, non-crashing string."""
        root = _make_root(tmp_path)
        result = session_init.render_dashboard(root)
        assert isinstance(result, str)
        assert len(result) > 0

    def test_seeded_advisor_appears_in_dashboard(self, tmp_path, monkeypatch):
        """When ≥1 advisor is seeded, their slug appears in the rendered string."""
        root = _make_root(tmp_path)
        _write(root / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        monkeypatch.setattr(session_init, "_step1b_resume_scan", lambda a, r: ([], []))
        monkeypatch.setattr(session_init, "_step1c_reflexion", lambda a, r: [])
        monkeypatch.setattr(session_init, "_scan_overlays", lambda a, r: [])
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                        lambda: session_init.CadenceGuard([]))
        result = session_init.render_dashboard(root)
        assert "privacy-trust" in result

    def test_the_overview_starts_no_fetch_and_no_build(self, tmp_path, monkeypatch):
        """Reddens under: calling _advisor_summary per advisor again (#141, #321)."""
        root = _make_root(tmp_path)
        for advisor in ("privacy-trust", "vera-cto"):
            _write(root / ".claude" / "agents" / f"{advisor}.md", "# advisor\n")
        _write(root / "agent-memory" / "advisors" / "sessions" / "2026-09-14-x.md",
               "---\nadvisor: vera-cto\n---\n")
        _write(root / "ops" / "handoffs" / f"{datetime.now():%Y-%m-%d}-vera-cto-x.md", "# Handoff\n\n**To**: vera-cto\n")

        def _no_fetch(advisor, root):
            raise AssertionError(f"fetched for {advisor}")

        monkeypatch.setattr(session_init, "_step1_load_briefing", _no_fetch)
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                            lambda: session_init.CadenceGuard([]))
        result = session_init.render_dashboard(root)
        _write(root / "ops" / "handoffs" / f"{datetime.now():%Y-%m-%d}-y.md", "# Handoff\n\n**To**: privacy-trust\n")
        assert "  privacy-trust — no session yet" in result
        assert "  privacy-trust — no session yet, unfinished: handoffs 1" in session_init.render_dashboard(root)
        assert "  vera-cto — unfinished: handoffs 1" in result
        assert "ERROR" not in result

    def test_critical_feedback_appears_once_for_the_roster(self, tmp_path, monkeypatch):
        root = _make_root(tmp_path)
        _write(root / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        monkeypatch.setattr(session_init, "_step1b_resume_scan", lambda a, r: ([], []))
        monkeypatch.setattr(session_init, "_step1c_reflexion", lambda a, r: [])
        monkeypatch.setattr(session_init, "_scan_overlays", lambda a, r: [])
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                        lambda: session_init.CadenceGuard([]))
        _write(root / ".claude" / "agents" / "vera-cto.md", "# advisor\n")
        monkeypatch.setattr(session_init, "_check_critical_feedback_pending", lambda r: 2)
        result = session_init.render_dashboard(root)
        assert result.count("feedback_critical: 2") == 1


class TestDamagedRecords:
    """#374: a record edited by hand after the close is seen by the next session start."""

    def _root(self, tmp_path: Path, monkeypatch, fm: str) -> Path:
        root = _make_root(tmp_path)
        for advisor in ("privacy-trust", "vera-cto"):
            _write(root / ".claude" / "agents" / f"{advisor}.md", "# advisor\n")
        _write(root / "agent-memory" / "advisors" / "sessions" / "2026-09-14-x.md",
               f"---\n{fm}\n---\n\nbody\n")
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root))
        monkeypatch.setenv("LOCK_DIR", str(root / "locks"))
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                            lambda: session_init.CadenceGuard([]))
        return root

    def test_session_start_names_the_damaged_record(self, tmp_path, monkeypatch, capsys):
        """Reddens under: removing the step from main()."""
        self._root(tmp_path, monkeypatch, "issues: [#26]")
        assert session_init.main(["--advisor", "privacy-trust"]) == 0
        out = capsys.readouterr().out
        assert "  records: 1 damaged" in out
        assert "2026-09-14-x.md" in out

    def test_the_dashboard_says_it_once_for_all_advisors(self, tmp_path, monkeypatch):
        """The corpus is the instance's, not an advisor's. Reddens under: moving the step
        into _advisor_summary, which repeats the walk and the line per advisor."""
        root = self._root(tmp_path, monkeypatch, "issues: [#26]")
        assert session_init.render_dashboard(root).count("  records: 1 damaged") == 1

    def test_a_clean_corpus_prints_no_line(self, tmp_path, monkeypatch, capsys):
        root = self._root(tmp_path, monkeypatch, "issues: [26]")
        session_init.main(["--advisor", "privacy-trust"])
        assert "records:" not in capsys.readouterr().out
        assert "records:" not in session_init.render_dashboard(root)

    def test_a_check_that_could_not_run_is_a_warning(self, tmp_path, monkeypatch, capsys):
        root = self._root(tmp_path, monkeypatch, "issues: [26]")
        (root / "agent-memory/advisors/sessions/bin.md").write_bytes(b"---\n\xff\n---\n")
        assert session_init.main(["--advisor", "privacy-trust"]) == 0
        assert "  records: warning — " in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Forge as META-advisor (spec 099 Task 8 — AC9/AC10/AC11)
# ---------------------------------------------------------------------------

class TestForgeMetaAdvisor:
    def test_meta_advisors_is_forge(self):
        """AC11 anchor: the meta set names the forge advisor explicitly.

        Asserted at its home rather than through `session_init`, which merely
        imported it. That re-export vanished the moment session_init stopped
        needing the name itself (#69) — and a test reaching a constant through
        whichever module happens to import it pins an accident, not the anchor.
        """
        from enginelib.advisors import META_ADVISORS
        assert "forge-chro" in META_ADVISORS

    def test_forge_absent_from_dashboard(self, tmp_path):
        """AC10: forge is not auto-enumerated among hired advisors."""
        agents = tmp_path / ".claude" / "agents"
        agents.mkdir(parents=True)
        (agents / "forge-chro.md").write_text("---\nname: forge-chro\n---\n")
        (agents / "iris.md").write_text("---\nname: iris\n---\n")
        assert session_init._known_advisors(tmp_path) == {"iris"}

    def test_forge_admitted_by_main(self, monkeypatch, tmp_path, capsys):
        """AC9: session_init --advisor forge-chro is not rejected by main()."""
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(tmp_path))
        (tmp_path / "ops").mkdir()
        (tmp_path / ".claude").mkdir()
        monkeypatch.setattr(
            session_init, "_advisor_summary",
            lambda a, r: (0, [f"[session-init] advisor={a}"]),
        )
        rc = session_init.main(["--advisor", "forge-chro"])
        assert rc == 0
        assert "advisor=forge-chro" in capsys.readouterr().out

    def test_gh_fetch_runs_for_meta_advisors(self, monkeypatch, tmp_path):
        """A meta-advisor has no domain *board*; it can still have an issue queue.

        Replaces test_gh_fetch_skipped_for_meta, which asserted the defect (#204): the
        skip left the gh-cache with no refresh path at all, so it could only get older —
        23 days at the time of filing, rendering 5 closed issues as open work and hiding
        45 live ones. That test also could not have caught its own subject: it looked for
        "gh-fetch.sh" in the command line, and gh-fetch had been ported to
        `python -m engine lifecycle gh-fetch`, so its `called["gh"]` was False either way.
        """
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        calls: dict = {}
        _patch_engine_run(monkeypatch, gh_code=2, calls=calls)

        _, lines = session_init._step1_load_briefing("forge-chro", root)

        assert "gh-fetch" in calls, (
            f"gh-fetch was not invoked for a meta-advisor — the cache cannot refresh: {lines}"
        )
        assert not any("skipped (meta-advisor)" in ln for ln in lines), lines


class TestGhFetchFailureIsNonFatal:
    """#76 — gh-fetch failure returned 3 BEFORE the mtime-guard, so an instance whose
    roster declares no repos (gh-fetch fails every run) never reached briefing build
    and no non-meta advisor ever got a briefing at all."""

    def test_briefing_build_is_still_reached(self, tmp_path, monkeypatch):
        """The regression that mattered: the build subprocess was never invoked."""
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        calls: dict = {}
        _patch_engine_run(monkeypatch, gh_code=1, calls=calls)

        code, lines = session_init._step1_load_briefing("kai-cto", root)

        assert "briefing" in calls, f"briefing build was never reached: {lines}"
        assert code == 2, f"expected regen exit 2, got {code}: {lines}"
        assert any("briefing-path:" in ln for ln in lines)

    def test_failure_is_surfaced_as_degraded_not_swallowed(self, tmp_path, monkeypatch):
        """Non-fatal must not mean silent — false-clean is the other failure mode."""
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        _patch_engine_run(monkeypatch, gh_code=1)

        _, lines = session_init._step1_load_briefing("kai-cto", root)

        assert any("gh-fetch: FAILED" in ln for ln in lines)
        assert any("degraded:" in ln for ln in lines), (
            "a degraded run must carry a machine-readable marker, not just a FAILED line"
        )

    def test_healthy_gh_fetch_emits_no_degraded_marker(self, tmp_path, monkeypatch):
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        _patch_engine_run(monkeypatch, gh_code=0)

        _, lines = session_init._step1_load_briefing("kai-cto", root)

        assert not any("degraded:" in ln for ln in lines)

    def test_briefing_build_failure_is_still_fatal(self, tmp_path, monkeypatch):
        """Non-fatal gh-fetch must not weaken the gate that DOES matter."""
        root = _make_root(tmp_path)
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root / "engine"))
        _patch_engine_run(monkeypatch, gh_code=1, briefing_code=1)

        code, _ = session_init._step1_load_briefing("kai-cto", root)

        assert code == 1


# ---------------------------------------------------------------------------
# Step 1b — handoff delivery (#202)
# ---------------------------------------------------------------------------

def _hire(root: Path, *slugs: str) -> None:
    """Seed the agent registry the resume-scan resolves a declared recipient against."""
    for slug in slugs:
        _write(root / ".claude" / "agents" / f"{slug}.md", f"# {slug}\n")


def _handoff(root: Path, name: str, to: str | None) -> Path:
    """Write a handoff carrying the template's own header line, or none at all."""
    header = f"> **From**: forge-chro | **To**: {to} | **Date**: 2026-09-01\n" if to else ""
    path = root / "ops" / "handoffs" / name
    _write(path, f"# Handoff: {name}\n\n{header}\n---\n\nbody\n")
    return path


class TestHandoffDelivery:
    """#202 — a handoff's filename is keyed to its author, the scan to its recipient.

    The two never met: `{date}-{from}-{slug}.md` matched `*-{recipient}-*.md` only when
    the recipient happened to appear inside the slug. Invisible because 14 of the 15
    handoffs ever written were self-addressed, where both keys are the same string.
    """

    def test_reaches_the_declared_recipient(self, tmp_path):
        root = _make_root(tmp_path)
        _hire(root, "kosmos-cxo", "sage-cto")
        h = _handoff(root, "2026-09-01-forge-chro-display-contract.md", "kosmos-cxo")

        live, stale = session_init._step1b_resume_scan("kosmos-cxo", root)

        assert any(h.name in ln for ln in live + stale), "recipient never saw the handoff"

    def test_does_not_stay_with_the_author(self, tmp_path):
        root = _make_root(tmp_path)
        _hire(root, "kosmos-cxo", "sage-cto")
        h = _handoff(root, "2026-09-01-forge-chro-display-contract.md", "kosmos-cxo")

        live, stale = session_init._step1b_resume_scan("forge-chro", root)

        assert not any(h.name in ln for ln in live + stale), (
            "the author is still shown work they addressed to someone else"
        )

    def test_recipient_survives_an_emoji_and_a_parenthetical(self, tmp_path):
        """Real header: `**To**: sage-cto 🦉 (forge co-owns #52 + #49-contract)`."""
        root = _make_root(tmp_path)
        _hire(root, "sage-cto")
        h = _handoff(
            root,
            "2026-07-05-forge-chro-fix-triage-epics.md",
            "sage-cto 🦉 (forge co-owns #52 + #49-contract)",
        )

        live, stale = session_init._step1b_resume_scan("sage-cto", root)

        assert any(h.name in ln for ln in live + stale)

    def test_prose_recipient_keeps_the_author_keyed_fallback(self, tmp_path):
        """`**To**: next session` names nobody. Six legacy files read like this; they
        must keep author-scan behaviour rather than vanish from every list."""
        root = _make_root(tmp_path)
        _hire(root, "sage-cto", "kosmos-cxo")
        h = _handoff(root, "2026-07-09-sage-cto-charter-shipped.md", "next session")

        live, stale = session_init._step1b_resume_scan("sage-cto", root)
        other_live, other_stale = session_init._step1b_resume_scan("kosmos-cxo", root)

        assert any(h.name in ln for ln in live + stale), "legacy handoff lost its author"
        assert not any(h.name in ln for ln in other_live + other_stale)

    def test_absent_to_line_keeps_the_author_keyed_fallback(self, tmp_path):
        root = _make_root(tmp_path)
        _hire(root, "sage-cto")
        h = _handoff(root, "2026-07-27-sage-cto-publication-blockers.md", None)

        live, stale = session_init._step1b_resume_scan("sage-cto", root)

        assert any(h.name in ln for ln in live + stale)

    def test_a_retired_alias_is_not_a_recipient(self, tmp_path):
        """`**To**: forge` predates the 106 rename and resolves to no hired advisor.
        It must degrade to the author-keyed name, not address nobody at all."""
        root = _make_root(tmp_path)
        _hire(root, "keel-coo")
        h = _handoff(root, "2026-07-03-keel-coo-post-start-dogfood.md", "forge")

        live, stale = session_init._step1b_resume_scan("keel-coo", root)

        assert any(h.name in ln for ln in live + stale)

    def test_an_empty_roster_falls_back_wholesale(self, tmp_path):
        """A fresh instance has hired nobody: every recipient is unresolvable, and the
        scan must behave exactly as it did before rather than deliver nothing."""
        root = _make_root(tmp_path)
        h = _handoff(root, "2026-09-01-forge-chro-bootstrap.md", "kosmos-cxo")

        live, stale = session_init._step1b_resume_scan("forge-chro", root)

        assert any(h.name in ln for ln in live + stale)

    def test_the_archive_stays_invisible(self, tmp_path):
        """Terminal state is the file's location (#55). Reading recipients must not
        turn the non-recursive glob into a recursive walk."""
        root = _make_root(tmp_path)
        _hire(root, "kosmos-cxo")
        archived = root / "ops" / "handoffs" / "archive" / "2026-07-01-x-done.md"
        _write(archived, "> **From**: forge-chro | **To**: kosmos-cxo\n")

        live, stale = session_init._step1b_resume_scan("kosmos-cxo", root)

        assert not any(archived.name in ln for ln in live + stale)


# ---------------------------------------------------------------------------
# First launch detection (GH#169)
# ---------------------------------------------------------------------------

def _session(root: Path, name: str, advisor: str | None) -> Path:
    """A closed-session record, owned by frontmatter the way the ledger writes it."""
    front = f"---\nadvisor: {advisor}\ndate: 2026-09-01\nslug: x\n---\n" if advisor else ""
    path = root / "agent-memory" / "advisors" / "sessions" / name
    _write(path, f"{front}\n## Goal\n\nx\n")
    return path


class TestFirstLaunchDetection:
    """An advisor is on its first launch until the ledger holds a session of its own.

    The predicate is deliberately NOT the `AWAITING_FIRST_LAUNCH` sentinel: that value
    lives in the briefing, and `briefing build` rewrites the briefing on every single
    start. #169 is what a durable flag stored in a regenerated cache looks like.
    """

    def test_no_session_record_means_first_launch(self, tmp_path):
        root = _make_root(tmp_path)
        assert session_init._detect_first_launch("kai-cto", root)[0] is True

    def test_one_session_record_ends_it(self, tmp_path):
        root = _make_root(tmp_path)
        _session(root, "2026-09-01-kai-cto-bootstrap.md", "kai-cto")
        assert session_init._detect_first_launch("kai-cto", root)[0] is False

    def test_another_advisors_session_does_not_count(self, tmp_path):
        root = _make_root(tmp_path)
        _session(root, "2026-09-01-sage-cto-work.md", "sage-cto")
        assert session_init._detect_first_launch("kai-cto", root)[0] is True

    def test_ownership_is_frontmatter_not_filename(self, tmp_path):
        """A record whose NAME says kai-cto and whose field says otherwise belongs to
        the field — the same rule files_for_advisor enforces everywhere else."""
        root = _make_root(tmp_path)
        _session(root, "2026-09-01-kai-cto-work.md", "sage-cto")
        assert session_init._detect_first_launch("kai-cto", root)[0] is True

    def test_missing_sessions_dir_is_first_launch(self, tmp_path):
        """A freshly bootstrapped instance has no ledger at all — that is first launch
        for everyone, not a crash and not a silent False."""
        root = tmp_path
        (root / ".claude").mkdir(parents=True, exist_ok=True)
        assert session_init._detect_first_launch("kai-cto", root)[0] is True

    def test_reason_is_stated_in_words(self, tmp_path):
        """Absence is not zero: the verdict carries why, so a reader can tell a measured
        `no` from an instrument that did not run."""
        root = _make_root(tmp_path)
        is_first, reason = session_init._detect_first_launch("kai-cto", root)
        assert is_first and reason
        _session(root, "2026-09-01-kai-cto-bootstrap.md", "kai-cto")
        is_first, reason = session_init._detect_first_launch("kai-cto", root)
        assert not is_first and reason


class TestFirstLaunchIsAlwaysReported:
    def test_summary_emits_yes_for_a_fresh_advisor(self, tmp_path, monkeypatch):
        root = _make_root(tmp_path)
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        _, lines = session_init._advisor_summary("kai-cto", root)
        assert any(ln.startswith("  first-launch: yes") for ln in lines), lines

    def test_summary_emits_no_once_the_ledger_has_a_record(self, tmp_path, monkeypatch):
        root = _make_root(tmp_path)
        _session(root, "2026-09-01-kai-cto-bootstrap.md", "kai-cto")
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        _, lines = session_init._advisor_summary("kai-cto", root)
        assert any(ln.startswith("  first-launch: no") for ln in lines), lines

    def test_the_verdict_survives_the_briefing_rebuild(self, tmp_path, monkeypatch):
        """The #169 regression, stated as the property that failed.

        The old design read `AWAITING_FIRST_LAUNCH` out of the briefing, and Step 1
        rebuilds the briefing over it before any agent can look. Simulate exactly that:
        the stub is on disk holding the sentinel, and the build replaces it. The verdict
        must be unchanged, because it never depended on that file.
        """
        root = _make_root(tmp_path)
        briefing = root / "agent-memory" / "advisors" / "briefings" / "kai-cto.md"
        _write(briefing, "# Briefing\n\nAWAITING_FIRST_LAUNCH\n")

        def _rebuild(advisor, r):
            briefing.write_text("# Briefing — kai-cto\n\nreal content\n", encoding="utf-8")
            return 2, ["  briefing-build: regenerated (1ms)"]

        monkeypatch.setattr(session_init, "_step1_load_briefing", _rebuild)
        _, lines = session_init._advisor_summary("kai-cto", root)

        assert "AWAITING_FIRST_LAUNCH" not in briefing.read_text(encoding="utf-8")
        assert any(ln.startswith("  first-launch: yes") for ln in lines), lines

    def test_the_line_precedes_the_briefing_rows(self, tmp_path, monkeypatch):
        """Ordering is a legibility claim, not a correctness one — but it is the claim
        the protocol's Step 1a makes, so it is asserted rather than hoped for."""
        root = _make_root(tmp_path)
        monkeypatch.setattr(
            session_init, "_step1_load_briefing", lambda a, r: (0, ["  briefing: unchanged (1ms)"])
        )
        _, lines = session_init._advisor_summary("kai-cto", root)
        idx = [i for i, ln in enumerate(lines) if ln.startswith("  first-launch:")]
        brief = [i for i, ln in enumerate(lines) if ln.startswith("  briefing")]
        assert idx and brief and idx[0] < brief[0], lines


class TestReflexionExtractBlockScalar:
    """#256 changed the writer to emit `reflexion:` as a YAML block scalar so a value
    containing ": " stops breaking the frontmatter. This reader is line-based and takes
    the remainder of the `reflexion:` line, which for a block scalar is the indicator
    itself. Measured on the live corpus the same day: the first record written after
    #256 merged surfaced as the literal `|-`.

    A reflexion is what session-init hands the next session as a prior, so the failure
    is silent and total: the line is present, non-empty, not "—", and carries nothing.
    """

    def test_block_scalar_reflexion_is_read_not_its_indicator(self, tmp_path):
        f = tmp_path / "session.md"
        _write(f, """\
            ---
            advisor: kai-cto
            reflexion: |-
              The gate passed: the mutation did not.
            ---
            body
        """)
        val = session_init._extract_reflexion(f)
        assert val != "|-", "the block indicator was returned instead of the value"
        assert val == "The gate passed: the mutation did not."

    def test_multiline_block_scalar_joins_to_one_line(self, tmp_path):
        """session-init renders one bullet per reflexion, so a multi-line value must
        arrive as a single line rather than truncated to its first."""
        f = tmp_path / "session.md"
        _write(f, """\
            ---
            advisor: kai-cto
            reflexion: |-
              First: the instrument blocked the work.
              Second: the reader never saw it.
            ---
        """)
        val = session_init._extract_reflexion(f)
        assert "the instrument blocked the work" in val
        assert "the reader never saw it" in val, "later lines of the block were dropped"
        assert "\n" not in val, "a reflexion must render as a single bullet line"

    def test_plain_scalar_still_works(self, tmp_path):
        """The corpus holds both shapes and will for as long as history does."""
        f = tmp_path / "session.md"
        _write(f, """\
            ---
            reflexion: a plain one-line value
            ---
        """)
        assert session_init._extract_reflexion(f) == "a plain one-line value"


class TestReflexionQuoting:
    """`reflexion: "text"` is a quoted plain scalar and the quotes are syntax. A value
    that merely opens with a quote is not quoted, and stripping it corrupts the lesson.

    Found by the round-trip gate in test_session_close.py, not by inspection: stripping
    each quote character independently ate the apostrophe from a value that opens with
    one and does not close with it.
    """

    def test_a_matching_quote_pair_is_syntax(self, tmp_path):
        f = tmp_path / "s.md"
        _write(f, """\
            ---
            reflexion: "always read the briefing first"
            ---
        """)
        assert session_init._extract_reflexion(f) == "always read the briefing first"

    def test_an_unmatched_leading_quote_is_content(self, tmp_path):
        f = tmp_path / "s.md"
        _write(f, """\
            ---
            reflexion: |-
              'quoted' and "double" both appear here
            ---
        """)
        got = session_init._extract_reflexion(f)
        assert got == ''''quoted' and "double" both appear here''', got


class TestCheckpointRecordExistsFromTheStart:
    """Spec 117 R1: the record exists from the moment the session starts.

    The requirement is not "a record gets written eventually". A record the agent creates
    on its first checkpoint is present exactly in the sessions that checkpointed, which
    makes the ledger unable to describe the session that shipped nothing — the case 117
    was written for. So the empty record is the default state, and these tests pin the
    three things that can quietly take it away.
    """

    def _root(self, tmp_path: Path) -> Path:
        root = _make_root(tmp_path)
        _write(root / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        return root

    def _run(self, root: Path, monkeypatch, token: str = "cccccccc-3333") -> int:
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root))
        monkeypatch.setenv("LOCK_DIR", str(root / "locks"))
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", token)
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        monkeypatch.setattr(session_init, "_step1b_resume_scan", lambda a, r: ([], []))
        monkeypatch.setattr(session_init, "_step1c_reflexion", lambda a, r: [])
        monkeypatch.setattr(session_init, "_scan_overlays", lambda a, r: [])
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                            lambda: session_init.CadenceGuard([]))
        return session_init.main(["--advisor", "privacy-trust"])

    def test_the_record_is_on_disk_before_any_work_is_done(self, tmp_path, monkeypatch):
        """Reddens when the `store.ensure` call is removed from main()."""
        from enginelib.checkpoint import store

        root = self._root(tmp_path)
        self._run(root, monkeypatch)

        path = store.record_path("privacy-trust", "cccccccc-3333")
        assert path.is_file(), (
            "session-init finished without a checkpoint record — "
            f"nothing at {path}"
        )
        header = path.read_text(encoding="utf-8")
        assert "type: checkpoint" in header
        assert "owner: privacy-trust" in header
        assert "session: cccccccc" in header

    def test_the_verb_appends_to_the_record_session_init_made(self, tmp_path, monkeypatch):
        """Reddens when the two writers stop agreeing on the filename.

        session-init creates the record and `engine session checkpoint` appends to it —
        two code paths, no shared call, and if they derive different names the verb
        silently starts a second file. The session then holds two records, each showing
        half the work, and the close folds whichever one it finds.

        **What this cannot catch, stated rather than implied.** The other half of the
        agreement is the DATA root: session_init._repo_root() omits the plugin-mode
        CLAUDE_PROJECT_DIR branch enginelib.paths carries, so the two CAN answer
        differently. Not here. Both read CONCLAVE_AI_ROOT first, and a hermetic fixture
        must set it — the only environment where they diverge is one where the walk runs
        against the operator's real tree. A test that set that up would be writing into
        the live instance, so this asserts the half it can execute and names the half it
        cannot.
        """
        from engine.__main__ import main as engine_main
        from enginelib.checkpoint import store

        root = self._root(tmp_path)
        self._run(root, monkeypatch)
        created = store.record_path("privacy-trust", "cccccccc-3333")

        assert engine_main(
            ["session", "checkpoint", "--intent", "T5 — the record at start",
             "--advisor", "privacy-trust"]
        ) == 0

        written = sorted(created.parent.glob("*.md"))
        assert written == [created], f"the verb started a second record: {written}"
        entries = store.read(created).entries
        assert [e.text for e in entries] == ["T5 — the record at start"]

    def test_a_second_init_under_one_token_keeps_what_was_appended(
        self, tmp_path, monkeypatch
    ):
        """Reddens when `ensure` stops being O_EXCL, or is replaced by a write-if-absent.

        session-init runs twice per Claude session — the SessionStart hook for every
        advisor, then the bound advisor's own skill — under one token, therefore against
        one filename. Any entry the first half of the session recorded sits in that file
        when the second init arrives.
        """
        from enginelib.checkpoint import record, store

        root = self._root(tmp_path)
        self._run(root, monkeypatch)

        path = store.record_path("privacy-trust", "cccccccc-3333")
        store.append(path, record.render(record.KIND_INTENT, "the unit taken on"))
        self._run(root, monkeypatch)

        entries = store.read(path).entries
        assert [e.text for e in entries] == ["the unit taken on"], (
            f"the second session-init did not leave the record alone: {path.read_text()!r}"
        )

    def test_the_resume_scan_reads_the_directory_the_writer_wrote_to(
        self, tmp_path, monkeypatch, capsys
    ):
        """The reader/writer agreement, asserted end to end because it cannot be asserted
        any other way.

        `store.ensure` resolves through `paths.checkpoints_dir()`; `_step1b_resume_scan`
        derives its directory from the `root` it is handed, as everything else in that
        function does. The two agreeing is a precondition, not an obvious fact — and no
        hermetic fixture can make them differ, because both read CONCLAVE_AI_ROOT first.
        So the agreement is pinned behaviourally: a record placed by the WRITER's resolver
        must show up in what the READER prints, through a real main().
        """
        from enginelib.checkpoint import record, store

        root = self._root(tmp_path)
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
        abandoned = store.record_path("privacy-trust", "earlier2-bbbb")
        abandoned.parent.mkdir(parents=True, exist_ok=True)
        abandoned.write_text(
            "---\ntype: checkpoint\nowner: privacy-trust\n"
            "created: 2026-09-14T10:00:00-03:00\nsession: earlier2\nschema_version: 1\n---\n\n"
            + record.render(record.KIND_INTENT, "the abandoned unit") + "\n",
            encoding="utf-8",
        )

        # NOT self._run: that helper stubs out `_step1b_resume_scan`, which is the very
        # thing under test here. The first version of this test used it and asserted an
        # absence-shaped claim against a stubbed scan — it would have passed whatever the
        # reader read.
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root))
        monkeypatch.setenv("LOCK_DIR", str(root / "locks"))
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "cccccccc-3333")
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        monkeypatch.setattr(session_init, "_step1c_reflexion", lambda a, r: [])
        monkeypatch.setattr(session_init, "_scan_overlays", lambda a, r: [])
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                            lambda: session_init.CadenceGuard([]))
        session_init.main(["--advisor", "privacy-trust"])

        out = capsys.readouterr().out
        assert "checkpoint:" in out and "requested 1 · shipped 0 · lost 1" in out, (
            "the scan did not see the record the writer's own resolver placed:\n" + out
        )

    @pytest.mark.skipif(
        os.geteuid() == 0, reason="root ignores the mode bits this test relies on"
    )
    def test_an_unwritable_directory_does_not_block_the_session(
        self, tmp_path, monkeypatch, capsys
    ):
        """Reddens when the try/except around `store.ensure` is removed.

        This is the requirement that outranks the record itself. Everything else 117 asks
        for is worth having only while the ledger cannot stop a session from starting.
        """
        root = self._root(tmp_path)
        advisors_dir = root / "agent-memory" / "advisors"
        advisors_dir.chmod(0o500)
        try:
            rc = self._run(root, monkeypatch)
        finally:
            advisors_dir.chmod(0o755)

        assert rc == 0, f"an unwritable checkpoints dir failed the session start (rc={rc})"
        assert "degraded: checkpoint-record-not-created" in capsys.readouterr().err
        assert not (advisors_dir / "checkpoints").exists()


class TestMemorySize:
    """GH#191: an auto-loaded file past its declared ceiling is reported at session start."""

    def _project(self, tmp_path, monkeypatch, ceilings: str, progress_bytes: int):
        data = tmp_path / ".conclave"
        data.mkdir()
        (data / "roster.yaml").write_text(
            f"knowledge:\n  autoload_ceilings:\n{ceilings}", encoding="utf-8")
        claude = tmp_path / ".claude"
        claude.mkdir()
        (claude / "CLAUDE.md").write_text("@progress.md\n", encoding="utf-8")
        (claude / "progress.md").write_bytes(b"x" * progress_bytes)
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(data))
        monkeypatch.delenv("ROSTER_FILE", raising=False)
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))

    def test_over_ceiling_prints_one_memory_line(self, tmp_path, monkeypatch):
        self._project(tmp_path, monkeypatch, "    .claude/progress.md: 40000\n", 43238)
        lines = session_init._step_memory_size()
        assert lines == [
            "  memory: .claude/progress.md is 43 238 B, 8% over its 40 000 B ceiling — rotate it "
            "(worklist: engine knowledge rotation-worklist .claude/progress.md)"]

    def test_under_ceiling_is_silent(self, tmp_path, monkeypatch):
        self._project(tmp_path, monkeypatch, "    .claude/progress.md: 40000\n", 100)
        assert session_init._step_memory_size() == []

    def test_no_ceilings_declared_is_silent(self, tmp_path, monkeypatch):
        self._project(tmp_path, monkeypatch, "", 99999)
        assert session_init._step_memory_size() == []

    def test_bad_value_and_unloaded_file_both_warn(self, tmp_path, monkeypatch):
        self._project(tmp_path, monkeypatch,
                      "    .claude/progress.md: 40k\n    .claude/gone.md: 10\n", 100)
        lines = session_init._step_memory_size()
        assert any("'40k'" in ln for ln in lines)
        assert any(".claude/gone.md" in ln and "no session loads it" in ln for ln in lines)
        assert all(ln.startswith("  memory: warning — ") for ln in lines)

    def test_a_crash_is_a_warning_not_an_exception(self, tmp_path, monkeypatch):
        self._project(tmp_path, monkeypatch, "    .claude/progress.md: 1\n", 5)
        from enginelib.knowledge import autoload
        monkeypatch.setattr(autoload, "autoload_set",
                            lambda root: (_ for _ in ()).throw(OSError("boom")))
        assert session_init._step_memory_size() == [
            "  memory: warning — size check could not run (boom)"]

    def test_a_non_mapping_ceiling_block_warns(self, tmp_path, monkeypatch):
        # Review finding I2: a scalar where a mapping belongs must not read as "no ceilings".
        self._project(tmp_path, monkeypatch, "", 50000)
        (tmp_path / ".conclave" / "roster.yaml").write_text(
            "knowledge:\n  autoload_ceilings: 40000\n", encoding="utf-8")
        lines = session_init._step_memory_size()
        assert len(lines) == 1 and lines[0].startswith("  memory: warning — ")
        assert "knowledge.autoload_ceilings" in lines[0]

    def test_advisor_summary_carries_the_line(self, tmp_path, monkeypatch):
        # Same arrangement as TestMainArgValidation.test_registry_advisor_not_rejected.
        root = _make_root(tmp_path)
        _write(root / ".claude" / "agents" / "privacy-trust.md", "# advisor\n")
        monkeypatch.setenv("CONCLAVE_AI_ROOT", str(root))
        monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(root))
        monkeypatch.setattr(session_init, "_step1_load_briefing", lambda a, r: (0, []))
        monkeypatch.setattr(session_init, "_step1b_resume_scan", lambda a, r: ([], []))
        monkeypatch.setattr(session_init, "_step1c_reflexion", lambda a, r: [])
        monkeypatch.setattr(session_init, "_scan_overlays", lambda a, r: [])
        monkeypatch.setattr(session_init, "_step_cadence_guard",
                            lambda: session_init.CadenceGuard([]))
        monkeypatch.setattr(session_init, "_step_memory_size", lambda: ["  memory: SENTINEL"])
        _, lines = session_init._advisor_summary("privacy-trust", root)
        assert "  memory: SENTINEL" in lines

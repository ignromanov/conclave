"""The nine built-in stickers, each over a small invented tree."""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from engine.live import builtins
from engine.live.builtins import BUILTINS, Subject
from enginelib.board.duration import parse_iso
from enginelib.board.registry import RoomRegistry, ensure_project_meta

ADVISOR = "sage-cto"


@dataclass
class Tree:
    root: Path
    data: Path
    subject: Subject

    def write(self, rel: str, text: str) -> Path:
        path = self.data / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


def _tree(root: Path, advisor: str = ADVISOR) -> Tree:
    code = root / "code"
    data = code / ".conclave"
    data.mkdir(parents=True)
    (data / "roster.yaml").write_text(
        "github:\n  owner: acme\n  main_repo: widgets\n", encoding="utf-8"
    )
    project_id = ensure_project_meta(data).project_id
    return Tree(root, data, Subject(project_id, data, code, advisor))


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    return _tree(tmp_path / "one")


def run(name: str, tree: Tree):
    return BUILTINS[name].run(tree.subject, {})


def test_the_nine_are_registered():
    assert list(BUILTINS) == [
        "hot", "queue", "context", "rhythm", "unfinished", "feedback", "specs", "audits", "ci",
    ]
    assert {n: b.every for n, b in BUILTINS.items()} == {
        "hot": "5m", "queue": "15m", "context": "5m", "rhythm": "6h", "unfinished": "1h",
        "feedback": "1h", "specs": "6h", "audits": "6h", "ci": "15m",
    }
    assert all(b.name == n and b.title and b.about for n, b in BUILTINS.items())


@pytest.mark.parametrize("name", ["hot", "queue", "context", "rhythm", "unfinished", "feedback", "specs"])
def test_an_empty_project_is_absent(tree, name):
    assert run(name, tree).show == "absent"


# ── hot ───────────────────────────────────────────────────────────────────


def test_hot_skips_empty_lines(tree):
    tree.write(
        "agent-memory/hot.md",
        "# Hot\n\n## Now\n\n\n- [2026-12-23T09:00-0300] helm-ceo: order #355 first\n\n"
        "## Open threads\n- [2026-12-23T13:00+0000] sage-cto: session open\n\n"
        "## Watch\n- [2026-12-25T13:00+0000] not: listed\n",
    )
    r = run("hot", tree)
    assert [i.text for i in r.items] == ["sage-cto: session open", "helm-ceo: order #355 first"]
    # The stamp of an entry is no measure of staleness: the file was read just now.
    assert (r.as_of, r.note) == (None, "newest 2026-12-23T13:00:00Z")


def test_hot_keeps_the_newest_ten_and_cuts_long_lines(tree):
    lines = [f"- [2026-12-01T10:{m:02d}+0000] entry {m} " + "x" * 300 for m in range(12)]
    tree.write("agent-memory/hot.md", "## Now\n- [not a time] skipped\n" + "\n".join(lines))
    r = run("hot", tree)
    assert len(r.items) == 10
    assert r.items[0].text.startswith("entry 11 ")
    assert len(r.items[0].text) == 200


def test_hot_with_no_entries_names_no_newest(tree):
    tree.write("agent-memory/hot.md", "## Now\n\n")
    r = run("hot", tree)
    assert (r.items, r.note, r.as_of) == ([], "", None)


# ── queue ─────────────────────────────────────────────────────────────────


def _snapshot(tree: Tree, items: list, captured: str = "2026-12-26T04:00:00Z") -> None:
    tree.write(
        f"agent-memory/gh-cache/{ADVISOR}.md",
        f'---\ncaptured_at: "{captured}"\n---\n\n```json\n{json.dumps(items)}\n```\n',
    )


def _issue(number: int, *labels: str) -> dict:
    return {"number": number, "title": f"t{number}", "labels": [{"name": n} for n in labels]}


def test_queue_counts_by_priority(tree):
    _snapshot(tree, [_issue(1, "p1"), _issue(2, "p2"), _issue(3, "p2"), _issue(4)])
    r = run("queue", tree)
    assert (r.value, r.note, r.level) == (4, "1 p1, 2 p2, 1 without a priority", "ok")
    assert r.as_of == "2026-12-26T04:00:00Z"


def test_queue_with_a_p0_is_bad(tree):
    _snapshot(tree, [_issue(1, "p0")])
    assert run("queue", tree).level == "bad"


def test_queue_without_a_snapshot_is_absent_not_zero(tree):
    assert run("queue", tree).show == "absent"


def test_queue_with_a_damaged_snapshot_fails(tree):
    tree.write(f"agent-memory/gh-cache/{ADVISOR}.md", '---\ncaptured_at: "2026-12-26T04:00:00Z"\n---\n')
    with pytest.raises(ValueError, match="snapshot"):
        run("queue", tree)


def test_queue_with_torn_json_fails_readably(tree):
    tree.write(
        f"agent-memory/gh-cache/{ADVISOR}.md",
        '---\ncaptured_at: "2026-12-26T04:00:00Z"\n---\n\n```json\n[{\n```\n',
    )
    with pytest.raises(ValueError, match="damaged GitHub snapshot"):
        run("queue", tree)


# ── context ───────────────────────────────────────────────────────────────


def _assistant(inp: int, created: int, read: int, **extra) -> str:
    usage = {
        "input_tokens": inp,
        "cache_creation_input_tokens": created,
        "cache_read_input_tokens": read,
        "output_tokens": 999,
    }
    return json.dumps({"type": "assistant", "message": {"usage": usage}, **extra})


def _transcript(tree: Tree, session: str, lines: list[str]) -> None:
    path = tree.root.parent / "claude" / "projects" / "-x" / f"{session}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_context_reads_the_last_usage(tree):
    registry = RoomRegistry()
    then = datetime(2026, 12, 1, tzinfo=UTC)
    registry.record_session(tree.subject.project_id, ADVISOR, "old", now=then)
    registry.record_session(tree.subject.project_id, ADVISOR, "new", now=then + timedelta(days=1))
    _transcript(tree, "old", [_assistant(1, 1, 1)])
    _transcript(
        tree,
        "new",
        [
            _assistant(5, 5, 5),
            _assistant(1000, 200000, 96000),
            _assistant(7, 7, 7, isSidechain=True),
            _assistant(0, 0, 0),
            '{"usage": torn',
        ],
    )
    tree.write(f"agent-memory/advisors/briefings/{ADVISOR}.md", "x" * 3072)
    r = run("context", tree)
    assert (r.value, r.unit, r.note) == (297000, "tokens", "briefing 3 KB")
    # A transcript without times: the file says when it was last written.
    written = tree.root.parent / "claude" / "projects" / "-x" / "new.jsonl"
    stamp = datetime.fromtimestamp(written.stat().st_mtime, UTC)
    assert parse_iso(r.as_of) == stamp.replace(microsecond=0)


def test_context_ignores_other_advisors_and_projects(tree):
    registry = RoomRegistry()
    then = datetime(2026, 12, 1, tzinfo=UTC)
    mine = tree.subject.project_id
    registry.record_session(mine, ADVISOR, "mine", now=then)
    registry.record_session(mine, "helm-ceo", "colleague", now=then + timedelta(days=1))
    registry.record_session("prj_other", ADVISOR, "elsewhere", now=then + timedelta(days=2))
    _transcript(tree, "mine", [_assistant(1, 1, 1)])
    _transcript(tree, "colleague", [_assistant(2, 2, 2)])
    _transcript(tree, "elsewhere", [_assistant(3, 3, 3)])
    assert run("context", tree).value == 3


def test_context_skips_a_line_with_an_infinite_count(tree):
    RoomRegistry().record_session(tree.subject.project_id, ADVISOR, "s")
    bad = '{"type": "assistant", "message": {"usage": {"input_tokens": Infinity}}}'
    _transcript(tree, "s", [_assistant(1, 1, 1), bad])
    assert run("context", tree).value == 3


def test_context_without_a_transcript_is_absent(tree):
    RoomRegistry().record_session(tree.subject.project_id, ADVISOR, "gone")
    r = run("context", tree)
    assert (r.show, r.reason) == ("absent", "no transcript on this machine")


def test_context_is_as_old_as_the_entry_that_gave_the_number(tree):
    RoomRegistry().record_session(tree.subject.project_id, ADVISOR, "s")
    _transcript(
        tree,
        "s",
        [
            _assistant(1, 1, 1, timestamp="2026-12-05T10:00:00.123Z"),
            _assistant(0, 0, 0, timestamp="2026-12-26T10:00:00Z"),
        ],
    )
    assert run("context", tree).as_of == "2026-12-05T10:00:00Z"


def test_context_falls_back_to_the_newest_session_that_has_a_transcript(tree):
    registry = RoomRegistry()
    then = datetime(2026, 12, 1, tzinfo=UTC)
    mine = tree.subject.project_id
    for days, session in enumerate(("older", "old", "empty", "here-not-yet")):
        registry.record_session(mine, ADVISOR, session, now=then + timedelta(days=days))
    _transcript(tree, "older", [_assistant(1, 1, 1)])
    _transcript(tree, "old", [_assistant(2, 2, 2)])
    _transcript(tree, "empty", ['{"type": "user"}'])
    assert run("context", tree).value == 6


# ── rhythm ────────────────────────────────────────────────────────────────


def _record(tree: Tree, days_ago: int, advisor: str, slug: str) -> None:
    day = date.today() - timedelta(days=days_ago)
    tree.write(
        f"agent-memory/advisors/sessions/{day}-{advisor}-{slug}.md",
        f"---\nadvisor: {advisor}\n---\n",
    )


def test_rhythm_counts_sessions_per_week_oldest_first(tree):
    for days, slug in ((0, "a"), (6, "b"), (7, "c"), (55, "d"), (56, "too-old")):
        _record(tree, days, ADVISOR, slug)
    _record(tree, 0, "helm-ceo", "other")
    r = run("rhythm", tree)
    assert [p.value for p in r.points] == [1, 0, 0, 0, 0, 0, 1, 2]
    assert r.points[-1].at == str(date.today() - timedelta(days=6))


# ── unfinished ────────────────────────────────────────────────────────────


def test_unfinished_lists_my_handoffs_and_checkpoints(tree, monkeypatch, tmp_path):
    # The process's own project hires nobody the subject knows.
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path / "elsewhere"))
    (tree.data / ".claude" / "agents").mkdir(parents=True)
    for who in (ADVISOR, "helm-ceo"):
        (tree.data / ".claude" / "agents" / f"{who}.md").write_text("", encoding="utf-8")
    old = date.today() - timedelta(days=40)
    new = date.today() - timedelta(days=2)
    tree.write(f"ops/handoffs/{old}-helm-ceo-ask.md", f"# Old ask\n\n**To**: {ADVISOR}\n")
    # Written by me, addressed to another: not mine.
    tree.write(f"ops/handoffs/{new}-{ADVISOR}-note.md", "# For Helm\n\n**To**: helm-ceo\n")
    tree.write(
        f"agent-memory/advisors/checkpoints/{new}-{ADVISOR}-abc.md",
        f"---\nowner: {ADVISOR}\n---\n\n- [2026-12-23T09:37-0300] intent: draw the chart ¶\n",
    )
    tree.write(
        f"agent-memory/advisors/checkpoints/{new}-{ADVISOR}-empty.md",
        f"---\nowner: {ADVISOR}\n---\n",
    )
    r = run("unfinished", tree)
    assert [(i.text, i.note, i.level) for i in r.items] == [
        ("draw the chart", "2d", "ok"),
        ("Old ask", "40d", "warn"),
    ]


def test_unfinished_leaves_out_the_sessions_that_are_running(tree):
    registry = RoomRegistry()
    registry.record_session(tree.subject.project_id, ADVISOR, "running1-abcdef")
    registry.record_session(tree.subject.project_id, ADVISOR, "")
    registry.record_session(tree.subject.project_id, ADVISOR, "closed11-abcdef", status="closed")
    for token in ("running1", "closed11"):
        tree.write(
            f"agent-memory/advisors/checkpoints/2026-12-20-{ADVISOR}-{token}.md",
            f"---\nowner: {ADVISOR}\n---\n\n- [2026-12-20T09:37-0300] intent: {token} ¶\n",
        )
    assert [i.text for i in run("unfinished", tree).items] == ["closed11"]


def test_unfinished_hides_nothing_for_an_active_session_without_an_id(tree):
    # Every session without an id writes under one token, the never-closed ones included.
    RoomRegistry().record_session(tree.subject.project_id, ADVISOR, "")
    tree.write(
        f"agent-memory/advisors/checkpoints/2026-12-20-{ADVISOR}-unfenced.md",
        f"---\nowner: {ADVISOR}\n---\n\n- [2026-12-20T09:37-0300] intent: old one ¶\n",
    )
    assert [i.text for i in run("unfinished", tree).items] == ["old one"]


def test_unknown_code_root_is_absent_for_audits_and_partial_elsewhere(tree, monkeypatch):
    alone = replace(tree.subject, code_root=None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("nothing to run"))
    r = BUILTINS["audits"].run(alone, {})
    assert (r.show, r.reason) == ("absent", "the code folder of this project is not known")
    tree.write("ops/handoffs/2026-12-20-x.md", f"# Ask\n\n**To**: {ADVISOR}\n")
    (tree.data / ".claude" / "agents").mkdir(parents=True)
    (tree.data / ".claude" / "agents" / f"{ADVISOR}.md").write_text("", encoding="utf-8")
    assert [i.text for i in BUILTINS["unfinished"].run(alone, {}).items] == ["Ask"]
    _snapshot(tree, [_issue(1, "p1")])
    assert BUILTINS["queue"].run(alone, {}).value == 1


def test_unfinished_with_nothing_open_is_an_empty_list(tree):
    (tree.data / "ops" / "handoffs").mkdir(parents=True)
    r = run("unfinished", tree)
    assert (r.show, r.items) == ("list", [])


# ── feedback ──────────────────────────────────────────────────────────────


def test_feedback_is_resolved_of_total(tree):
    rows = [
        {"feedback_id": "f1", "item_id": "1", "status": "resolved"},
        {"feedback_id": "f1", "item_id": "2", "status": "open"},
    ]
    tree.write("ops/feedback/_index/index.jsonl", "\n".join(map(json.dumps, rows)))
    r = run("feedback", tree)
    assert (r.done, r.total) == (1, 2)


def test_feedback_with_a_wrong_row_shape_fails(tree):
    tree.write("ops/feedback/_index/index.jsonl", "[1]\n")
    with pytest.raises(ValueError, match="feedback"):
        run("feedback", tree)


@pytest.mark.parametrize(
    "row",
    ['{"item_count": Infinity}', '{"a": ' + "[" * 100_000 + "]" * 100_000 + "}"],
    ids=["infinite-count", "nested-too-deep"],
)
def test_feedback_with_a_hostile_archive_row_fails(tree, row):
    tree.write("ops/feedback/_index/index.jsonl", "")
    tree.write("ops/feedback/_archive/2026.jsonl", row + "\n")
    with pytest.raises(ValueError, match="damaged feedback records"):
        run("feedback", tree)


# ── specs ─────────────────────────────────────────────────────────────────


def _spec(tree: Tree, slug: str, status: str) -> None:
    tree.write(f"ops/specs/{slug}/spec.md", f"---\nstatus: {status}\n---\n# x\n")


def test_specs_counts_the_first_word_of_the_status(tree):
    _spec(tree, "1", "done (built and merged)")
    _spec(tree, "2", '"Done, later"')
    _spec(tree, "3", "in_progress")
    tree.write("ops/specs/4/spec.md", "# no frontmatter\n")
    r = run("specs", tree)
    assert r.columns == ["status", "count"]
    assert r.rows == [["done", "2"], ["in-progress", "1"], ["no status", "1"]]


def test_specs_keeps_twenty_rows(tree):
    for n in range(25):
        _spec(tree, str(n), f"s{chr(97 + n)}")
    r = run("specs", tree)
    assert len(r.rows) == 20
    assert r.rows[-1] == ["other", "6"]


def test_two_projects_do_not_mix(tree, monkeypatch, tmp_path):
    other = _tree(tmp_path / "two")
    _spec(tree, "1", "done")
    _spec(other, "1", "proposed")
    _spec(other, "2", "proposed")
    monkeypatch.setenv("CONCLAVE_AI_ROOT", str(tree.data))
    assert run("specs", other).rows == [["proposed", "2"]]


# ── audits ────────────────────────────────────────────────────────────────


def _done(args, code: int, out: str = "", err: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args, code, out, err)


def test_audits_lists_the_failing_checks_of_the_subject(tree, monkeypatch, tmp_path):
    monkeypatch.setenv("CONCLAVE_AI_ROOT", str(tmp_path / "mine"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path / "mine"))
    monkeypatch.setenv("ROSTER_FILE", str(tmp_path / "mine.yaml"))
    seen = []

    def fake(args, **kw):
        seen.append(kw)
        assert args[-2] == "audit" and "-P" in args and kw["timeout"] == 10
        if args[-1] == "bloat":
            return _done(args, 1, "CRIT: big\n=== Summary: 1 CRIT, 0 WARN ===\n")
        if args[-1] == "records":
            return _done(args, 2, "=== Summary: 0 CRIT, 3 WARN ===\n")
        if args[-1] == "versions":
            return _done(args, 1, "", "Traceback\nKeyError: 'x'\n")
        return _done(args, 0)

    monkeypatch.setattr(subprocess, "run", fake)
    r = run("audits", tree)
    assert {i.text: (i.note, i.level) for i in r.items} == {
        "bloat": ("1 CRIT", "bad"),
        "records": ("3 WARN", "warn"),
        "versions": ("not measured", "warn"),  # it crashed, so it found nothing
    }
    env = seen[0]["env"]
    assert env["CONCLAVE_AI_ROOT"] == str(tree.data)
    assert env["CLAUDE_PROJECT_DIR"] == str(tree.subject.code_root)
    assert "ROSTER_FILE" not in env
    assert seen[0]["cwd"] == str(tree.subject.code_root)


@pytest.mark.parametrize(
    ("name", "code", "level"),
    [
        ("versions", 2, "warn"),
        ("versions", 1, "bad"),
        ("advisor-labels", 2, "bad"),
        ("scope-collision", 3, "bad"),
    ],
)
def test_audits_without_a_summary_are_warn_only_where_exit_2_means_warnings(
    tree, monkeypatch, name, code, level
):
    monkeypatch.setattr(builtins, "_audit_names", lambda: [name])
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: _done(args, code, "a line\n"))
    assert [i.level for i in run("audits", tree).items] == [level]


@pytest.mark.parametrize("roster", ["project:\n  name: Plum\n", "advisors: []\n"])
def test_real_audits_with_nothing_to_look_at_are_not_measured(tree, monkeypatch, roster):
    names = ["specs-registry", "identity-parity", "advisor-labels"]
    monkeypatch.setattr(builtins, "_audit_names", lambda: names)
    (tree.data / "roster.yaml").write_text(roster, encoding="utf-8")
    assert {i.text: (i.note, i.level) for i in run("audits", tree).items} == dict.fromkeys(
        names, ("not measured", "warn")
    )


def test_the_architecture_document_is_judged_only_in_the_engines_own_checkout(tree, monkeypatch):
    seen: list[str] = []

    def fake(args, **kw):
        seen.append(args[-1])
        return _done(args, 0)

    monkeypatch.setattr(subprocess, "run", fake)
    [row] = run("audits", tree).items
    assert "architecture-doc" not in seen
    assert row.text == f"all {len(seen)} checks pass"
    seen.clear()
    checkout = Path(builtins.__file__).resolve().parents[4]
    BUILTINS["audits"].run(replace(tree.subject, code_root=checkout), {})
    assert "architecture-doc" in seen


def test_audits_all_passing_is_one_ok_line(tree, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: _done(args, 0))
    r = run("audits", tree)
    assert [(i.text.startswith("all "), i.level) for i in r.items] == [(True, "ok")]


def test_audits_run_the_real_engine_over_the_subject(tree, monkeypatch):
    monkeypatch.setattr(builtins, "_audit_names", lambda: ["specs-registry"])
    tree.write("ops/specs/900-untraced/spec.md", "---\nstatus: done\n---\n")
    tree.write("ops/specs/REGISTRY.md", "# Registry\n")
    r = run("audits", tree)
    assert [i.text for i in r.items] == ["specs-registry"]
    assert r.items[0].note.endswith(("CRIT", "WARN"))


_SKIP = (
    "SKIP: no repo scope — declare github.ai_repo/github.main_repo in roster.yaml "
    "or pass --repo. This audit measured nothing.\n"
)


@pytest.mark.parametrize(
    ("name", "code", "out", "err"),
    [
        ("advisor-labels", 2, "", _SKIP),
        ("scope-collision", 1, "", "ERROR: no agents dirs found\n"),
        (
            "output-discipline",
            1,
            "CRIT: unrunnable: no transcripts found to measure\n=== Summary: 1 CRIT, 0 WARN ===\n",
            "",
        ),
        (
            "stale-refs",
            2,
            "WARN: a/b: gh unavailable, stale refs NOT measured — x\n=== Summary: 0 CRIT, 1 WARN ===\n",
            "",
        ),
        ("records", 1, "", "engine audit: roster is missing\n"),
    ],
)
def test_audits_that_could_not_run_are_not_measured(tree, monkeypatch, name, code, out, err):
    monkeypatch.setattr(builtins, "_audit_names", lambda: [name])
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: _done(args, code, out, err))
    [row] = run("audits", tree).items
    assert (row.text, row.note, row.level) == (name, "not measured", "warn")


def test_an_audit_over_its_time_keeps_the_other_results(tree, monkeypatch):
    def fake(args, **kw):
        if args[-1] == "slow":
            raise subprocess.TimeoutExpired(args, kw["timeout"])
        if args[-1] == "big":
            return _done(args, 1, "=== Summary: 1 CRIT, 0 WARN ===\n")
        return _done(args, 0)

    monkeypatch.setattr(builtins, "_audit_names", lambda: ["slow", "fine", "big"])
    monkeypatch.setattr(subprocess, "run", fake)
    assert [(i.text, i.note, i.level) for i in run("audits", tree).items] == [
        ("big", "1 CRIT", "bad"),
        ("slow", "not measured: timed out after 10 s", "warn"),
    ]


@pytest.mark.parametrize(
    ("out", "note"),
    [
        ("WARN: a: references phantom skill: x\nWARN: b: references phantom skill: y\n", "2 warnings"),
        ("WARN: one\n", "1 warning"),
        ("=== Summary: 0 CRIT, 2 WARN ===\n", "2 WARN"),
    ],
)
def test_warnings_of_an_audit_that_exits_0_are_counted(tree, monkeypatch, out, note):
    monkeypatch.setattr(builtins, "_audit_names", lambda: ["phantom-skills"])
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: _done(args, 0, out))
    assert [(i.note, i.level) for i in run("audits", tree).items] == [(note, "warn")]


def test_audit_children_write_no_run_log(tree, monkeypatch):
    monkeypatch.setattr(builtins, "_audit_names", lambda: ["specs-registry"])
    monkeypatch.delenv("CONCLAVE_RUN_LOG_DIR", raising=False)
    tree.write("ops/specs/REGISTRY.md", "# Registry\n")
    run("audits", tree)
    assert not (tree.data / "agent-memory" / "run-log").exists()


# ── ci ────────────────────────────────────────────────────────────────────


def _gh(tmp_path: Path, monkeypatch, script: str) -> None:
    stub = tmp_path / "bin" / "gh"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\n" + script, encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")


def _run(number: int, status: str, conclusion: str | None) -> dict:
    return {
        "name": "tests", "run_number": number, "status": status,
        "conclusion": conclusion, "created_at": "2026-12-25T10:00:00Z",
    }


def test_ci_is_bad_when_the_newest_finished_run_failed(tree, monkeypatch, tmp_path):
    runs = json.dumps({"workflow_runs": [
        _run(3, "in_progress", None), _run(2, "completed", "failure"), _run(1, "completed", "success"),
    ]})
    _gh(tmp_path, monkeypatch, f"""case "$2" in
  repos/acme/widgets) echo '{{"default_branch": "trunk"}}';;
  'repos/acme/widgets/actions/runs?branch=trunk&per_page=20') echo '{runs}';;
  *) echo "unexpected $2" >&2; exit 1;;
esac
""")
    r = run("ci", tree)
    assert r.level == "bad"
    assert [(i.text, i.note, i.level) for i in r.items] == [
        ("tests #3: in_progress", "2026-12-25", "ok"),
        ("tests #2: failure", "2026-12-25", "bad"),
        ("tests #1: success", "2026-12-25", "ok"),
    ]


def test_ci_a_red_workflow_does_not_hide_behind_newer_green_ones(tree, monkeypatch, tmp_path):
    lint = [{**_run(n, "completed", "success"), "name": "lint", "workflow_id": 1} for n in range(9, 2, -1)]
    deploy = [
        {**_run(2, "completed", "failure"), "name": "deploy", "workflow_id": 2},
        {**_run(1, "completed", "success"), "name": "deploy", "workflow_id": 2},
    ]
    runs = json.dumps({"workflow_runs": lint + deploy})
    _gh(tmp_path, monkeypatch, f"""case "$2" in
  repos/acme/widgets) echo '{{"default_branch": "trunk"}}';;
  *) echo '{runs}';;
esac
""")
    r = run("ci", tree)
    assert r.level == "bad"
    assert [i.text for i in r.items] == [
        "lint #9: success", "lint #8: success", "lint #7: success", "lint #6: success",
        "deploy #2: failure",
    ]


def test_ci_an_old_failure_of_a_workflow_that_passed_since_is_not_red(tree, monkeypatch, tmp_path):
    runs = json.dumps({"workflow_runs": [_run(2, "completed", "success"), _run(1, "completed", "failure")]})
    _gh(tmp_path, monkeypatch, f"""case "$2" in
  repos/acme/widgets) echo '{{"default_branch": "trunk"}}';;
  *) echo '{runs}';;
esac
""")
    assert run("ci", tree).level == "ok"


def test_ci_failure_names_the_command_and_hides_tokens(tree, monkeypatch, tmp_path):
    monkeypatch.setenv("GH_TOKEN", "sekret-value-123")
    _gh(tmp_path, monkeypatch, 'echo "bad credentials $GH_TOKEN ghp_abcdefgh12345678" >&2; exit 4\n')
    with pytest.raises(ValueError) as caught:
        run("ci", tree)
    reason = str(caught.value)
    assert reason.startswith("gh api repos/acme/widgets: exit 4: bad credentials")
    assert "sekret" not in reason and "ghp_" not in reason


@pytest.mark.parametrize("name", ["DB_PASSWORD", "GITHUB_PAT", "SMTP_PASSWD", "ssh_passphrase"])
def test_ci_failure_hides_passwords(tree, monkeypatch, tmp_path, name):
    monkeypatch.setenv(name, "hunter2-hunter2")
    _gh(tmp_path, monkeypatch, f'echo "refused ${name}" >&2; exit 1\n')
    with pytest.raises(ValueError) as caught:
        run("ci", tree)
    assert str(caught.value).endswith("refused ***")


def test_ci_failure_strips_credentials_from_urls(tree, monkeypatch, tmp_path):
    said = "proxy http://bob:p@ss@proxy.local:3128/x and https://tok3n@host.invalid refused"
    _gh(tmp_path, monkeypatch, f'echo "{said}" >&2; exit 1\n')
    with pytest.raises(ValueError) as caught:
        run("ci", tree)
    assert str(caught.value).endswith(
        "proxy http://proxy.local:3128/x and https://host.invalid refused"
    )


def test_ci_timeout_is_a_readable_failure(tree, monkeypatch):
    def slow(args, **kw):
        raise subprocess.TimeoutExpired(args, kw["timeout"])

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(ValueError, match="gh api repos/acme/widgets: timed out after 10 s"):
        run("ci", tree)


def test_ci_without_a_repository_is_absent(tree):
    tree.write("roster.yaml", "github:\n  owner:\n")
    assert run("ci", tree).show == "absent"


def test_ci_with_a_malformed_roster_fails(tree):
    tree.write("roster.yaml", "github: [\n")
    with pytest.raises(ValueError, match="roster.yaml"):
        run("ci", tree)

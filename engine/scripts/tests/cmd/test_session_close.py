"""tests/cmd/test_session_close.py — integration tests for `engine session close`
and `engine session emission-gate`.

Ports:
  - 10 cases from engine/scripts/tests/close-session.bats
  - 2 cases from engine/scripts/tests/team-done-emission-gate.bats

STALE-BATS TRAP #1: bats seeds decisions as {date}-{slug}.md (no advisor token).
  close-session.sh (and close_session()) checks {date}-{advisor}-{slug}.md.
  Tests here seed the CORRECT advisor-tokened name.

STALE-BATS TRAP #2: bats asserts handoff at {date}-{slug}.md (no from-token).
  file_handoff() writes {date}-{from}-{slug}.md. Tests assert the correct name.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from enginelib.frontmatter import fm_get
from enginelib.paths import decisions_dir, handoffs_dir, mentions_dir, sessions_dir
from tests.cmd.helpers import run_engine

_DATE = "2026-04-22"
_ADVISOR = "nexus-ceo"


def _write_body(tmp_path: Path, text: str = "Outcome body.\n") -> Path:
    body = tmp_path / "session-body.md"
    body.write_text(text)
    return body


def _run_close(body: Path, **kwargs) -> subprocess.CompletedProcess:
    """Call `engine session close` with default advisor/slug/date plus any extra kwargs."""
    args = [
        "session", "close",
        "--advisor", _ADVISOR,
        "--slug", "vid-review",
        "--date", _DATE,
        "--body-file", str(body),
    ]
    for k, v in kwargs.items():
        args += [f"--{k.replace('_', '-')}", str(v)]
    return run_engine(*args)


# 1. Creates sessions/{date}-{advisor}-{slug}.md, exit 0
def test_creates_session_file(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    body = _write_body(tmp_path)
    r = _run_close(body)
    assert r.returncode == 0, r.stderr
    assert (sessions_dir() / f"{_DATE}-{_ADVISOR}-vid-review.md").is_file()


# 2. Frontmatter captures advisor/date/slug
def test_frontmatter_advisor_date_slug(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    body = _write_body(tmp_path)
    r = _run_close(body)
    assert r.returncode == 0, r.stderr
    f = sessions_dir() / f"{_DATE}-{_ADVISOR}-vid-review.md"
    assert fm_get(f, "advisor") == _ADVISOR
    assert fm_get(f, "date") == _DATE
    assert fm_get(f, "slug") == "vid-review"


# 3. --decisions populates frontmatter
# STALE-BATS TRAP #1: seed at {date}-{advisor}-{slug}.md (NOT {date}-{slug}.md)
def test_decisions_populate_frontmatter(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    body = _write_body(tmp_path)
    # Seed with advisor token (correct — STALE-BATS TRAP #1)
    for slug in ("move-to-base", "pause-ads"):
        df = decisions_dir() / f"{_DATE}-{_ADVISOR}-{slug}.md"
        df.parent.mkdir(parents=True, exist_ok=True)
        df.write_text(f"---\nslug: {slug}\ndate: {_DATE}\nstatus: active\n---\n\nBody.\n")
    r = _run_close(body, decisions="move-to-base,pause-ads")
    assert r.returncode == 0, r.stderr
    f = sessions_dir() / f"{_DATE}-{_ADVISOR}-vid-review.md"
    val = fm_get(f, "decisions") or ""
    assert "move-to-base" in val
    assert "pause-ads" in val


# 4. --issues-touched populates frontmatter
def test_issues_touched_populate_frontmatter(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    body = _write_body(tmp_path)
    r = _run_close(body, issues_touched="AI#58,AI#61")
    assert r.returncode == 0, r.stderr
    f = sessions_dir() / f"{_DATE}-{_ADVISOR}-vid-review.md"
    val = fm_get(f, "issues") or ""
    assert "AI#58" in val
    assert "AI#61" in val


# 5. --resolves-mentions moves mention open→archive; captured in session frontmatter
def test_resolves_mentions(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    # Create an open mention via the engine CLI
    mb = tmp_path / "mention-body.md"
    mb.write_text("deck review\n")
    r_create = run_engine(
        "mention", "create",
        "--from", "spark-cmo",
        "--to", _ADVISOR,
        "--body-file", str(mb),
        "--now", "2026-04-22T16:30:00-03:00",
    )
    assert r_create.returncode == 0, r_create.stderr
    mid = r_create.stdout.strip()
    assert mid, "mention create should print the mention id to stdout"

    # Sanity: open file exists
    assert (mentions_dir() / _ADVISOR / "open" / f"{mid}.md").is_file()

    body = _write_body(tmp_path)
    r = _run_close(body, resolves_mentions=mid)
    assert r.returncode == 0, r.stderr

    # Mention moved open → archive
    assert not (mentions_dir() / _ADVISOR / "open" / f"{mid}.md").exists()
    assert (mentions_dir() / _ADVISOR / "archive" / f"{mid}.md").is_file()

    # Session frontmatter captures resolved mention id
    f = sessions_dir() / f"{_DATE}-{_ADVISOR}-vid-review.md"
    assert mid in (fm_get(f, "mentions_resolved") or "")


# 6. --handoff-file files a handoff; session frontmatter records bare handoff slug
# STALE-BATS TRAP #2: bats asserts {date}-{slug}.md; file_handoff writes {date}-{from}-{slug}.md
def test_handoff_file_creates_handoff(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    hb = tmp_path / "handoff-body.md"
    hb.write_text("Handoff body text.\n")
    body = _write_body(tmp_path)
    r = _run_close(
        body,
        handoff_file=str(hb),
        handoff_to="spark-cmo",
        handoff_title="Pick up next week",
        handoff_slug="pick-up-next-week",
        handoff_priority="p2",
        handoff_issue="AI#12",
    )
    assert r.returncode == 0, r.stderr
    # STALE-BATS TRAP #2: correct filename includes from-token
    assert (handoffs_dir() / f"{_DATE}-{_ADVISOR}-pick-up-next-week.md").is_file()
    # Session frontmatter records bare slug (not filename)
    f = sessions_dir() / f"{_DATE}-{_ADVISOR}-vid-review.md"
    assert fm_get(f, "handoff") == "pick-up-next-week"


# 7. Unknown decision slug → exit != 0, "ghost-slug" or "not found" in stderr
def test_unknown_decision_errors(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    body = _write_body(tmp_path)
    r = _run_close(body, decisions="ghost-slug")
    assert r.returncode != 0
    assert "ghost-slug" in r.stderr or "not found" in r.stderr


# 8. Idempotent: run twice → exactly one session file
def test_idempotent(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    body = _write_body(tmp_path)
    _run_close(body)
    _run_close(body)
    count = len(list(sessions_dir().glob("*.md")))
    assert count == 1


# 9. Does NOT commit: session file written but git shows it as untracked (not committed)
def test_does_not_commit(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    ai = Path(os.environ["CONCLAVE_AI_ROOT"])
    # Establish a clean git baseline
    subprocess.run(["git", "init", "-q"], cwd=ai, check=True)
    subprocess.run(["git", "add", "-A"], cwd=ai, check=True)
    subprocess.run(
        ["git", "-c", "user.email=test@test.com", "-c", "user.name=Test",
         "commit", "-q", "-m", "init"],
        cwd=ai, check=True,
    )
    body = _write_body(tmp_path)
    r = _run_close(body)
    assert r.returncode == 0, r.stderr
    # Session file should appear as untracked — close_session never commits
    result = subprocess.run(
        ["git", "status", "--short"], cwd=ai, capture_output=True, text=True, check=True,
    )
    assert len(result.stdout.strip()) > 0, "expected untracked session file; git shows clean"


# 10. Required args enforced: missing slug/date/body-file → exit != 0, "required" in stderr
def test_required_args_enforced(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    r = run_engine("session", "close", "--advisor", "kai-cto")
    assert r.returncode != 0
    assert "required" in r.stderr


# --- Emission gate tests (ported from team-done-emission-gate.bats) ---

# 11. Gate BLOCKS when no emission file exists
def test_emission_gate_blocks_when_no_emission(tmp_path):
    bare_root = tmp_path / "ai"
    (bare_root / "ops" / "feedback").mkdir(parents=True)
    env = {
        "CONCLAVE_AI_ROOT": str(bare_root),
        "ADVISOR_NAME": "atlas",
        "SESSION_ID": "test-session-001",
        "TODAY": "2026-05-25",
    }
    r = run_engine("session", "emission-gate", env=env)
    assert r.returncode != 0
    combined = r.stdout + r.stderr
    assert "Missing or draft" in combined or "conclave:feedback" in combined


# 12. Gate PASSES when emission file exists, is not a draft, AND validates (GH#310)
def test_emission_gate_passes_when_emission_present(tmp_path):
    """The fixture grew a real review in GH#310, and that is the point of the change.

    It used to be `---\n_draft: false\nsummary: test\n---\n` — a file `Review` rejects on
    six required fields — and the gate passed it. The test was not wrong about the code;
    it recorded exactly what the code did, which is that AC12 was a `re.search` for one
    line and never looked at the schema. A fixture that only has to carry `_draft: false`
    IS the defect, stated as a test.
    """
    bare_root = tmp_path / "ai"
    emission_dir = bare_root / "ops" / "feedback" / "2026-05-25"
    emission_dir.mkdir(parents=True)
    (emission_dir / "atlas-test-session-001.md").write_text(
        "---\n"
        "feedback_id: fb-close-fixture\n"
        "agent: atlas\n"
        "agent_type: advisor\n"
        "session_ref: test-session-001\n"
        "created: '2026-05-25T09:00:00Z'\n"
        "updated_at: '2026-05-25T09:00:00Z'\n"
        "skill_version: sha256:000000000000\n"
        "summary: test\n"
        "items: []\n"
        "below_threshold_count: 0\n"
        "_draft: false\n"
        "---\n"
    )
    env = {
        "CONCLAVE_AI_ROOT": str(bare_root),
        "ADVISOR_NAME": "atlas",
        "SESSION_ID": "test-session-001",
        "TODAY": "2026-05-25",
    }
    r = run_engine("session", "emission-gate", env=env)
    assert r.returncode == 0, r.stderr


def test_emission_gate_defaults_today_to_utc(tmp_path, monkeypatch):
    """Without TODAY in env, emission-gate resolves UTC date to match feedback_emit.py."""
    from datetime import UTC, datetime

    utc_today = datetime.now(UTC).date().isoformat()
    bare_root = tmp_path / "ai"
    emission_dir = bare_root / "ops" / "feedback" / utc_today
    emission_dir.mkdir(parents=True)
    (emission_dir / "atlas-utc-sess.md").write_text(
        "---\n"
        "feedback_id: fb-utc-fixture\n"
        "agent: atlas\n"
        "agent_type: advisor\n"
        "session_ref: utc-sess\n"
        f"created: '{utc_today}T00:05:00Z'\n"
        f"updated_at: '{utc_today}T00:05:00Z'\n"
        "skill_version: sha256:000000000000\n"
        "summary: test\n"
        "items: []\n"
        "below_threshold_count: 0\n"
        "_draft: false\n"
        "---\n"
    )
    env = {
        "CONCLAVE_AI_ROOT": str(bare_root),
        "ADVISOR_NAME": "atlas",
        "SESSION_ID": "utc-sess",
    }
    monkeypatch.delenv("TODAY", raising=False)
    r = run_engine("session", "emission-gate", env=env)
    assert r.returncode == 0, r.stderr


# 12. #55 — closing a session with a handoff that references nothing must fail BEFORE the
#     session document is written, or the tree keeps a closed session whose handoff never
#     landed, indistinguishable from a session that needed none.
def test_close_refuses_a_handoff_with_no_reference(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    hb = tmp_path / "handoff-body.md"
    hb.write_text("Handoff body text.\n")
    body = _write_body(tmp_path)
    r = _run_close(
        body,
        handoff_file=str(hb),
        handoff_to="spark-cmo",
        handoff_title="Pick up next week",
        handoff_slug="no-reference",
        handoff_priority="p2",
    )
    assert r.returncode != 0
    assert "--handoff-issue" in r.stderr
    assert not (handoffs_dir() / f"{_DATE}-{_ADVISOR}-no-reference.md").exists()
    assert not (sessions_dir() / f"{_DATE}-{_ADVISOR}-vid-review.md").exists(), \
        "session document written despite the handoff being refused"


# --- the record a session writes must be YAML its readers can parse ---

_HOSTILE_REFLEXIONS = [
    "The gate passed: the mutation did not.",          # ": " -> reads as a mapping
    "A cap owes its caller the list, not the count",   # comma in a plain scalar
    "'quoted' and \"double\" both appear here",        # both quote styles
    "- leading dash reads as a sequence item",         # block-sequence indicator
    "# leading hash reads as a comment",               # comment indicator
    "{a: 1} looks like a flow mapping",                # flow indicators
    "trailing backslash \\",                           # escape at end of scalar
    "line one\nline two",                              # embedded newline
]


def test_session_frontmatter_is_yaml_for_every_reflexion(seed_advisors, tmp_path):
    """Free prose is substituted into `reflexion: {{reflexion}}` unquoted, so any
    reflexion carrying ": " makes the record's own frontmatter invalid YAML.

    Measured on the live corpus 2026-09-09: 39 of 77 session records (51%) do not
    parse. It has stayed invisible because every engine reader of these records is
    line-based on purpose (`enginelib.advisors._frontmatter_value`), so the first
    consumer to reach for a YAML parser — or any external tool, Dataview included —
    is the one that pays.
    """
    import yaml

    seed_advisors(_ADVISOR, "spark-cmo")
    for n, reflexion in enumerate(_HOSTILE_REFLEXIONS):
        body = _write_body(tmp_path)
        r = _run_close(body, slug=f"yaml-case-{n}", reflexion=reflexion)
        assert r.returncode == 0, r.stderr
        path = sessions_dir() / f"{_DATE}-{_ADVISOR}-yaml-case-{n}.md"
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---\n"), path
        fm = text.split("---\n", 2)[1]
        try:
            meta = yaml.safe_load(fm)
        except yaml.YAMLError as exc:
            raise AssertionError(
                f"reflexion {reflexion!r} produced invalid YAML:\n{fm}\n{exc}") from exc
        assert isinstance(meta, dict), f"frontmatter is not a mapping: {meta!r}"
        assert meta["reflexion"] == reflexion, (
            f"round-trip changed the value: {meta['reflexion']!r} != {reflexion!r}")
        assert meta["advisor"] == _ADVISOR


def test_session_frontmatter_is_yaml_for_a_hostile_duration(seed_advisors, tmp_path):
    """`duration_estimate` is the second free-prose field in the same frontmatter and
    breaks it the same way; fixing only the field that was reported leaves the next one."""
    import yaml

    seed_advisors(_ADVISOR, "spark-cmo")
    body = _write_body(tmp_path)
    r = _run_close(body, slug="yaml-duration", duration_estimate="3h: two of them on one bug")
    assert r.returncode == 0, r.stderr
    fm = (sessions_dir() / f"{_DATE}-{_ADVISOR}-yaml-duration.md").read_text(
        encoding="utf-8").split("---\n", 2)[1]
    meta = yaml.safe_load(fm)
    assert meta["duration_estimate"] == "3h: two of them on one bug"


def test_the_writer_and_the_engines_own_reader_agree(seed_advisors, tmp_path):
    """The gate that #256 needed and did not have.

    `test_session_frontmatter_is_yaml_for_every_reflexion` validates the record with
    `yaml.safe_load` -- the right parser, and not the one the engine uses. session-init
    reads the field line-by-line (`_extract_reflexion`), so #256 could switch the writer
    to block scalars, pass its own test, and hand every following session the literal
    "|-" as its prior. Asserting the format is not asserting the consumer.

    This test spans both: write through the real CLI, read through the real reader.
    """
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lifecycle"))
    import session_init

    seed_advisors(_ADVISOR, "spark-cmo")
    for n, reflexion in enumerate(_HOSTILE_REFLEXIONS):
        if "\n" in reflexion:
            continue  # rendered as one bullet by design; covered in test_session_init
        body = _write_body(tmp_path)
        r = _run_close(body, slug=f"roundtrip-{n}", reflexion=reflexion)
        assert r.returncode == 0, r.stderr
        path = sessions_dir() / f"{_DATE}-{_ADVISOR}-roundtrip-{n}.md"
        got = session_init._extract_reflexion(path)
        assert got == reflexion, (
            f"the engine's own reader disagrees with its own writer:\n"
            f"  wrote: {reflexion!r}\n  read : {got!r}")


def test_list_fields_survive_hash_prefixed_ids(seed_advisors, tmp_path):
    """`--issues-touched '#17,#18'` renders as `issues: [#17,#18]`, and `#` opens a YAML
    comment: the flow sequence never closes, so the parser runs to the next key and
    blames it. 9 of 77 live records fail this way, and the error's problem_mark points
    at `mentions_resolved: []` two lines below -- an innocent line.

    Distinct from the ": " hazard #256 fixed. `_as_list` interpolates the CSV raw, and
    `--gh-issue`'s own help text advertises the `#12` form, so the writer still produced
    invalid frontmatter after #256 shipped. Measured by running this CLI, 2026-09-09.
    """
    import yaml

    seed_advisors(_ADVISOR, "spark-cmo")
    body = _write_body(tmp_path)
    r = _run_close(body, slug="hash-ids", issues_touched="#17,#18")
    assert r.returncode == 0, r.stderr
    fm = (sessions_dir() / f"{_DATE}-{_ADVISOR}-hash-ids.md").read_text(
        encoding="utf-8").split("---\n", 2)[1]
    try:
        meta = yaml.safe_load(fm)
    except yaml.YAMLError as exc:
        raise AssertionError(
            f"hash-prefixed issue ids broke the frontmatter:\n{fm}\n{exc}") from exc
    assert isinstance(meta, dict)
    assert meta["issues"], "the issue list must not be empty or commented out"
    assert len(meta["issues"]) == 2, meta["issues"]
    assert all("17" in str(v) or "18" in str(v) for v in meta["issues"]), meta["issues"]
    # The neighbouring key is the one the parser blamed; pin that it survives.
    assert meta["mentions_resolved"] == []


def test_bare_numeric_ids_are_left_alone(seed_advisors, tmp_path):
    """Most of the corpus already writes `issues: [250,251]`, which is valid. The fix
    must not churn the shape that was never broken."""
    seed_advisors(_ADVISOR, "spark-cmo")
    body = _write_body(tmp_path)
    r = _run_close(body, slug="plain-ids", issues_touched="250,251")
    assert r.returncode == 0, r.stderr
    text = (sessions_dir() / f"{_DATE}-{_ADVISOR}-plain-ids.md").read_text(encoding="utf-8")
    assert "issues: [250,251]" in text, text.split("---\n", 2)[1]


# --- the close reports damaged records (#249 item 1, #374) ---------------------------

def _damaged_session(name: str = "2026-04-20-nexus-ceo-old.md") -> None:
    sessions_dir().mkdir(parents=True, exist_ok=True)
    (sessions_dir() / name).write_text(
        "---\nadvisor: nexus-ceo\nissues: [#26]\n---\n\nbody\n", encoding="utf-8"
    )


def test_close_reports_a_hand_edited_record(seed_advisors, tmp_path):
    """The check that shipped for this hung on `engine memory index`, which no protocol
    runs. Every session runs the close. Reddens under: removing the report from `_close`.
    """
    seed_advisors(_ADVISOR, "spark-cmo")
    _damaged_session()
    r = _run_close(_write_body(tmp_path))
    assert "2026-04-20-nexus-ceo-old.md" in r.stderr
    assert "close-session: 1 record(s) lost a value" in r.stderr


def test_a_damaged_record_does_not_block_the_close(seed_advisors, tmp_path):
    """Someone else's old damage is not a reason to lose this session's record."""
    seed_advisors(_ADVISOR, "spark-cmo")
    _damaged_session()
    assert _run_close(_write_body(tmp_path)).returncode == 0
    assert (sessions_dir() / f"{_DATE}-{_ADVISOR}-vid-review.md").is_file()


def test_a_record_that_cannot_be_read_does_not_fail_a_close_already_written(
    seed_advisors, tmp_path
):
    """Reddens under: letting the decode error escape after the session is on disk."""
    seed_advisors(_ADVISOR, "spark-cmo")
    sessions_dir().mkdir(parents=True, exist_ok=True)
    (sessions_dir() / "2026-04-20-nexus-ceo-bin.md").write_bytes(b"---\n\xff\xfe\n---\n")
    r = _run_close(_write_body(tmp_path))
    assert r.returncode == 0, r.stderr
    assert "records not checked" in r.stderr


def test_a_clean_corpus_closes_without_a_records_report(seed_advisors, tmp_path):
    seed_advisors(_ADVISOR, "spark-cmo")
    assert "lost a value" not in _run_close(_write_body(tmp_path)).stderr

"""Tests for Task 2.3 enrichments — queue.py (#8/#14), mentions.py (#5).

HERMETICITY: all tests use tmp_path; no live agent-memory/ tree is read or written.
The CONCLAVE_AI_ROOT env var is NOT needed here — ctx.repo_root is always tmp_path.
"""
from __future__ import annotations

import json
from datetime import UTC
from pathlib import Path

from briefing.scans import ScanCtx, mentions, queue

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def make_ctx(tmp_path: Path, advisor: str = "kai-cto") -> ScanCtx:
    short = advisor.split("-")[0]
    return ScanCtx(
        advisor=advisor,
        short_name=short,
        repo_root=tmp_path,
        decisions_dir=tmp_path / "agent-memory" / "advisors" / "decisions",
        sessions_dir=tmp_path / "agent-memory" / "advisors" / "sessions",
        mentions_dir=tmp_path / "agent-memory" / "advisors" / "mentions",
        gh_cache_dir=tmp_path / "agent-memory" / "gh-cache",
        personality_path=tmp_path / ".claude" / "skills" / f"team.{advisor}" / "memory" / "personality.md",
        project_root=tmp_path,
        plans_dir=tmp_path / ".claude" / "plans",
    )


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _make_gh_cache(cache_dir: Path, advisor: str, items: list[dict],
                   truncated: bool = False) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    json_str = json.dumps(items)
    trunc = "truncated: true\n" if truncated else ""
    content = f"---\ntype: gh-snapshot\n{trunc}---\n\n```json\n{json_str}\n```\n"
    (cache_dir / f"{advisor}.md").write_text(content, encoding="utf-8")


def _make_mention(
    open_dir: Path,
    mention_id: str,
    priority: str,
    created: str,
    from_: str = "quorum",
    ref_decision: str = "",
    ref_issue: str = "",
    body: str = "Some body text here.",
) -> None:
    open_dir.mkdir(parents=True, exist_ok=True)
    ref_decision_line = f"ref_decision: {ref_decision}" if ref_decision else "ref_decision: "
    ref_issue_line = f"ref_issue: {ref_issue}" if ref_issue else "ref_issue: "
    content = (
        f"---\ntype: mention\npriority: {priority}\ncreated: {created}\n"
        f"from: {from_}\nto: kai-cto\nstatus: open\n"
        f"source_session: test\ntarget_advisor: kai-cto\n"
        f"{ref_decision_line}\n{ref_issue_line}\n"
        f"schema_version: 1\n---\n\n## Body\n\n{body}\n"
    )
    (open_dir / f"{mention_id}.md").write_text(content, encoding="utf-8")


# ---------------------------------------------------------------------------
# queue.py — #14 repo prefix
# ---------------------------------------------------------------------------


class TestQueueRepoPrefix:
    def test_voidpay_ai_prefix(self, tmp_path):
        ctx = make_ctx(tmp_path)
        items = [
            {
                "number": 140,
                "title": "Spec 084 briefing",
                "labels": [{"name": "agent-infra"}],
                "repository": {"name": "voidpay-ai"},
            }
        ]
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, items)
        result = queue.build(ctx)
        assert "voidpay-ai#140" in result

    def test_voidpay_prefix(self, tmp_path):
        ctx = make_ctx(tmp_path)
        items = [
            {
                "number": 241,
                "title": "v1.1.3 hotfix",
                "labels": [{"name": "p0"}],
                "repository": {"name": "voidpay"},
            }
        ]
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, items)
        result = queue.build(ctx)
        assert "voidpay#241" in result

    def test_no_repository_field_falls_back_to_bare_number(self, tmp_path):
        ctx = make_ctx(tmp_path)
        items = [{"number": 99, "title": "Old format", "labels": []}]
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, items)
        result = queue.build(ctx)
        assert "#99" in result
        # Should not have an empty prefix like "#99"
        assert "- #99" in result

    def test_two_repos_both_prefixed(self, tmp_path):
        ctx = make_ctx(tmp_path)
        items = [
            {"number": 10, "title": "AI issue", "labels": [], "repository": {"name": "voidpay-ai"}},
            {"number": 20, "title": "Code issue", "labels": [], "repository": {"name": "voidpay"}},
        ]
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, items)
        result = queue.build(ctx)
        assert "voidpay-ai#10" in result
        assert "voidpay#20" in result


# ---------------------------------------------------------------------------
# queue.py — #204 truncation disclosure
# ---------------------------------------------------------------------------


class TestQueueTruncationDisclosure:
    """A capped list that does not say it is capped reads as a complete one.

    Measured on the authoring instance: 74 open issues for one advisor, a snapshot of
    exactly 50, and a briefing section titled "My open queue" rendering all 50 with
    nothing to indicate the other 24 existed."""

    def test_notice_when_snapshot_is_truncated(self, tmp_path):
        ctx = make_ctx(tmp_path)
        items = [{"number": n, "title": f"issue {n}", "labels": [],
                  "repository": {"name": "conclave"}} for n in range(3)]
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, items, truncated=True)
        result = queue.build(ctx)
        assert "truncated" in result.lower(), result

    def test_no_notice_when_complete(self, tmp_path):
        ctx = make_ctx(tmp_path)
        items = [{"number": 1, "title": "only one", "labels": [],
                  "repository": {"name": "conclave"}}]
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, items)
        result = queue.build(ctx)
        assert "truncated" not in result.lower(), result


# ---------------------------------------------------------------------------
# queue.py — #8 issue age
# ---------------------------------------------------------------------------


class TestQueueIssueAge:
    def test_age_shown_when_updated_at_present(self, tmp_path):
        ctx = make_ctx(tmp_path)
        items = [
            {
                "number": 1,
                "title": "Aged issue",
                "labels": [],
                "repository": {"name": "voidpay-ai"},
                "updatedAt": "2020-01-01T00:00:00Z",  # very old — gh's own field name
            }
        ]
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, items)
        result = queue.build(ctx)
        assert "updated" in result
        assert "ago" in result

    def test_no_age_when_updated_at_absent(self, tmp_path):
        ctx = make_ctx(tmp_path)
        items = [
            {
                "number": 2,
                "title": "No age",
                "labels": [],
                "repository": {"name": "voidpay-ai"},
            }
        ]
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, items)
        result = queue.build(ctx)
        assert "updated" not in result

    def test_today_label(self, tmp_path):
        from datetime import datetime

        ctx = make_ctx(tmp_path)
        now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        items = [
            {
                "number": 3,
                "title": "Fresh issue",
                "labels": [],
                "repository": {"name": "voidpay-ai"},
                "updatedAt": now_iso,
            }
        ]
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, items)
        result = queue.build(ctx)
        assert "today" in result

    def test_missing_cache_returns_placeholder(self, tmp_path):
        ctx = make_ctx(tmp_path)
        result = queue.build(ctx)
        assert result == "_(no open issues for advisor:kai-cto)_"

    def test_empty_items_returns_placeholder(self, tmp_path):
        ctx = make_ctx(tmp_path)
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, [])
        result = queue.build(ctx)
        assert result == "_(no open issues for advisor:kai-cto)_"


# ---------------------------------------------------------------------------
# mentions.py — #5 enrichment (from + ref + excerpt)
# ---------------------------------------------------------------------------


class TestMentionsEnrichment:
    def test_from_field_included(self, tmp_path):
        ctx = make_ctx(tmp_path)
        open_dir = ctx.mentions_dir / ctx.advisor / "open"
        _make_mention(open_dir, "m-001", "p1", "2026-05-20T00:00:00", from_="nexus-ceo")
        result = mentions.build(ctx)
        assert "from:nexus-ceo" in result

    def test_ref_decision_included(self, tmp_path):
        ctx = make_ctx(tmp_path)
        open_dir = ctx.mentions_dir / ctx.advisor / "open"
        _make_mention(open_dir, "m-002", "p1", "2026-05-20T00:00:00", ref_decision="solana-defer")
        result = mentions.build(ctx)
        assert "→ dec:solana-defer" in result

    def test_ref_issue_included(self, tmp_path):
        ctx = make_ctx(tmp_path)
        open_dir = ctx.mentions_dir / ctx.advisor / "open"
        _make_mention(open_dir, "m-003", "p1", "2026-05-20T00:00:00", ref_issue="AI#107")
        result = mentions.build(ctx)
        assert "→ issue:AI#107" in result

    def test_body_excerpt_included(self, tmp_path):
        ctx = make_ctx(tmp_path)
        open_dir = ctx.mentions_dir / ctx.advisor / "open"
        _make_mention(
            open_dir, "m-004", "p2", "2026-05-20T00:00:00",
            body="Important context for this mention."
        )
        result = mentions.build(ctx)
        assert "Important context for this mention." in result

    def test_excerpt_truncated_at_80(self, tmp_path):
        ctx = make_ctx(tmp_path)
        open_dir = ctx.mentions_dir / ctx.advisor / "open"
        long_body = "A" * 100
        _make_mention(open_dir, "m-005", "p2", "2026-05-20T00:00:00", body=long_body)
        result = mentions.build(ctx)
        # Excerpt in result must be ≤ 80 chars + "…"
        assert "…" in result

    def test_sort_order_preserved_with_enrichment(self, tmp_path):
        ctx = make_ctx(tmp_path)
        open_dir = ctx.mentions_dir / ctx.advisor / "open"
        _make_mention(open_dir, "m-p2", "p2", "2026-01-01T00:00:00")
        _make_mention(open_dir, "m-p0", "p0", "2026-05-01T00:00:00")
        result = mentions.build(ctx)
        lines = result.splitlines()
        assert "[p0]" in lines[0]
        assert "[p2]" in lines[1]

    def test_missing_from_no_from_part(self, tmp_path):
        ctx = make_ctx(tmp_path)
        open_dir = ctx.mentions_dir / ctx.advisor / "open"
        # Write mention without 'from' field.
        open_dir.mkdir(parents=True, exist_ok=True)
        content = (
            "---\ntype: mention\npriority: p1\ncreated: 2026-05-20T00:00:00\n"
            "status: open\nsource_session: t\ntarget_advisor: kai-cto\n"
            "schema_version: 1\n---\n\nbody\n"
        )
        (open_dir / "m-nofrom.md").write_text(content, encoding="utf-8")
        result = mentions.build(ctx)
        assert "from:" not in result

    def test_missing_dir_returns_placeholder(self, tmp_path):
        ctx = make_ctx(tmp_path)
        result = mentions.build(ctx)
        assert result == "_(no open mentions)_"

    def test_empty_dir_returns_placeholder(self, tmp_path):
        ctx = make_ctx(tmp_path)
        open_dir = ctx.mentions_dir / ctx.advisor / "open"
        open_dir.mkdir(parents=True)
        result = mentions.build(ctx)
        assert result == "_(no open mentions)_"


# ---------------------------------------------------------------------------
# queue.py — short by default (spec 125)
# ---------------------------------------------------------------------------


def _issue(num: int, *labels: str, updated: str = "2026-09-01T00:00:00Z") -> dict:
    return {
        "number": num,
        "title": f"issue {num}",
        "labels": [{"name": name} for name in labels],
        "repository": {"name": "demo"},
        "updatedAt": updated,
    }


class TestQueueIsShort:
    """It listed every open issue: 76 rows, 12 411 characters, read at every session start."""

    def _build(self, tmp_path: Path, items: list[dict], truncated: bool = False) -> list[str]:
        ctx = make_ctx(tmp_path)
        _make_gh_cache(ctx.gh_cache_dir, ctx.advisor, items, truncated=truncated)
        return queue.build(ctx).splitlines()

    @staticmethod
    def _refs(lines: list[str]) -> list[str]:
        return [ln.split(" | ")[0] for ln in lines if ln.startswith("- demo#")]

    def test_p2_is_counted_and_not_listed(self, tmp_path):
        items = [_issue(n, "p2") for n in range(100, 200)] + [_issue(1, "p1"), _issue(2, "p0")]
        out = self._build(tmp_path, items)
        assert out[0] == "102 open: 1 p0, 1 p1, 100 p2"
        assert self._refs(out) == ["- demo#2", "- demo#1"]

    def test_urgent_rows_are_capped_and_the_cap_is_said(self, tmp_path):
        out = self._build(tmp_path, [_issue(n, "p1") for n in range(1, 31)])
        assert len(self._refs(out)) == 10
        assert "- _(20 more p0/p1 not listed)_" in out

    def test_a_queue_without_urgent_issues_does_not_read_as_empty(self, tmp_path):
        items = [_issue(n, "bug", updated=f"2026-09-{n:02d}T00:00:00Z") for n in range(1, 21)]
        out = self._build(tmp_path, items)
        assert out[0] == "20 open: 20 without a priority"
        assert self._refs(out) == [f"- demo#{n}" for n in (20, 19, 18, 17, 16)]

    def test_a_truncated_snapshot_is_still_a_floor(self, tmp_path):
        out = self._build(tmp_path, [_issue(n, "p2") for n in range(1, 51)], truncated=True)
        assert any("snapshot truncated at 50" in ln for ln in out)

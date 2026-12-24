"""scans/queue.py — section 4: My open queue (from gh-cache).

A count of every open issue, then rows for p0 and p1 only (spec 125): the section is read at every
session start, and the full list lives in GitHub.

Port of briefing-build.sh lines 233-248.
Reads the gh-cache snapshot for the advisor.
No live gh calls.

Enrichments (spec 084 Task 2.3):
  #8  issue-age  — appends "updated <N>d ago" when updated_at present in cache
  #14 repo-prefix — prefixes issue number with the repo short name (e.g. main-repo#N / ai-repo#N)
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from briefing.scans import ScanCtx
from briefing.scans._gh_cache import as_of
from enginelib.advisors import advisor_label

# Matches the json fence written by gh-fetch.sh (same regex as _gh_cache.py).
_JSON_FENCE_RE = re.compile(r"^```json\s*\n(.*?)\n```", re.DOTALL | re.MULTILINE)


_PRIORITIES = ("p0", "p1", "p2")
_URGENT = ("p0", "p1")
_URGENT_SHOWN = 10
#: Shown when nothing is p0 or p1, so a repo without priority labels does not read as empty.
_RECENT_SHOWN = 5


def _priority(item: dict) -> str:
    names = {lbl["name"] for lbl in item.get("labels", [])}
    return next((p for p in _PRIORITIES if p in names), "")


def _age_label(updated_at: str) -> str:
    """Return a short human-readable age string from an ISO-8601 updated_at value.

    Returns empty string on any parse failure so callers can skip gracefully.
    """
    try:
        dt = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
        now = datetime.now(UTC)
        days = (now - dt).days
        if days == 0:
            return "today"
        if days == 1:
            return "1d ago"
        return f"{days}d ago"
    except (ValueError, AttributeError):
        return ""


def read_items(cache_path: Path, advisor: str) -> list[dict]:
    """Parse ONE gh-cache snapshot at an explicit path and return its raw items.

    Public because the instance-wide sections are roster walks over N caches, and a
    walk needs a per-PATH read: `collect()` below resolves the path from the ctx's own
    advisor, which is precisely the thing an iteration is replacing (GH#269).

    Missing/corrupt cache → WARN to stderr + return []. That [] is indistinguishable
    from a snapshot holding zero items, so a caller that must tell the two apart reads
    `_gh_cache.captured_at` first and does not call this at all.
    """
    if not cache_path.is_file():
        print(
            f"WARN: gh-cache miss for {advisor} — run: "
            f"python -m engine lifecycle gh-fetch --advisor {advisor}",
            file=sys.stderr,
        )
        return []

    text = cache_path.read_text(encoding="utf-8")
    m = _JSON_FENCE_RE.search(text)
    if not m:
        return []
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return []


def _snapshot_truncated(cache_path: Path) -> bool:
    """Whether gh-fetch reported hitting its result cap for this snapshot (#204)."""
    if not cache_path.is_file():
        return False
    header = cache_path.read_text(encoding="utf-8").split("---", 2)
    return len(header) > 1 and "truncated: true" in header[1]


def format_row(item: dict) -> str | None:
    """Format a single gh-cache item as an enriched queue line.

    Public for the same reason as `read_items`: `p0.py` renders rows from the same
    snapshots and used to build its own, shorter line from `read_gh_cache` strings —
    so the identical issue appeared as `synthetic#202` in one section of a briefing
    and as a bare `#202` two sections below it.

    Format: <repo>#<num> | <title> | <labels> | updated <age>
    The age and repo prefix are omitted gracefully when data is absent.
    """
    num = item.get("number")
    title = item.get("title", "")
    labels_raw = item.get("labels", [])
    labels = " ".join(lbl["name"] for lbl in labels_raw)

    if not title and num is None:
        return None

    # #14 repo prefix
    repo_name = (item.get("repository") or {}).get("name", "")
    prefix = repo_name
    if prefix:
        issue_ref = f"{prefix}#{num}"
    else:
        issue_ref = f"#{num}"

    # #8 issue age. `updatedAt` is gh's own field name — the producer's. The consumer
    # read `updated_at` and the producer requested neither, so this suffix had never
    # rendered in a real briefing (#204); the test that covered it hand-built the field.
    updated_at = item.get("updatedAt", "")
    age = _age_label(updated_at) if updated_at else ""
    age_part = f" | updated {age}" if age else ""

    return f"{issue_ref} | {title} | {labels}{age_part}"


def collect(ctx: ScanCtx) -> list[dict]:
    """The rows this section is built from: the advisor's raw gh-cache items.

    The public data seam GH#57 needs, and deliberately ADVISOR-scoped: one cache is
    one advisor's view, and that is the honest unit. The instance-wide number is the
    union of these across the roster, assembled by the caller — never by widening
    this read, because a widened read has no way to report that one of the caches it
    silently merged was two hours older than the rest (plan 057 §2, T7).

    Returns the items unformatted. `build()` below is one printer over this shape;
    the status projection is another, and it needs the labels and the repository as
    data rather than as a joined string.
    """
    key = ctx.advisor_key
    return read_items(ctx.gh_cache_dir / f"{key}.md", advisor=key)


def issue_identity(item: dict) -> str:
    """A stable cross-cache key for one issue: "<repo>#<number>".

    Deduping a mosaic needs an identity that survives appearing in two advisors'
    caches. The number alone is not one — this instance runs two repos, and
    conclave#57 and conclave-ai#57 are different issues.
    """
    repo = (item.get("repository") or {}).get("name", "")
    return f"{repo}#{item.get('number')}"


def build(ctx: ScanCtx) -> str:
    """Return the open-issue count by priority and the rows worth reading at a start.

    Rows are p0 then p1; with neither, the most recently updated issues. Each row is enriched
    with repo prefix (#14) and issue age (#8).
    The line with the count also names the day of a stale snapshot, and a snapshot that was
    never taken reads "not measured", never as zero (GH#234).
    Placeholder: _(no open issues for advisor:<id>)_
    """
    key = ctx.advisor_key
    cache_path = ctx.gh_cache_dir / f"{key}.md"
    if not cache_path.is_file():
        return (
            f"_(not measured: no GitHub snapshot for {advisor_label(key)} — "
            f"run: python -m engine lifecycle gh-fetch --advisor {key})_"
        )
    items = read_items(cache_path, advisor=key)
    age = as_of(cache_path)

    items = [it for it in items if format_row(it)]
    if not items:
        return f"_(no open issues for {advisor_label(key)}{age})_"

    counts = Counter(_priority(it) for it in items)
    parts = [f"{counts[p]} {p}" for p in _PRIORITIES if counts[p]]
    if counts[""]:
        parts.append(f"{counts['']} without a priority")
    lines = [f"{len(items)} open{age}: {', '.join(parts)}", ""]

    urgent = [it for p in _URGENT for it in items if _priority(it) == p]
    shown = urgent[:_URGENT_SHOWN] or sorted(
        items, key=lambda it: it.get("updatedAt") or "", reverse=True)[:_RECENT_SHOWN]
    lines += [f"- {format_row(it)}" for it in shown]
    if len(urgent) > _URGENT_SHOWN:
        lines.append(f"- _({len(urgent) - _URGENT_SHOWN} more p0/p1 not listed)_")
    if _snapshot_truncated(cache_path):
        lines.append(
            f"- _(snapshot truncated at {len(items)} — more open issues exist; "
            f"the count above is a floor, not the queue)_"
        )
    return "\n".join(lines)

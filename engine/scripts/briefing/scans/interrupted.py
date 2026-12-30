"""scans/interrupted.py — section: Interrupted work (Phase 2, #10).

Renders resume-prompts from ops/handoffs/ that have ``status: open`` (or
any non-terminal status), newest first. Shows path, the day it was written, and the
status field. The day comes from the record (`enginelib.age`), so a briefing built in a
fresh clone is the briefing built on the operator's machine.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import frontmatter

from briefing.scans import ScanCtx
from enginelib.advisors import handoff_recipient, known_advisors, registry_advisors, with_meta
from enginelib.age import written_at

_PLACEHOLDER = "_(no interrupted work / open resume-prompts found)_"

# Terminal statuses — files with these are excluded.
_TERMINAL = {"complete", "completed", "done", "archived", "closed", "superseded"}

_MAX_ITEMS = 5


def collect(ctx: ScanCtx) -> list[tuple[Path, str, str]]:
    """The rows this section is built from: [(path, day, status)].

    The public data seam GH#57 needs. `build()` below is one printer over it; the
    status projection is another. Deliberately unfiltered by advisor — this walk
    always was instance-wide (it reads no advisor field at all), and the projection
    needs that fact stated rather than rediscovered.
    """
    return _collect_open_handoffs(ctx.repo_root / "ops" / "handoffs")


def _recipient_for_handoff(
    path: Path,
    meta: Mapping[str, Any],
    roster: Collection[str],
) -> str | None:
    """Resolve the handoff's intended recipient from header prose or `to:` frontmatter."""
    rec = handoff_recipient(path, roster)
    if rec is not None:
        return rec
    raw_to = str(meta.get("to") or "").strip()
    if raw_to and raw_to in roster:
        return raw_to
    return None


def _is_mine_fallback(path: Path, meta: Mapping[str, Any], advisor: str, roster: Collection[str]) -> bool:
    """Fallback ownership check when a handoff names no hired recipient (legacy/executor notes)."""
    sender = str(meta.get("from") or "").strip()
    if sender == advisor or f"-{advisor}-" in path.name:
        return True
    if sender in roster:
        return False
    return not any(f"-{other}-" in path.name for other in roster if other != advisor)


def mine(ctx: ScanCtx, roster: Collection[str] | None = None) -> list[tuple[Path, str, str]]:
    """The open handoffs that are *ctx.advisor*'s, rows as `collect` returns them.

    *roster* is who a handoff can be addressed to. The default asks `known_advisors`, which
    follows CLAUDE_PROJECT_DIR; a caller serving another project passes its own.
    """
    if roster is None:
        roster = with_meta(
            known_advisors(ctx.repo_root) | registry_advisors(ctx.repo_root / ".claude" / "skills")
        )
    return _owned(ctx, collect(ctx), roster)


def _owned(
    ctx: ScanCtx, items: list[tuple[Path, str, str]], roster: Collection[str]
) -> list[tuple[Path, str, str]]:
    owned: list[tuple[Path, str, str]] = []
    for path, day, status in items:
        try:
            meta: Mapping[str, Any] = frontmatter.load(str(path)).metadata
        except Exception:
            meta = {}
        recipient = _recipient_for_handoff(path, meta, roster)
        if recipient == ctx.advisor or (
            recipient is None
            and ctx.advisor
            and _is_mine_fallback(path, meta, ctx.advisor, roster)
        ):
            owned.append((path, day, status))
    return owned


def build(ctx: ScanCtx) -> str:
    """Return markdown list of open resume-prompts scoped to *ctx.advisor* (#272)."""
    items = collect(ctx)

    if not items:
        return _PLACEHOLDER

    roster = with_meta(known_advisors(ctx.repo_root) | registry_advisors(ctx.repo_root / ".claude" / "skills"))
    rows = _owned(ctx, items, roster)
    others_count = len(items) - len(rows)

    if not rows:
        if others_count > 0:
            return (
                f"_(no interrupted work for {ctx.advisor}; "
                f"+{others_count} open handoff(s) for other advisors)_"
            )
        return _PLACEHOLDER

    lines: list[str] = []
    for path, day, status in rows[:_MAX_ITEMS]:
        rel = path.relative_to(ctx.repo_root)
        lines.append(f"- [{path.name}]({rel}) — status: `{status}` — written: {day}")

    if others_count > 0:
        lines.append(f"\n_(+{others_count} open handoff(s) for other advisors)_")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _collect_open_handoffs(
    handoffs_dir: Path,
) -> list[tuple[Path, str, str]]:
    """Return [(path, day, status)] for non-terminal handoff .md files.

    Newest first; two written on one day fall back to the filename.
    """
    if not handoffs_dir.is_dir():
        return []

    candidates: list[tuple[float, Path, str]] = []

    for md in handoffs_dir.glob("*.md"):
        if md.name.startswith("_") or md.name == "INDEX.md":
            continue
        try:
            post = frontmatter.load(str(md))
        except Exception:
            continue

        status = str(post.metadata.get("status", "open")).lower()
        if status in _TERMINAL:
            continue

        try:
            written = written_at(md)
        except OSError:
            continue

        candidates.append((written, md, status))

    candidates.sort(key=lambda t: (t[0], t[1].name), reverse=True)

    results: list[tuple[Path, str, str]] = []
    for written, path, status in candidates:
        results.append((path, datetime.fromtimestamp(written).strftime("%Y-%m-%d"), status))

    return results

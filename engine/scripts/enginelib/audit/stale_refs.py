"""enginelib/audit/stale_refs.py — open mentions / live handoffs pointing at closed issues or PRs.

Shipping an issue or merging a PR does not automatically close the mention or archive the
handoff that cited it, so both linger for months in briefings and `session-init`.

I/O-free: callers pass `(path, text)` tuples and the set of closed issue / merged PR numbers.
"""
from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from pathlib import Path

from enginelib.audit import Findings

# Match refs in frontmatter (`ref_issue:`, `issue:`) and the first 10 header lines.
_HEAD_LINES = 10
_FM_KEY_RE = re.compile(r"^(?:ref_issue|issue):\s*(.+)$", re.MULTILINE)
_HEADER_REF_RE = re.compile(r"(?:\bGH#|\bPR\s*#|\*\*Issue\*\*:\s*(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#|#)(\d+)\b")
_NUM_RE = re.compile(r"#(\d+)\b")


def _frontmatter_and_header(text: str) -> tuple[str, str]:
    """Return (frontmatter_text, first_header_lines)."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        fm: list[str] = []
        end = 0
        for idx, line in enumerate(lines[1:], start=1):
            if line.strip() == "---":
                end = idx + 1
                break
            fm.append(line)
        if end:
            return "\n".join(fm), "\n".join(lines[end : end + _HEAD_LINES])
    return "", "\n".join(lines[:_HEAD_LINES])


def extract_issue_numbers(text: str) -> set[int]:
    """Extract issue/PR numbers referenced in frontmatter (`ref_issue`/`issue`) or header prose."""
    fm, header = _frontmatter_and_header(text)
    nums: set[int] = set()
    for match in _FM_KEY_RE.finditer(fm):
        val = match.group(1).strip().strip('"').strip("'")
        if val.isdigit():
            nums.add(int(val))
        else:
            for nm in _NUM_RE.finditer(val):
                nums.add(int(nm.group(1)))
    for hm in _HEADER_REF_RE.finditer(header):
        # Avoid matching markdown headings or lone tokens; regex only fires on `#<digits>`.
        nums.add(int(hm.group(1)))
    return nums


def run(
    mentions: Iterable[tuple[Path, str]],
    handoffs: Iterable[tuple[Path, str]],
    closed_numbers: Collection[int],
) -> Findings:
    """Flag open mentions and live handoffs whose referenced issue/PR numbers are closed/merged."""
    findings = Findings()
    closed = set(closed_numbers)
    if not closed:
        return findings

    for path, text in mentions:
        hits = sorted(extract_issue_numbers(text) & closed)
        if hits:
            refs = ", ".join(f"#{n}" for n in hits)
            advisor = path.parent.parent.name if path.parent.name == "open" else "<advisor>"
            findings.warn.append(
                f"open mention {path.name} references closed/merged {refs} — "
                f"verify and close with `engine mention resolve --id {path.stem} "
                f"--by {advisor} --note \"<proof>\"`"
            )

    for path, text in handoffs:
        hits = sorted(extract_issue_numbers(text) & closed)
        if hits:
            refs = ", ".join(f"#{n}" for n in hits)
            findings.warn.append(
                f"live handoff {path.name} references closed/merged {refs} — "
                f"verify and archive with `engine lifecycle archive-handoff {path.name}`"
            )

    return findings

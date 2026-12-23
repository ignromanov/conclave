"""enginelib/audit/stale_refs.py — open mentions / live handoffs whose work is already closed.

Shipping an issue or merging a PR does not automatically close the mention or archive the
handoff that cited it, so both linger for months in briefings and `session-init`.

A record is flagged only when EVERY ref that counts is closed. The ref it declares as its own
(`ref_issue:`, `issue:` or `**Issue**:`) counts alone; prose refs count when nothing is declared.
Prose also cites history, and one closed citation says nothing about the work still open.

I/O-free: callers pass `(path, text)` tuples and the closed numbers of each repo.
"""
from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path

from enginelib.audit import Findings

# Prose refs are read from the first 10 lines below the frontmatter.
_HEAD_LINES = 10
_FM_KEY_RE = re.compile(r"^(?:ref_issue|issue):\s*(.+)$", re.MULTILINE)
_ISSUE_LINE_RE = re.compile(r"^\W*\*\*Issue\*\*:(.+)$", re.MULTILINE)
_URL_RE = re.compile(r"github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/(\d+)")
_REF_RE = re.compile(r"(?P<prefix>[\w.-]+(?:/[\w.-]+)?)?#(?P<num>\d+)\b")
# `spec #3` numbers a spec, not an issue.
_SPEC_REF_RE = re.compile(r"\bspec\s+#\d+", re.IGNORECASE)

#: (owner/repo, number)
Ref = tuple[str, int]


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


def _refs_in(text: str, code_repo: str, data_repo: str) -> set[Ref]:
    refs = {(m.group(1), int(m.group(2))) for m in _URL_RE.finditer(text)}
    for m in _REF_RE.finditer(_SPEC_REF_RE.sub("", _URL_RE.sub("", text))):
        prefix = m.group("prefix") or ""
        if prefix in ("", "GH", "PR"):
            repo = code_repo
        elif prefix == "AI":
            repo = data_repo
        elif "/" in prefix:
            repo = prefix
        else:
            # A bare repo name (`conclave#12`) resolves only against the two known repos.
            known = {r.rsplit("/", 1)[-1]: r for r in (code_repo, data_repo) if r}
            repo = known.get(prefix, prefix)
        refs.add((repo, int(m.group("num"))))
    return refs


def extract_refs(text: str, *, code_repo: str, data_repo: str = "") -> set[Ref]:
    """The refs that decide whether the record's work is closed (see the module docstring)."""
    fm, header = _frontmatter_and_header(text)
    declared: set[Ref] = set()
    for match in [*_FM_KEY_RE.finditer(fm), *_ISSUE_LINE_RE.finditer(header)]:
        val = match.group(1).strip().strip("\"'")
        declared |= {(code_repo, int(val))} if val.isdigit() else _refs_in(
            val, code_repo, data_repo)
    return declared or _refs_in(header, code_repo, data_repo)


def run(
    mentions: Iterable[tuple[Path, str]],
    handoffs: Iterable[tuple[Path, str]],
    closed: Mapping[str, Collection[int]],
    *,
    code_repo: str,
    data_repo: str = "",
) -> Findings:
    """Flag open mentions and live handoffs whose every deciding ref is closed or merged.

    `closed` maps `owner/repo` to its closed issue / merged PR numbers. A ref into a repo that
    is not a key was not measured, so it is never read as closed.
    """
    findings = Findings()

    def _closed_refs(text: str) -> str:
        refs = extract_refs(text, code_repo=code_repo, data_repo=data_repo)
        if not refs or any(num not in closed.get(repo, ()) for repo, num in refs):
            return ""
        return ", ".join(
            f"#{num}" if repo == code_repo else f"{repo}#{num}" for repo, num in sorted(refs))

    for path, text in mentions:
        if refs := _closed_refs(text):
            advisor = path.parent.parent.name if path.parent.name == "open" else "<advisor>"
            findings.warn.append(
                f"open mention {path.name} cites only closed/merged {refs} — check that nothing "
                f"in it is still open; if so: `engine mention resolve --id {path.stem} "
                f"--by {advisor} --note \"<proof>\"`"
            )

    for path, text in handoffs:
        if refs := _closed_refs(text):
            findings.warn.append(
                f"live handoff {path.name} cites only closed/merged {refs} — check that nothing "
                f"in it is still open; if so: `engine lifecycle archive-handoff {path.name}`"
            )

    return findings

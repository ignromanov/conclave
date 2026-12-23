"""validate.py — per-type required/enum/line-cap frontmatter validator.

Severity tiers (spec §3 A5):
  WARN  — soft advisory, exit 0 (frontmatter ≥10 lines)
  ERROR — hard failure, exit 1 (missing required fields, bad enum, ≥20 lines)

Consumers call validate_file(path) -> list[Finding].
validate_tree(root) walks agent-memory/ + ops/ and aggregates all findings.
`briefings/` is excluded from validation (compiled output per spec §4).
"""
from __future__ import annotations

import enum
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from briefing.frontmatter_io import read
from briefing.schema import PAGE_LOCATIONS, PAGE_TYPES

# Frontmatter line thresholds (spec §3 A5, research R6b).
_WARN_AT = 10
_ERROR_AT = 20
# The engine's own templates reach these lengths: a mention carries 10–14 fields (created/resolved
# metadata, refs, notes), a session 11 and a decision 10 before any optional one.
_TYPE_WARN_AT: dict[str, int] = {"mention": 16, "session": 14, "decision": 14}


class Severity(enum.Enum):
    WARN = "WARN"
    ERROR = "ERROR"


@dataclass(frozen=True)
class Finding:
    path: Path
    severity: Severity
    message: str

    def __str__(self) -> str:
        return f"{self.severity.value}: {self.path}: {self.message}"


def _count_frontmatter_lines(path: Path) -> int:
    """Count lines between the opening and closing --- delimiters."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return 0
    count = 0
    for line in lines[1:]:
        if line.strip() == "---":
            break
        count += 1
    return count


def validate_file(path: Path) -> list[Finding]:
    """Validate frontmatter of a single markdown file.

    Returns a list of Finding objects (may be empty for a clean file).
    """
    findings: list[Finding] = []

    try:
        meta, _ = read(path)
    except Exception as exc:
        # A record whose YAML does not parse is the one finding this validator must never
        # miss, and until now it was the one it could not survive: the exception came
        # straight out of `read` and took the whole walk down with it. Run against the
        # live instance on 2026-09-15 that happened on the 25th file, so every record
        # after it went unexamined and the validator reported nothing at all.
        #
        # Same ruling as 2026-09-15 for the cadence check: one author's malformed file is
        # that file's finding, not an outage for the corpus. Reported as ERROR with the
        # parser's own words, because "does not parse" without the reason sends a reader
        # to open a file and guess.
        return [Finding(
            path=path,
            severity=Severity.ERROR,
            message=f"frontmatter does not parse: {type(exc).__name__}: "
                    f"{str(exc).splitlines()[0] if str(exc) else exc!r}",
        )]

    if not meta:
        # No frontmatter — not an error for arbitrary markdown files, but we
        # cannot validate type. Skip silently (the validator is opt-in per tree walk).
        return findings

    # --- line-cap check (before type validation so it always runs) ---
    fm_lines = _count_frontmatter_lines(path)
    page_type = meta.get("type")
    warn_at = _TYPE_WARN_AT.get(str(page_type or ""), _WARN_AT)
    if fm_lines >= _ERROR_AT:
        findings.append(Finding(
            path=path,
            severity=Severity.ERROR,
            message=f"frontmatter is {fm_lines} lines (hard cap: {_ERROR_AT})",
        ))
    elif fm_lines >= warn_at:
        findings.append(Finding(
            path=path,
            severity=Severity.WARN,
            message=f"frontmatter is {fm_lines} lines (soft cap: {warn_at})",
        ))

    # --- type field check ---
    if not page_type:
        findings.append(Finding(
            path=path,
            severity=Severity.ERROR,
            message="missing required field: type",
        ))
        return findings

    model_cls = PAGE_TYPES.get(str(page_type))
    if model_cls is None:
        findings.append(Finding(
            path=path,
            severity=Severity.ERROR,
            message=f"unknown type: '{page_type}' (not in PAGE_TYPES registry)",
        ))
        return findings

    # --- pydantic schema validation ---
    try:
        # Handoff uses `from` as alias for `from_`; pass by_alias=False so
        # the raw frontmatter dict (which uses `from`) is accepted.
        model_cls.model_validate(meta)
    except ValidationError as exc:
        for error in exc.errors():
            loc = ".".join(str(part) for part in error["loc"])
            where = f" at '{loc}'" if loc else ""  # a whole-record rule names no field
            findings.append(Finding(
                path=path,
                severity=Severity.ERROR,
                message=f"validation error{where}: {error['msg']}",
            ))

    return findings


def validate_tree(root: Path) -> list[Finding]:
    """Validate every record in the locations the schema actually claims.

    Scoped to `PAGE_LOCATIONS` rather than walking `agent-memory/` + `ops/` whole. The
    wide walk is what made this validator unusable: it reached 908 files on this instance
    while the registry claims 581, so 327 records were judged at ERROR severity against a
    schema that never named them — a spec's research note, a plan, a product analysis,
    every one reported as "missing required field: type". A report that is 56% about
    files outside its own contract is not a stricter report, it is an unreadable one.

    Deriving the scope from the registry also means a type cannot be enforced in a place
    the contract does not name, nor claimed in the contract and then never looked at.

    A declared location that does not exist is skipped in silence HERE, deliberately: on
    a fresh instance every one of them is absent and that is correct, and this function
    cannot tell a young corpus from a stale contract. That distinction needs an instance
    to look at, so it belongs to the caller that has one, not to this walk.

    Excludes briefings/ (compiled output) per spec §4 / research R6d — now structurally,
    since no location names it, with the explicit guard kept below as the second lock.
    """
    findings: list[Finding] = []
    seen: set[Path] = set()
    scan_dirs = [root / rel
                 for locations in PAGE_LOCATIONS.values()
                 for rel in locations]

    specs_dir = root / "ops/specs"
    for scan_dir in scan_dirs:
        if not scan_dir.is_dir():
            continue
        for md_file in sorted(scan_dir.rglob("*.md")):
            # Skip compiled briefings — they have no frontmatter schema.
            if "briefings" in md_file.parts:
                continue
            # Inside ops/specs/<NNN-slug>/, only spec.md (or files declaring a registered
            # PAGE_TYPES `type`) are claimed; plans, designs, and research notes are not specs.
            if scan_dir == specs_dir and md_file.parent != scan_dir and md_file.name != "spec.md":
                try:
                    meta, _ = read(md_file)
                except Exception:
                    meta = {}
                if str(meta.get("type", "")) not in PAGE_TYPES:
                    continue
            # Two types may share a tree (`decision` names two locations); a record must
            # not be reported twice because the scope listed its directory twice.
            if md_file in seen:
                continue
            seen.add(md_file)
            findings.extend(validate_file(md_file))

    return findings

"""Which project files the harness loads into every session, and how big they are.

The rotation slice of spec 110 (GH#369, GH#191): a size ceiling is only meaningful against the
set that actually costs context, so this module reproduces the harness's load rules rather than
trusting a hand-kept list. Reads files; prints nothing.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

#: Claude Code memory docs: "a maximum depth of four hops".
MAX_IMPORT_DEPTH = 4
ENTRY_POINTS = ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md")

_FENCE = re.compile(r"^```.*?^```[^\n]*$", re.S | re.M)
_INLINE = re.compile(r"`[^`\n]*`")
_IMPORT = re.compile(r"(?:^|(?<=\s))@([^\s`]+)")
#: What pathlib raises on text that is not a usable path: an unknown `~user` or a symlink loop
#: (RuntimeError), a NUL byte (ValueError), a name too long or a dangling link (OSError).
_NOT_A_PATH = (OSError, RuntimeError, ValueError)


@dataclass(frozen=True)
class Loaded:
    path: Path  # resolved, for identity
    rel: str    # as reached from the project root, symlinks preserved, for display and config
    size: int   # bytes
    via: str    # "entry", "rule", or "@import from <rel>"


def imports_in(text: str) -> list[str]:
    """Candidate import targets. Code is stripped first: an `@` in a fence is an example."""
    return _IMPORT.findall(_INLINE.sub("", _FENCE.sub("", text)))


def has_paths_frontmatter(text: str) -> bool:
    if not text.startswith("---\n"):
        return False
    end = text.find("\n---", 4)
    return end != -1 and any(ln.startswith("paths:") for ln in text[4:end].splitlines())


def _rule_files(rules: Path) -> list[Path]:
    """Every `.md` under `rules`, through symlinked directories too (`rglob` skips those)."""
    walked: set[Path] = set()
    out: list[Path] = []
    for here, dirs, files in os.walk(rules, followlinks=True):
        real = Path(os.path.realpath(here))
        if real in walked:
            dirs.clear()  # a link back up the tree
            continue
        walked.add(real)
        out += [Path(here) / name for name in files if name.endswith(".md")]
    return sorted(out)


def autoload_set(project_root: Path) -> list[Loaded]:
    seen: set[Path] = set()
    out: list[Loaded] = []

    def visit(p: Path, via: str, depth: int) -> None:
        try:
            real = p.resolve()
            # A name that is not a file is not an import: `@vera-cto` in prose is just a name.
            if real in seen or not real.is_file():
                return
            data = real.read_bytes()
        except _NOT_A_PATH:
            return
        seen.add(real)
        rel = os.path.relpath(p, project_root)
        out.append(Loaded(real, rel, len(data), via))
        if depth >= MAX_IMPORT_DEPTH:
            return
        for target in imports_in(data.decode("utf-8", errors="replace")):
            try:
                tp = Path(target).expanduser()
            except _NOT_A_PATH:
                continue
            visit(tp if tp.is_absolute() else p.parent / tp, f"@import from {rel}", depth + 1)

    for entry in ENTRY_POINTS:
        visit(project_root / entry, "entry", 0)
    for rule in _rule_files(project_root / ".claude" / "rules"):
        try:
            scoped = has_paths_frontmatter(rule.read_text(encoding="utf-8", errors="replace"))
        except _NOT_A_PATH:
            continue
        if not scoped:
            visit(rule, "rule", 0)
    return out


@dataclass(frozen=True)
class Breach:
    rel: str
    size: int | None  # None when the file is not in the loaded set at all
    ceiling: int
    kind: Literal["over", "not-loaded"]


def parse_ceilings(raw: dict[str, str]) -> tuple[dict[str, int], list[str]]:
    """Split declared ceilings into valid byte counts and one error per bad key (GH#292)."""
    ok: dict[str, int] = {}
    errors: list[str] = []
    for rel, value in sorted(raw.items()):
        try:
            n = int(value)
        except ValueError:
            n = 0
        if n <= 0:
            errors.append(f"ceiling for {rel} is {value!r}, not a positive byte count — ignored")
        else:
            ok[rel] = n
    return ok, errors


def check_ceilings(
    loaded: list[Loaded], project_root: Path, ceilings: dict[str, int]
) -> list[Breach]:
    """Breaches of `ceilings`; a ceiling naming a file no session loads is one too."""
    by_real = {f.path: f for f in loaded}
    out: list[Breach] = []
    for rel, ceiling in sorted(ceilings.items()):
        try:
            real: Path | None = (project_root / rel).resolve()
        except _NOT_A_PATH:
            real = None
        hit = by_real.get(real) if real is not None else None
        if hit is None:
            out.append(Breach(rel, None, ceiling, "not-loaded"))
        elif hit.size > ceiling:
            out.append(Breach(rel, hit.size, ceiling, "over"))
    return out

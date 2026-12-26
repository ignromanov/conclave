"""test_gates.py — engine structural gates, ported from shell (Wave 4 Step 3, spec 099).

Ports the four gate scripts formerly at engine/scripts/tests/*.sh (retired by this commit) plus
grep-gate.bats' single assertion. Each pytest function preserves the DETECTION LOGIC of its shell
original exactly — same scan dirs, `--include` set, exclusions, and patterns — only the runner
changed (bash/grep -> pathlib/re).

Also adds test_enginelib_is_io_free (099 deferred-minor (a)): an AST-aware replacement for the
naive `print(|argparse|sys.exit` grep, which used to trip on docstrings describing the I/O-free
contract (e.g. enginelib/mention.py's own module docstring). enginelib/ is the I/O-free core;
engine/cmd/* and engine/__main__.py are the CLI adapters that legitimately own
stdout/argparse/sys.exit and are out of scope for this gate.
"""

from __future__ import annotations

import ast
import configparser
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

# tests/ -> scripts/ -> engine/ (same derivation as grep-gate.sh's ROOT default).
ENGINE_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS_ROOT = pathlib.Path(__file__).resolve().parents[1]
REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]

# ---------------------------------------------------------------------------
# Shared scan helpers — grep-gate.sh / code-data-gate.sh both scan
# <engine_root>/{contracts,scripts,skills} over *.sh,*.py,*.md, excluding /_mirror/ and
# /tests/ paths; grep-gate additionally excludes roster.yml|roster.yaml.
# ---------------------------------------------------------------------------
_SCAN_DIRS = ("contracts", "scripts", "skills")
_SCAN_EXTS = (".sh", ".py", ".md")
_EXCLUDE_PATH_RE = re.compile(r"/_mirror/|/tests/")
_EXCLUDE_ROSTER_RE = re.compile(r"roster\.ya?ml$")


def _scan_files(*, exclude_roster: bool = False):
    for sub in _SCAN_DIRS:
        base = ENGINE_ROOT / sub
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in _SCAN_EXTS:
                continue
            if _EXCLUDE_PATH_RE.search(str(path)):
                continue
            if exclude_roster and _EXCLUDE_ROSTER_RE.search(str(path)):
                continue
            yield path


def _grep_hits(
    pattern: re.Pattern[str], *, exclude_roster: bool = False
) -> tuple[list[str], int]:
    """Line-level hits for `pattern` across the scanned files, as file:line:content.

    Also returns the count of files actually scanned, so callers can assert it's
    non-zero — a gate that silently scans 0 files (e.g. because its target dir was
    moved/renamed) must fail loudly instead of vacuously passing (099 review, W4.2).
    """
    hits = []
    scanned = 0
    for path in _scan_files(exclude_roster=exclude_roster):
        scanned += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                hits.append(f"{path.relative_to(ENGINE_ROOT)}:{lineno}:{line.strip()}")
    return hits, scanned


# ---------------------------------------------------------------------------
# 1. grep-gate.sh + grep-gate.bats — no VoidPay instance literals survive in engine source.
# ---------------------------------------------------------------------------
# Case-sensitive on purpose (audit 2026-06-17 R1): matches lowercase `voidpay` and camelCase
# `VoidPay` (branding) but NOT all-caps `VOIDPAY_AI_ROOT` — the retired env alias, which
# survives in the engine only as the name the guard in enginelib/paths.py refuses.
_GREP_GATE_PATTERN = re.compile(
    r"voidpay|VoidPay|ignromanov|/Users/ignat/code/voidpay|/Users/ignat/code/vl|vl/wiki"
)


def test_grep_gate_no_instance_literals():
    hits, scanned = _grep_hits(_GREP_GATE_PATTERN, exclude_roster=True)
    assert scanned > 0, "grep-gate scanned 0 files — target dirs moved/renamed?"
    assert not hits, "grep-gate FAIL — instance literals survive in engine files:\n" + "\n".join(
        hits
    )


# ---------------------------------------------------------------------------
# 1b. Publication gate (#83) — no operator-absolute path survives on the PUBLIC surface.
# ---------------------------------------------------------------------------
# grep-gate (above) is anchored at <engine_root> and therefore never sees the repo-root prose,
# the plugin manifest, or the top-level agents/commands/skills/hooks trees — all of which ship
# public per spec 103 §3.1. An absolute `/Users/<operator>/...` literal is machine-specific and
# discloses the operator's home layout; it must not survive publication anywhere in that set.
#
# Deliberately narrower than grep-gate's pattern: instance *branding* ("voidpay") is legitimate
# prose in the public docs (the dogfooding origin) and is #71's problem, not this gate's.
_PUBLIC_SURFACE_DIRS = (
    ".claude-plugin",
    "agents",
    "commands",
    "docs/architecture",
    "engine",
    "hooks",
    "skills",
)
_PUBLIC_SURFACE_FILES = ("CLAUDE.md", "README.md", "VISION.md", "constitution.md")
_PUBLIC_SURFACE_EXTS = _SCAN_EXTS + (".json", ".yaml", ".yml")
_ABS_HOME_RE = re.compile(r"/Users/[A-Za-z0-9._-]+/")
# Vendored trees carry other machines' absolute paths (`/Users/runner/…` in wheel SBOMs) and are
# never published. The pre-existing gates share _scan_files() and do not exclude these; they pass
# only because their patterns happen not to match vendored content.
_VENDOR_PATH_RE = re.compile(r"/\.venv/|/node_modules/|/__pycache__/|/\.git/")


def _public_surface_files():
    for name in _PUBLIC_SURFACE_FILES:
        path = REPO_ROOT / name
        if path.is_file():
            yield path
    for sub in _PUBLIC_SURFACE_DIRS:
        base = REPO_ROOT / sub
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in _PUBLIC_SURFACE_EXTS:
                continue
            if _EXCLUDE_PATH_RE.search(str(path)) or _VENDOR_PATH_RE.search(str(path)):
                continue
            yield path


def test_publication_gate_no_operator_abs_paths():
    hits = []
    scanned = 0
    for path in _public_surface_files():
        scanned += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if _ABS_HOME_RE.search(line):
                hits.append(f"{path.relative_to(REPO_ROOT)}:{lineno}:{line.strip()}")
    assert scanned > 0, "publication gate scanned 0 files — public surface moved/renamed?"
    assert not hits, (
        "publication gate FAIL — operator-absolute paths would ship public:\n" + "\n".join(hits)
    )


# ---------------------------------------------------------------------------
# 1b-fixtures (B8, spec 103) — public test *data* fixtures carry no operator-absolute path.
# ---------------------------------------------------------------------------
# The publication gate above skips /tests/ (_EXCLUDE_PATH_RE) — necessary, because the gate and
# decouple detectors (test_gates.py, test_decouple_gate.py) legitimately embed the operator's
# absolute voidpay path as a *search string*. But engine/scripts/tests/ ships PUBLIC per
# spec 103 §3.1, and its fixtures (data, not detector code) must be leak-free — they were scanned
# by nothing, so operator-home paths reached the public include-list while the publication gate
# stayed green (spec 103 §5 B8). This gate scans only tests/fixtures/, never the .py detectors.
_FIXTURES_ROOT = SCRIPTS_ROOT / "tests" / "fixtures"


def test_fixtures_no_operator_abs_paths():
    hits = []
    scanned = 0
    for path in sorted(_FIXTURES_ROOT.rglob("*")):
        if not path.is_file() or _VENDOR_PATH_RE.search(str(path)):
            continue
        scanned += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if _ABS_HOME_RE.search(line):
                hits.append(f"{path.relative_to(SCRIPTS_ROOT)}:{lineno}:{line.strip()}")
    assert scanned > 0, "fixtures gate scanned 0 files — tests/fixtures/ moved/renamed?"
    assert not hits, (
        "fixtures gate FAIL — operator-absolute paths in public test fixtures:\n" + "\n".join(hits)
    )


# ---------------------------------------------------------------------------
# 1d-placement (spec 103 §1) — working documents are DATA, and the tree enforces it.
# ---------------------------------------------------------------------------
# Specs, plans, research, audits — working documents: private by audience, owned by the instance,
# not shipped (spec 103 §4). They live in DATA (`.conclave/ops/`). CODE's `docs/` holds exactly one
# thing: *descriptive* architecture, which is shipped canon.
#
# Prose alone cannot hold this line: `superpowers:writing-plans` hardcodes a save path of
# `docs/superpowers/plans/`, and an agent following that skill will recreate the tree without ever
# reading a rule that forbids it. So the rule is a gate — a stray working doc in CODE fails the
# suite, which is the one instruction an agent cannot skim past.
#
# Allow-list, not deny-list: a deny-list only catches the trees we already know about, and the
# failure mode here is a *new* name (`docs/plans/`, `docs/design/`) nobody thought to forbid.
_DOCS_ALLOWED = {"architecture"}


def test_working_docs_not_in_code():
    docs = REPO_ROOT / "docs"
    assert docs.is_dir(), "docs/ absent — the placement gate has nothing to check"
    strays = sorted(
        p.name for p in docs.iterdir()
        if not p.name.startswith(".") and p.name not in _DOCS_ALLOWED
    )
    assert not strays, (
        "placement gate FAIL — working documents in the CODE repo: docs/"
        + ", docs/".join(strays)
        + "\nWorking docs are DATA. Specs and plans: .conclave/ops/specs/<NNN-slug>/{spec,plan}.md"
        + "\nCODE's docs/ ships descriptive architecture only."
    )


# ---------------------------------------------------------------------------
# 1c. Publication gate (#83) — machine-local wiring must be gitignored, never committable.
# ---------------------------------------------------------------------------
# `.claude/settings.json` holds resolved absolute machine paths and is regenerated per-machine by
# `/conclave:init` (spec 103 §3.3). Asked of git rather than grepped out of `.gitignore`, so the
# assertion tracks the behaviour a `git add -A` would actually get (#87).
_MACHINE_LOCAL_WIRING = (".claude/settings.json", ".claude/settings.local.json")


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, check=False
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="git not on PATH")
def test_machine_local_settings_are_gitignored():
    if _git("rev-parse", "--is-inside-work-tree").returncode != 0:
        pytest.skip("not a git work tree")
    offenders = []
    wiring = _MACHINE_LOCAL_WIRING
    if (REPO_ROOT / ".claude").is_symlink():
        # A cloud session links the directory; git refuses paths behind a link and stages the link.
        wiring = (".claude",)
    for rel in wiring:
        if _git("check-ignore", "-q", "--", rel).returncode != 0:
            offenders.append(f"{rel} — not gitignored (a `git add -A` would stage it)")
        if _git("ls-files", "--error-unmatch", "--", rel).returncode == 0:
            offenders.append(f"{rel} — already tracked; gitignore alone will not untrack it")
    assert not offenders, "publication gate FAIL — machine-local wiring is committable:\n" + "\n".join(
        offenders
    )


# ---------------------------------------------------------------------------
# 1c-handles (#194) — the public tree names no private repo and no stable API handle.
# ---------------------------------------------------------------------------
# The three gates above each miss this class, and each misses it somewhere different:
# grep-gate's pattern matches the private slug but is anchored at <engine_root> and skips
# /tests/; the publication gate reaches docs/architecture and engine/ but looks only for
# `/Users/<x>/` paths; the fixtures gate reads tests/fixtures/ and nothing else. So all three
# stayed green over `docs/architecture/lifecycle.md` and
# `engine/scripts/tests/enginelib/test_gh.py`, which between them shipped a private repo's slug
# and a GitHub project board node id into a public repository.
#
# The defect was the *perimeter*, so this gate has none: it asks git for the tracked set, which
# is exactly "what is published". Curated directory lists are what let the other three drift
# apart, and each drifted in a direction nobody chose.
#
# Both detectors are keyed on what is sensitive, not on branding. Instance branding is
# legitimate public prose — the dogfooding origin is named as such in README — and is #71's
# problem, not this gate's. What is not legitimate is a *slug*: `<owner>/<repo>` asserts that a
# repository exists under a known owner, and for a private one that is a disclosure however
# public the two halves are separately.
#
# Neither pattern matches its own source text — after the owner's `/` and after `PVT_kw` the
# next character here is `(` and `[`, and neither is in the class that follows. That is why this
# gate needs no self-allowlist, and a self-allowlisting gate is one that cannot see its own file.
_PUBLIC_REPOS = frozenset({"conclave", "llm-obsidian-wiki"})
_OWNER_SLUG_RE = re.compile(r"ignromanov/([A-Za-z0-9._-]+)")
_PROJECT_NODE_ID_RE = re.compile(r"PVT_kw[A-Za-z0-9_-]{8,}")


def _tracked_text_files():
    """Every file git tracks — which is the definition of what this repo publishes."""
    r = _git("ls-files", "-z")
    if r.returncode != 0:
        pytest.skip("not a git work tree — the tracked set is undefined")
    for rel in r.stdout.split("\0"):
        if not rel:
            continue
        path = REPO_ROOT / rel
        if not path.is_file():
            continue  # tracked, but deleted in the working tree
        yield rel, path


def _private_handle_hits() -> tuple[list[str], int]:
    hits = []
    scanned = 0
    for rel, path in _tracked_text_files():
        scanned += 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for m in _OWNER_SLUG_RE.finditer(line):
                if m.group(1) not in _PUBLIC_REPOS:
                    hits.append(f"{rel}:{lineno}: repo slug `{m.group(0)}` is not a public repo")
            for m in _PROJECT_NODE_ID_RE.finditer(line):
                hits.append(f"{rel}:{lineno}: project board node id `{m.group(0)}`")
    return hits, scanned


@pytest.mark.skipif(shutil.which("git") is None, reason="git not on PATH")
def test_public_tree_carries_no_private_handles():
    hits, scanned = _private_handle_hits()
    assert scanned > 0, "handles gate scanned 0 files — is this a git checkout?"
    assert not hits, (
        "handles gate FAIL — the public tree discloses private handles:\n  "
        + "\n  ".join(hits)
        + "\nUse a placeholder resolved from roster.yaml. A genuinely public repo belongs in"
        + " _PUBLIC_REPOS; nothing else should be suppressed."
    )


# ---------------------------------------------------------------------------
# 1d. Instance-data gate (spec 103 §4) — DATA must never be tracked in CODE.
# ---------------------------------------------------------------------------
# Hired advisors, proof-instances and the instance's own identity doc are DATA per the
# instance contract §4 — they were tracked in CODE until W3, which was a contract violation
# the tree could not detect. Asked of `git ls-files` rather than of `.gitignore`, because
# gitignore does not untrack what is already in the index: the two disagree exactly when it
# matters.
_INSTANCE_DATA_PATHS = (".claude", "instances", "project-context.md")


@pytest.mark.skipif(shutil.which("git") is None, reason="git not on PATH")
def test_instance_data_not_tracked_in_code():
    if _git("rev-parse", "--is-inside-work-tree").returncode != 0:
        pytest.skip("not a git work tree")
    tracked = [
        line
        for rel in _INSTANCE_DATA_PATHS
        for line in _git("ls-files", "--", rel).stdout.splitlines()
        if line
    ]
    assert not tracked, (
        "instance-data gate FAIL — DATA is tracked in the CODE repo:\n  "
        + "\n  ".join(tracked)
        + "\nHired advisors live in .conclave/.claude/; .claude/{agents,skills} hold symlinks."
    )


# ---------------------------------------------------------------------------
# 1e. Suite-coverage gate (GH#99) — no test file may be orphaned from the suite.
# ---------------------------------------------------------------------------
# 124 feedback tests sat green-but-unreachable for weeks: `pytest engine/scripts/tests`
# (explicit arg) overrides `testpaths`, and the bare root run had no config at all, so
# neither invocation ever collected engine/scripts/feedback/tests. The fix is a single
# repo-root pytest.ini whose `testpaths` names every suite; this gate makes the failure
# mode structural — a test_*.py outside the declared testpaths fails the suite instead
# of silently never running.
_PRUNE_DIR_NAMES = {
    ".venv", "venv", "node_modules", "__pycache__", "worktrees", "build", "dist",
}


def _repo_test_files():
    def walk(base: pathlib.Path):
        for entry in sorted(base.iterdir()):
            name = entry.name
            if entry.is_dir():
                if name.startswith(".") or name in _PRUNE_DIR_NAMES:
                    continue
                yield from walk(entry)
            elif entry.is_file() and name.startswith("test_") and name.endswith(".py"):
                yield entry

    yield from walk(REPO_ROOT)


def test_all_test_files_inside_declared_testpaths():
    ini = REPO_ROOT / "pytest.ini"
    assert ini.is_file(), (
        "suite-coverage gate FAIL — repo-root pytest.ini missing; without it the bare "
        "`pytest` run has no testpaths/pythonpath and the suite fractures (GH#99)"
    )
    parser = configparser.ConfigParser()
    parser.read(ini, encoding="utf-8")
    declared = parser.get("pytest", "testpaths", fallback="").split()
    assert declared, "suite-coverage gate FAIL — pytest.ini declares no testpaths"
    roots = [REPO_ROOT / p for p in declared]
    orphans = [
        str(f.relative_to(REPO_ROOT))
        for f in _repo_test_files()
        if not any(f.is_relative_to(r) for r in roots)
    ]
    assert not orphans, (
        "suite-coverage gate FAIL — test files outside declared testpaths "
        "(they run in NO suite):\n  "
        + "\n  ".join(orphans)
        + "\nAdd their suite dir to pytest.ini testpaths."
    )


def test_skip_reasons_are_reported(tmp_path):
    """A test that declines to run must say so under this repo's own pytest config.

    The configured `-q` suppresses the skip list AND the `N passed, M skipped` trailer,
    so a gate that skips itself reads as green in every local run. That is not
    hypothetical: the ruff gate skipped for a whole session, an I001 rode into a commit,
    and only CI — which passes `-rs` explicitly — caught it (#56B, GH#45).

    Assert the effect, not the flag: run pytest against `pytest.ini` and require a skip
    reason to survive. A config-string assertion would pass on any flag spelled `-rs`
    even if some later addopt swallowed it again.
    """
    probe = tmp_path / "test_skip_probe.py"
    probe.write_text(
        "import pytest\n\n\ndef test_probe():\n    pytest.skip('CONCLAVE-SKIP-SENTINEL')\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-c", str(REPO_ROOT / "pytest.ini"), str(probe)],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert "CONCLAVE-SKIP-SENTINEL" in result.stdout, (
        "skip-visibility gate FAIL — a skipped test's reason does not survive the "
        "configured addopts, so a self-disarming gate is indistinguishable from a "
        "passing one. Add `-rs` to pytest.ini addopts (#56B, GH#45).\n"
        f"{result.stdout}{result.stderr}"
    )


# ---------------------------------------------------------------------------
# 2. import-check.sh (a) — dangling @import targets in skills/**/SKILL.md.
# ---------------------------------------------------------------------------
_IMPORT_RE = re.compile(r"^@([./A-Za-z0-9_-]+)")


def test_import_check_no_dangling_imports():
    dangling = []
    skills_dir = ENGINE_ROOT / "skills"
    # NOTE: don't assert SKILL.md count > 0 — engine/skills/ legitimately holds few/no
    # SKILL.md in the conclave engine repo itself (advisor rosters are hired per-instance;
    # post-098 the forge/exec.scout-research dirs here are legacy script mirrors, not SKILL.md
    # homes). The invariant to protect is that the gate targets a real directory.
    assert skills_dir.is_dir(), "import-check target skills/ dir missing — moved/renamed?"
    skill_mds = sorted(skills_dir.rglob("SKILL.md"))
    for skill_md in skill_mds:
        skill_dir = skill_md.parent
        text = skill_md.read_text(encoding="utf-8", errors="ignore")
        for line in text.splitlines():
            m = _IMPORT_RE.match(line)
            if not m:
                continue
            target = skill_dir / m.group(1)
            if not target.is_file():
                dangling.append(f"{skill_md.relative_to(ENGINE_ROOT)} -> @{m.group(1)}")
    assert not dangling, "import-check FAIL — dangling @import targets:\n" + "\n".join(dangling)


# ---------------------------------------------------------------------------
# 3. import-check.sh (b) — broken 4-level relative walks (../../../..) in scripts/**/*.sh.
# ---------------------------------------------------------------------------
# These were calibrated for VoidPay's old .claude/skills/team.forge/scripts depth and overshoot
# the engine root post-lift. Near-vacuous post-099: the shell scripts that carried this risk are
# gone (this file retires the last four under scripts/) — kept to document the invariant in case
# a *.sh reappears under scripts/ (e.g. a future hook shim) with a stale deep relative walk.
_WALK_RE = re.compile(r"\.\./\.\./\.\./\.\.")


def test_import_check_no_broken_walks():
    walks = []
    scripts_dir = ENGINE_ROOT / "scripts"
    # NOTE: don't assert file-count > 0 here — scripts/**/*.sh is legitimately near-empty
    # post-099 (all shell ported to Python). The invariant to protect is that the gate is
    # still pointed at a real location, not that the location currently has matching files.
    assert scripts_dir.is_dir(), "import-check target scripts/ dir missing — moved/renamed?"
    for path in sorted(scripts_dir.rglob("*.sh")):
        if "/tests/" in str(path):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if _WALK_RE.search(line):
                walks.append(f"{path.relative_to(ENGINE_ROOT)}:{lineno}:{line.strip()}")
    assert not walks, (
        "import-check FAIL — broken 4-level relative walks (overshoot engine root):\n"
        + "\n".join(walks)
    )


# ---------------------------------------------------------------------------
# 4. code-data-gate.sh — no CODE resource (team.forge) read via the DATA .claude/ namespace.
# ---------------------------------------------------------------------------
_CODE_DATA_PATTERN = re.compile(
    r'\.claude/skills/team\.forge|"\.claude"\s*/\s*"skills"\s*/\s*"team\.forge"'
)


def test_code_data_gate_no_claude_namespace_reads():
    hits, scanned = _grep_hits(_CODE_DATA_PATTERN)
    assert scanned > 0, "code-data-gate scanned 0 files — target dirs moved/renamed?"
    assert not hits, (
        "code-data-gate FAIL — CODE resource (team.forge) read via DATA .claude/ namespace:\n"
        + "\n".join(hits)
    )


# ---------------------------------------------------------------------------
# 5. AST-aware I/O-free gate (099 deferred-minor (a)) — enginelib/ must not, at CODE level,
# call print(...)/sys.exit(...) or import/use argparse. Docstrings and comments are not code
# and must not trip it. engine/cmd/* and engine/__main__.py are out of scope (CLI adapters).
# ---------------------------------------------------------------------------
class _IOFreeVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.hits: list[tuple[int, str]] = []

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name) and func.id == "print":
            self.hits.append((node.lineno, "print(...) call"))
        elif (
            isinstance(func, ast.Attribute)
            and func.attr == "exit"
            and isinstance(func.value, ast.Name)
            and func.value.id == "sys"
        ):
            self.hits.append((node.lineno, "sys.exit(...) call"))
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if alias.name == "argparse":
                self.hits.append((node.lineno, "import argparse"))
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module == "argparse":
            self.hits.append((node.lineno, "from argparse import ..."))
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.value, ast.Name) and node.value.id == "argparse":
            self.hits.append((node.lineno, f"argparse.{node.attr} use"))
        self.generic_visit(node)


def test_enginelib_is_io_free():
    enginelib_dir = SCRIPTS_ROOT / "enginelib"
    hits = []
    py_files = sorted(enginelib_dir.rglob("*.py"))
    assert py_files, "enginelib/ io-free gate scanned 0 files — enginelib/ moved/renamed?"
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        visitor = _IOFreeVisitor()
        visitor.visit(tree)
        for lineno, what in visitor.hits:
            hits.append(f"{path.relative_to(ENGINE_ROOT)}:{lineno}: {what}")
    assert not hits, "enginelib/ has code-level print/argparse/sys.exit:\n" + "\n".join(hits)


# ---------------------------------------------------------------------------
# 9. Spin-out boundary (spec 091 acceptance §9) — the duty base ships to every consumer,
#    so nothing instance-specific may survive in it.
# ---------------------------------------------------------------------------
# grep-gate (§1) is anchored at <engine_root>/{contracts,scripts,skills} and therefore never
# sees skills/forge-operations/ at the REPO root, where the roster base lives. Hence a
# separate gate rather than a widened one — widening §1 would silently change what an
# existing gate covers.
#
# Honest limit: this cannot see the ids of advisors an instance hired, because those live in
# DATA (.conclave/) and the suite is hermetic against it by design (conftest clears
# CONCLAVE_AI_ROOT). What it does catch is the shape such a leak takes in CODE — instance
# branding, an operator's absolute home path, a concrete `conclave-<id>` agent home, or a
# reference into the DATA tree. A base file naming any of those is instance-specific by
# construction.
_ROSTER_BASE = REPO_ROOT / "skills" / "forge-operations" / "roster"

_INSTANCE_LEAK_PATTERNS = {
    # Reused, not re-enumerated: one owner for the branding/operator-path fact (§1).
    "instance-branding": _GREP_GATE_PATTERN,
    "operator-home-path": _ABS_HOME_RE,
    "concrete-agent-home": re.compile(r"conclave-[a-z0-9][a-z0-9-]*|team\.[a-z0-9][a-z0-9-]*"),
    "data-tree-reference": re.compile(r"\.conclave/|agent-memory/"),
}


def _roster_base_leaks(patterns: dict[str, re.Pattern[str]]) -> list[str]:
    """Instance-specific hits in the roster base. Extracted so the completeness assertions
    below can be exercised with a deliberately empty pattern set — a gate whose token list
    silently empties reports clean while checking nothing, which is the failure mode this
    repo has shipped four times."""
    assert patterns, "leak-pattern set is empty — the gate would check nothing"
    files = [p for p in sorted(_ROSTER_BASE.rglob("*"))
             if p.is_file() and "__pycache__" not in p.parts]
    assert files, f"{_ROSTER_BASE} holds no files — gate would pass vacuously"

    hits = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for name, pattern in patterns.items():
                if pattern.search(line):
                    hits.append(
                        f"{path.relative_to(REPO_ROOT)}:{lineno}: [{name}] {line.strip()}")
    return hits


def test_roster_base_is_domain_agnostic():
    assert _ROSTER_BASE.is_dir(), (
        f"{_ROSTER_BASE} is missing — the spin-out gate has nothing to check. Either the "
        f"roster base moved (update this gate) or spec 091 was reverted (delete it)."
    )
    hits = _roster_base_leaks(_INSTANCE_LEAK_PATTERNS)
    assert not hits, (
        "spin-out boundary FAIL (spec 091 acceptance 9) — instance-specific content in the "
        "engine-owned roster base:\n" + "\n".join(hits)
    )


def test_spin_out_gate_refuses_an_empty_pattern_set():
    """The completeness assertion, asserted. Without this, a future edit that derives the
    pattern set from something that comes back empty turns the gate into a no-op that
    still reports clean."""
    with pytest.raises(AssertionError, match="would check nothing"):
        _roster_base_leaks({})


# ---------------------------------------------------------------------------
# 9. Package-shadow gate — a regular package silently replaces a sibling module.
#
# `enginelib/roster/` was created beside `enginelib/roster.py`. Once the directory
# carries an `__init__.py`, `import enginelib.roster` resolves to the PACKAGE and every
# name the module exported is gone — no ImportError, no warning, just an API that stopped
# existing (#73).
#
# The distinction is load-bearing and was verified by running it, not recalled: a directory
# WITHOUT `__init__.py` is a PEP 420 namespace portion, and FileFinder still prefers the
# sibling `.py`. So a bare-directory check would condemn harmless leftovers (a stray
# `__pycache__` parent is exactly that) while a regular package is the only real shadow.
# ---------------------------------------------------------------------------
_PKG_SCAN_ROOT = SCRIPTS_ROOT
_PKG_SCAN_SKIP = {"__pycache__", "node_modules", "build", "dist", ".venv", "worktrees"}


def _shadowing_packages(root: pathlib.Path) -> list[str]:
    """Regular packages that shadow a sibling module, as 'dir/ shadows dir.py' strings.

    The skip set is matched against the path RELATIVE to root. Matching absolute parts
    disables the gate wholesale the moment the checkout sits under a directory that
    happens to be named in the set — this file was first written that way, and inside
    `worktrees/<branch>/` it reported clean against a deliberately planted shadow.
    """
    hits = []
    for init in root.rglob("__init__.py"):
        pkg = init.parent
        if pkg == root or _PKG_SCAN_SKIP & set(pkg.relative_to(root).parts):
            continue
        sibling = pkg.with_suffix(".py")
        if sibling.is_file():
            hits.append(f"{pkg.relative_to(root)}/ shadows {sibling.relative_to(root)}")
    return sorted(hits)


def test_no_regular_package_shadows_a_sibling_module():
    assert _PKG_SCAN_ROOT.is_dir(), f"{_PKG_SCAN_ROOT} missing — gate would pass vacuously"
    hits = _shadowing_packages(_PKG_SCAN_ROOT)
    assert not hits, (
        "package-shadow gate FAIL — a regular package takes import precedence over the "
        "module of the same name, deleting its API without an error (#73):\n  "
        + "\n  ".join(hits)
        + "\nRemove the directory, or merge the module into its __init__.py."
    )


def test_shadow_detector_separates_regular_from_namespace_package(tmp_path):
    """The detector, detected — and its one false-positive risk pinned.

    A gate that only ever runs against a clean tree proves nothing about whether it can
    fail. This builds both shapes and requires the regular package to be caught and the
    namespace portion to be ignored, so neither a blind gate nor an over-eager one
    survives.

    The root deliberately sits under a directory named in the skip set: the first version
    of this gate matched the skip set against absolute path parts, so every check inside
    `worktrees/<branch>/` was skipped and the gate passed against a planted shadow. A root
    in a neutral temp dir cannot reproduce that, which is why this one is not neutral.
    """
    root = tmp_path / "worktrees" / "some-branch"
    (root / "regdir").mkdir(parents=True)
    (root / "regdir" / "__init__.py").touch()
    (root / "regdir.py").touch()
    (root / "nsdir").mkdir()
    (root / "nsdir" / "__pycache__").mkdir()
    (root / "nsdir.py").touch()

    hits = _shadowing_packages(root)
    assert hits == ["regdir/ shadows regdir.py"], hits


# --- hot.md section producers (#149) ---------------------------------------
#
# enginelib/memory/hot.py declares its sections in _SECTION_MAP. A section that is
# declared but that no production code ever writes to renders its seed placeholder
# forever: "now" was declared on 2026-07-06 and had zero producers 47 days later,
# and nothing failed. append()'s own guard does not help — it validates that a
# section name is *known*, an assertion equally true whether or not anyone passes it.
#
# AST, not grep: the section names appear in this gate's own comments, in hot.py's
# docstrings and in the CLI's --section help string, none of which write anything.

_HOT_MODULE = SCRIPTS_ROOT / "enginelib" / "memory" / "hot.py"
# append() only. remove() deliberately does NOT count: a section that is only ever
# subtracted from is still a section nothing ever puts content into. The first draft
# of this gate accepted both, and a mutation that deleted Now's append still passed
# because Now's remove remained — green while the defect was reinstated.
_PRODUCER_METHODS = frozenset({"append"})


def _declared_hot_sections(hot_module: pathlib.Path) -> set[str]:
    """Section keys from hot.py's _SECTION_MAP literal."""
    tree = ast.parse(hot_module.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if "_SECTION_MAP" not in targets or not isinstance(node.value, ast.Dict):
            continue
        return {
            k.value for k in node.value.keys
            if isinstance(k, ast.Constant) and isinstance(k.value, str)
        }
    raise AssertionError(f"_SECTION_MAP dict literal not found in {hot_module}")


def _hot_aliases(tree: ast.AST) -> set[str]:
    """Local names bound to enginelib.memory.hot in one module.

    Resolved rather than assumed: `from enginelib.memory import hot as _hot` was the
    real spelling in session_init.py, and a gate hardcoded to the name `hot` reports
    a clean tree whether or not a producer exists — false-clean, the failure mode
    this whole gate is here to prevent.
    """
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "enginelib.memory":
            names |= {a.asname or a.name for a in node.names if a.name == "hot"}
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "enginelib.memory.hot" and a.asname:
                    names.add(a.asname)
    return names


def _hot_sections_with_producers(scripts_root: pathlib.Path) -> set[str]:
    """Section names passed as a literal first arg to hot.append/hot.remove.

    Production code only: tests are excluded, because a section written solely by
    its own test is exactly the dead branch this gate exists to catch.
    """
    written: set[str] = set()
    for path in sorted(scripts_root.rglob("*.py")):
        parts = path.relative_to(scripts_root).parts
        if "tests" in parts or "__pycache__" in parts or path == _HOT_MODULE:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):  # pragma: no cover - defensive
            continue
        aliases = _hot_aliases(tree)
        if not aliases:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr not in _PRODUCER_METHODS:
                continue
            if not isinstance(func.value, ast.Name) or func.value.id not in aliases:
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                written.add(first.value)
    return written


def test_every_declared_hot_section_has_a_producer():
    """A section nobody writes to is a placeholder that never goes away (#149)."""
    declared = _declared_hot_sections(_HOT_MODULE)
    written = _hot_sections_with_producers(SCRIPTS_ROOT)
    orphans = sorted(declared - written)

    assert not orphans, (
        "hot-section gate FAIL — declared in _SECTION_MAP but written by no production "
        f"call to hot.append()/hot.remove(): {orphans}\n"
        "Either give the section a producer, or drop it from _SECTION_MAP, _TEMPLATE "
        "and the `engine memory hot-append --section` help text."
    )


def test_hot_section_gate_catches_a_section_with_no_producer(tmp_path):
    """The detector, detected.

    A gate that has only ever run against a tree it passes on proves nothing about
    whether it can fail. This plants both shapes — one declared section written by a
    real call, one declared and written by nobody — and requires exactly the orphan
    back. The decoy matters as much as the orphan: a gate that reported both would be
    just as useless as one that reported neither.
    """
    (tmp_path / "enginelib" / "memory").mkdir(parents=True)
    (tmp_path / "enginelib" / "memory" / "hot.py").write_text(
        '_SECTION_MAP = {"written": "## Written", "orphan": "## Orphan"}\n',
        encoding="utf-8",
    )
    # Deliberately aliased: the gate must resolve the binding, not match on spelling.
    (tmp_path / "producer.py").write_text(
        'from enginelib.memory import hot as _hot\n'
        '_hot.append("written", "someone", "a line")\n'
        '# _hot.append("orphan", ...) — a comment is not a producer\n'
        '"""nor is a docstring mentioning orphan"""\n',
        encoding="utf-8",
    )
    # An unrelated object with the same method name must not register as a producer.
    (tmp_path / "decoy.py").write_text(
        'items = []\n'
        'items.append("orphan")\n',
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_orphan.py").write_text(
        'from enginelib.memory import hot\n'
        'hot.append("orphan", "someone", "a line")\n',
        encoding="utf-8",
    )

    declared = _declared_hot_sections(tmp_path / "enginelib" / "memory" / "hot.py")
    written = _hot_sections_with_producers(tmp_path)

    assert declared == {"written", "orphan"}
    assert written == {"written"}, "a test-only call must not count as a producer"
    assert sorted(declared - written) == ["orphan"]


# --- briefing scan sources (#182, spec 116) ---------------------------------
#
# #149 gates hot.md's _SECTION_MAP. This gates one layer over: a briefing SCAN whose
# source no producer writes. The two are the same defect at different addresses —
# `progress-summary.md` was read by two scans, written by nothing anywhere in the
# engine, and had never existed in this instance's DATA history. Both sections rendered
# `_(progress-summary.md missing)_` in every briefing from the root commit onward: 8
# placeholders across 4 of 4 advisors, and nothing ever failed.
#
# AST, not grep, for the same reason #149 gives: every filename here is also spelled in
# a docstring. `current_work.py` named `log.md` in its module docstring, its function
# docstring AND its code, while the producer wrote `state.md` — a grep gate is green on
# the prose alone.
#
# Two independent assertions, because the defect had two independent tells:
#   1. the source filename had no writer                    -> _scan_source_filenames
#   2. the ScanCtx field was the only one built by raw
#      concatenation instead of a paths.py resolver         -> the ScanCtx test below

_SCANS_DIR = SCRIPTS_ROOT / "briefing" / "scans"
_BRIEFING_MAIN = SCRIPTS_ROOT / "briefing" / "__main__.py"

# Calls that put bytes on disk. A module that names a file but never writes is a reader
# (enginelib/audit/specs_registry.py names REGISTRY.md and only audits it) — counting it
# as a producer is how REGISTRY.md would slip through for the wrong reason.
_WRITE_CALLS = frozenset({"write_text", "write_bytes", "snapshot_write", "writelines"})

# Sources with no engine writer BY DESIGN: the operator or an advisor authors them.
# The value is not a comment, it is the registration — it must name what creates the
# file. This is the escape hatch and it is deliberately narrow: `progress-summary.md`
# could never have used it, because in a Conclave instance nothing and nobody creates
# it (the VoidPay original was hand-written under a lifecycle this engine does not
# ship). An unregistered, unwritten source is the defect.
_OPERATOR_AUTHORED = {
    "REGISTRY.md": "authored by advisors; CLAUDE.md requires every spec listed the moment it exists",
    "plan.md": "authored by advisors beside their spec; CLAUDE.md 'plans go in DATA'",
}


_GLOB_METHODS = frozenset({"glob", "rglob"})


def _md_sources_in_path_exprs(tree: ast.AST) -> set[str]:
    """Every '*.md' filename a module names as a FILE it touches.

    Two shapes, because the codebase uses both and a gate that saw only one would
    under-credit a real producer — `enginelib/spec.py` reaches its files through
    ``glob("*/spec.md")`` and would look like a non-producer to a BinOp-only reader:

      1. path construction     ``x / "name.md"``
      2. glob patterns         ``x.glob("*/name.md")`` — final segment only, and only
                               when that segment carries no wildcard

    Deliberately NOT counted: a literal in a comparison. `interrupted.py` tests
    `md.name == "INDEX.md"` in order to SKIP that file; a filter is not a source, and a
    gate that flagged it would report the opposite of the truth.
    """
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            right = node.right
            if (
                isinstance(right, ast.Constant)
                and isinstance(right.value, str)
                and right.value.endswith(".md")
            ):
                found.add(right.value)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _GLOB_METHODS
            and node.args
        ):
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                tail = arg.value.rsplit("/", 1)[-1]
                if tail.endswith(".md") and "*" not in tail and "?" not in tail:
                    found.add(tail)
    return found


def _iter_production_modules(scripts_root: pathlib.Path):
    """Production .py files under scripts_root: no tests, no caches, no venvs."""
    for path in sorted(scripts_root.rglob("*.py")):
        parts = path.relative_to(scripts_root).parts
        if any(p in {"tests", "__pycache__", ".venv", "site-packages"} for p in parts):
            continue
        try:
            yield path, ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):  # pragma: no cover - defensive
            continue


def _ctx_field_sources(main_module: pathlib.Path) -> dict[str, str]:
    """Map ``ScanCtx`` field -> the '*.md' filename it is constructed from.

    Load-bearing, and it is the whole reason this gate is not vacuous. The scans that
    read `progress-summary.md` never spell it: they read `ctx.progress_path`, and the
    filename appears only here, in the constructor. A first version of this gate looked
    at `briefing/scans/*.py` alone, passed its synthetic meta-test, and then PASSED
    against the real defect restored from master — the mutation caught what the
    meta-test could not. A scan's source may be one indirection away, so the gate has
    to follow the field.
    """
    tree = ast.parse(main_module.read_text(encoding="utf-8"))
    mapping: dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not (isinstance(node.func, ast.Name) and node.func.id == "ScanCtx"):
            continue
        for kw in node.keywords:
            if kw.arg is None:
                continue
            names = _md_sources_in_path_exprs(ast.Module(body=[ast.Expr(kw.value)],
                                                         type_ignores=[]))
            if names:
                mapping[kw.arg] = sorted(names)[0]
    return mapping


def _scan_source_filenames(scans_dir: pathlib.Path,
                           ctx_sources: dict[str, str] | None = None) -> set[str]:
    """'*.md' sources the briefing scans read — directly, or via a ScanCtx field."""
    ctx_sources = ctx_sources or {}
    found: set[str] = set()
    for path in sorted(scans_dir.glob("*.py")):
        if path.name == "__init__.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found |= _md_sources_in_path_exprs(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ctx_sources:
                found.add(ctx_sources[node.attr])
    if not found:
        raise AssertionError(
            f"scan-source gate is vacuous: no '*.md' sources found in {scans_dir}"
        )
    return found


def _written_md_filenames(scripts_root: pathlib.Path, exclude_pkg: str) -> set[str]:
    """'*.md' filenames built into a path by a module that also writes.

    The write call need only be present in the same module — resolving which path a
    given write targets is undecidable in general, and this is the coarse direction:
    it over-credits a mixed module, never under-credits a real producer, so a FAIL is
    always a real orphan.
    """
    written: set[str] = set()
    for path, tree in _iter_production_modules(scripts_root):
        if path.relative_to(scripts_root).parts[0] == exclude_pkg:
            continue
        names = _md_sources_in_path_exprs(tree)
        if not names:
            continue
        writes = any(
            isinstance(n, ast.Call)
            and (
                (isinstance(n.func, ast.Attribute) and n.func.attr in _WRITE_CALLS)
                or (isinstance(n.func, ast.Name) and n.func.id in _WRITE_CALLS)
            )
            for n in ast.walk(tree)
        )
        if writes:
            written |= names
    return written


def test_every_briefing_scan_source_has_a_producer():
    """A scan reading a file nobody writes renders its placeholder forever (#182)."""
    sources = _scan_source_filenames(_SCANS_DIR, _ctx_field_sources(_BRIEFING_MAIN))
    written = _written_md_filenames(SCRIPTS_ROOT, exclude_pkg="briefing")
    orphans = sorted(sources - written - set(_OPERATOR_AUTHORED))

    assert not orphans, (
        "scan-source gate FAIL — read by a briefing scan, written by no production "
        f"code: {orphans}\n"
        "Either give the source a producer, drop the scan, or — only if a human or an "
        "advisor genuinely authors it — add it to _OPERATOR_AUTHORED naming what creates it."
    )


def test_every_scan_ctx_path_is_built_from_a_resolver():
    """ScanCtx path fields come from paths.py, never from raw concatenation (#182).

    The structural tell, and the cheapest one: of the nine ScanCtx fields,
    `progress_path=root / "progress-summary.md"` was the ONLY one assembled by
    concatenation rather than by calling a resolver. Every field with a producer had a
    helper that both sides shared; the field with no producer had no helper to share.
    The anomaly was visible in the constructor's shape before anyone read a scan.
    """
    tree = ast.parse(_BRIEFING_MAIN.read_text(encoding="utf-8"))
    offenders: list[str] = []
    found_ctor = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not (isinstance(node.func, ast.Name) and node.func.id == "ScanCtx"):
            continue
        found_ctor = True
        for kw in node.keywords:
            if isinstance(kw.value, ast.BinOp) and isinstance(kw.value.op, ast.Div):
                offenders.append(f"{kw.arg}=<concatenation>")

    assert found_ctor, f"no ScanCtx(...) construction found in {_BRIEFING_MAIN}"
    assert not offenders, (
        "ScanCtx gate FAIL — path field built by concatenation instead of a paths.py "
        f"resolver: {offenders}\n"
        "A field with no shared resolver is a field whose producer and consumer never "
        "had to agree. Add a helper to enginelib/paths.py and use it on both sides."
    )


def test_scan_source_gate_catches_a_source_with_no_producer(tmp_path):
    """The detector, detected.

    Plants an orphan and four decoys. The decoys matter as much as the orphan: a gate
    that reported all five would be exactly as useless as one that reported none.
    Rooted under a directory literally named `tests` so that the exclusion, which
    matches on parts RELATIVE to the root, cannot pass by matching the absolute path.
    """
    root = tmp_path / "tests" / "instance"
    scans = root / "briefing" / "scans"
    scans.mkdir(parents=True)
    (scans / "__init__.py").write_text("", encoding="utf-8")
    (scans / "orphan_scan.py").write_text(
        'def build(ctx):\n'
        '    """mentions also-not-written.md — a docstring writes nothing"""\n'
        '    src = ctx.repo_root / "nobody-writes-this.md"\n'
        '    other = ctx.repo_root / "produced.md"\n'
        '    if src.name == "SKIPPED.md":\n'
        '        return ""\n'
        '    return src.read_text() + other.read_text()\n',
        encoding="utf-8",
    )
    producer = root / "enginelib"
    producer.mkdir(parents=True)
    (producer / "filing.py").write_text(
        'def file_it(root):\n'
        '    (root / "produced.md").write_text("x")\n',
        encoding="utf-8",
    )
    # decoy: a module that NAMES the orphan but only reads it is not a producer
    (producer / "audit.py").write_text(
        'def audit(root):\n'
        '    return (root / "nobody-writes-this.md").read_text()\n',
        encoding="utf-8",
    )
    # decoy: a test-only writer must not count
    tests_pkg = root / "tests"
    tests_pkg.mkdir(parents=True)
    (tests_pkg / "test_seed.py").write_text(
        'def test_seed(tmp_path):\n'
        '    (tmp_path / "nobody-writes-this.md").write_text("fixture")\n',
        encoding="utf-8",
    )

    # The indirection that made the first version of this gate vacuous: a scan whose
    # source is named ONLY in the ScanCtx constructor, never in the scan itself.
    (scans / "indirect_scan.py").write_text(
        "def build(ctx):\n"
        "    return ctx.phantom_path.read_text()\n",
        encoding="utf-8",
    )
    main_mod = root / "briefing" / "__main__.py"
    main_mod.write_text(
        "ctx = ScanCtx(\n"
        "    decisions_dir=paths.decisions_dir(),\n"
        '    phantom_path=root / "named-only-in-the-ctor.md",\n'
        ")\n",
        encoding="utf-8",
    )
    ctx_sources = _ctx_field_sources(main_mod)
    assert ctx_sources == {"phantom_path": "named-only-in-the-ctor.md"}, ctx_sources

    sources = _scan_source_filenames(scans, ctx_sources)
    written = _written_md_filenames(root, exclude_pkg="briefing")

    assert sources == {
        "nobody-writes-this.md",
        "produced.md",
        "named-only-in-the-ctor.md",
    }, sources
    assert written == {"produced.md"}, (
        "a read-only module and a test-only writer must not count as producers"
    )
    assert sorted(sources - written) == [
        "named-only-in-the-ctor.md",
        "nobody-writes-this.md",
    ], "a source named only in the ScanCtx ctor must still be seen"


def test_scan_ctx_gate_catches_a_concatenated_field(tmp_path):
    """The second detector, detected — a concatenated field must fail the gate."""
    mod = tmp_path / "main_with_concat.py"
    mod.write_text(
        'ctx = ScanCtx(\n'
        '    advisor=advisor,\n'
        '    decisions_dir=paths.decisions_dir(),\n'
        '    progress_path=root / "progress-summary.md",\n'
        ')\n',
        encoding="utf-8",
    )
    tree = ast.parse(mod.read_text(encoding="utf-8"))
    offenders = [
        kw.arg
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "ScanCtx"
        for kw in node.keywords
        if isinstance(kw.value, ast.BinOp) and isinstance(kw.value.op, ast.Div)
    ]
    assert offenders == ["progress_path"], offenders

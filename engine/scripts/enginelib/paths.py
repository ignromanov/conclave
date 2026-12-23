"""paths.py — path constants & directory helpers. Port of lib/paths.sh.

Env convention (locked 1af117c): CONCLAVE_ENGINE_ROOT = the engine/ dir;
plugin skills live at engine_root().parent/skills. The ':+' guards from
lib/paths.sh:121-122 are mirrored: a CC var injects the default ONLY when set.
"""
import os
import warnings
from collections.abc import Iterator
from pathlib import Path


def _plugin_data_default() -> str | None:
    base = os.environ.get("CLAUDE_PROJECT_DIR")
    return f"{base}/.conclave" if base else None


def _plugin_engine_default() -> str | None:
    base = os.environ.get("CLAUDE_PLUGIN_ROOT")
    return f"{base}/engine" if base else None


LEGACY_DATA_ROOT_ENV = "VOIDPAY_AI_ROOT"


def check_legacy_data_root_env() -> None:
    """Refuse to run when the retired VOIDPAY_AI_ROOT alias is the only DATA root set.

    The alias dates from the instance this engine was extracted from. Six call sites
    read it — `briefing/paths.py`, roster, gh_board_query, session_init
    and the emission gate — and a seventh, `enginelib/paths.py`, ignored it. That
    seventh was the resolver the other six were meant to defer to, which is what made
    the split a split. A process could therefore honour the alias in one
    subsystem and ignore it in the next, writing feedback into one tree while reading
    advisors from another — with no error anywhere, because every individual call
    succeeded.

    Silence is the part that has to go. An operator who still exports the old name is
    better served by a stopped command naming the new one than by half a session's
    work landing in a tree they did not mean. Set alongside CONCLAVE_AI_ROOT the alias
    is inert and ignored, which is what the test fixtures did for years.

    Every site that resolves a DATA root calls this first, including the ones that do
    not go through `repo_root()` — a guard inside the resolver would have covered one
    of the six.
    """
    if os.environ.get(LEGACY_DATA_ROOT_ENV) and not os.environ.get("CONCLAVE_AI_ROOT"):
        raise RuntimeError(
            f"{LEGACY_DATA_ROOT_ENV} is set but CONCLAVE_AI_ROOT is not. The alias was "
            f"retired because the engine's readers disagreed about whether it counted. "
            f"Export CONCLAVE_AI_ROOT={os.environ[LEGACY_DATA_ROOT_ENV]!r} instead."
        )


def repo_root(start: Path | None = None) -> Path:
    """DATA root — the single implementation; `briefing.paths` re-exports this one.

    Env override (CONCLAVE_AI_ROOT, then CLAUDE_PROJECT_DIR/.conclave), else walk up
    from `start` for a dir holding a real ops/ and a roster.yaml next to a .claude/.

    The result is always resolved. The two ports of this function disagreed on that,
    and on macOS every path either produced differed from the other's by the /private
    prefix alone — so a comparison between a briefing-derived path and an enginelib-
    derived one was false for the same directory. Callers had begun sprinkling
    `.resolve()` at the comparison sites instead.

    `ops/` must be a real directory but `.claude/` may be a symlink: a git worktree
    root links .claude/ back to the main checkout, while a symlinked ops/ is the
    signature of the CODE-side orphan (GH#87), which is not a DATA root and must not
    be mistaken for one.

    The walk starts from the cwd, never from this file, and a candidate must carry a
    `roster.yaml`. Both halves matter, and the first without the second fixes nothing:
    the engine's own checkout carries an ops/ (for ops/SCHEMA.md) beside a .claude/, so
    the ops/+.claude/ pair alone matched the CODE tree — whether the walk started from
    __file__ or from a cwd standing in that checkout, which is where a dogfooding run
    always stands. `roster.yaml` is what an instance root *is*: `conclave init` writes
    it at the DATA root and nothing writes it into CODE. The old marker was
    self-confirming (GH#29) — it answered with the tree it was reading itself from, and
    an empty environment silently wrote DATA into the CODE checkout.
    """
    check_legacy_data_root_env()
    env = os.environ.get("CONCLAVE_AI_ROOT") or _plugin_data_default()
    if env:
        return Path(env).resolve()
    found = walk_for_data_root(start)
    if found is not None:
        return found
    raise RuntimeError(
        "repo_root: unable to locate a DATA root (set CONCLAVE_AI_ROOT, or run from "
        "inside an instance root — one holding roster.yaml beside ops/ and .claude/)")


def walk_for_data_root(start: Path | None = None) -> Path | None:
    """Walk up from `start` (default: cwd) for an instance root, or None.

    Exposed because `lifecycle/session_init.py` deliberately keeps its own env policy —
    it refuses to derive a root from CLAUDE_PROJECT_DIR, so that a missing
    CONCLAVE_AI_ROOT fails loudly instead of being papered over — but must not keep its
    own idea of what a root looks like. Policy differs by caller; the marker does not."""
    cur = (start or Path.cwd()).resolve()
    for d in (cur, *cur.parents):
        ops, claude = d / "ops", d / ".claude"
        if (ops.is_dir() and not ops.is_symlink() and claude.is_dir()
                and (d / "roster.yaml").is_file()):
            return d
    return None


class EngineRootMismatchWarning(UserWarning):
    """The declared CODE root names a tree other than the one this code runs from.

    Its own category so the one population that does this deliberately — the test suite,
    which uses `CONCLAVE_ENGINE_ROOT` as a dependency-injection seam — can silence
    exactly this and nothing else. See the repo-root `conftest.py`.
    """


def engine_root() -> Path:
    """CODE root = the engine/ dir. Env override, else derive from this file's
    location: __file__ = engine/scripts/enginelib/paths.py, so parents[2] == engine/
    (parents[0]=enginelib, parents[1]=scripts, parents[2]=engine).

    An override that names a different tree is honoured, and warned about (GH#232).
    Honoured because 81 assignments across 33 test files depend on it: the variable is
    this suite's injection seam, and a hard check correct for production forbids that —
    measured, 145 failures. Warned about because in production the two agreeing is the
    only coherent state. Everything downstream is a relative offset from this value and
    several go UPWARD (`forge_dir()` is `engine_root().parent / "skills" / ...`), so a
    value one segment too high resolves shipped assets into a sibling of the checkout —
    a path belonging to no repository — and the failure then surfaces frames later as a
    missing template, naming a file instead of the variable that produced it.

    The comparison is against this module's own location because that is correct by
    construction: it is the tree that is executing. Two call sites already enforce the
    same rule from outside — `session_init._pin_engine_root_to_own_copy` (GH#187) and the
    repo-root `conftest.py` (#238) — each able to act because each knows its own context.
    The resolver, reached by production and by synthetic-tree tests alike, does not, which
    is why it reports rather than decides.
    """
    own = Path(__file__).resolve().parents[2]   # enginelib/ -> scripts/ -> engine/
    env = os.environ.get("CONCLAVE_ENGINE_ROOT")
    source = "CONCLAVE_ENGINE_ROOT"
    if not env:
        env, source = _plugin_engine_default(), "CLAUDE_PLUGIN_ROOT"
    if not env:
        return own
    named = Path(env).resolve()
    if named != own:
        warnings.warn(
            f"{source} resolves the CODE root to {named}, but this code is running from "
            f"{own}. Shipped assets (skills/, agents/, templates) will be read from the "
            f"first tree while the code comes from the second. The expected value is the "
            f"engine/ dir itself: one segment too high resolves assets into a sibling of "
            f"the checkout, which exists nowhere.",
            EngineRootMismatchWarning,
            stacklevel=2,
        )
    return named


def plugin_agents_dir() -> Path:
    """Plugin-shipped agent-defs (canonical: forge; plus exec-*). Sibling of engine/."""
    return engine_root().parent / "agents"


def project_root() -> Path:
    """Project root (the dir that holds .claude/). CLAUDE_PROJECT_DIR if set; else the
    PARENT of a `.conclave` DATA root (repo_root()), since .claude/ is a sibling of the
    DATA root under the plugin; else repo_root() itself for in-repo / test layouts where
    the DATA root and project root coincide."""
    base = os.environ.get("CLAUDE_PROJECT_DIR")
    if base:
        return Path(base)
    root = repo_root()
    return root.parent if root.name == ".conclave" else root


def consumer_git_cwd() -> str | None:
    """Working directory for `git` subprocesses that must read the CONSUMER's repository.

    `CONCLAVE_GIT_REMOTE_CWD` (the existing test/ops seam), else `CLAUDE_PROJECT_DIR`, else
    None — letting git use the process cwd, which is the right answer only when neither is
    set (a dev/dogfood run standing in the project).

    Both reads treat an EMPTY value as unset. `export CONCLAVE_GIT_REMOTE_CWD=` must not
    silently restore the process cwd, which is the leak this exists to close.

    Defaulting HERE rather than at call sites covers every caller by construction: the
    lifecycle verbs are invoked straight from advisor command prose and pin nothing
    themselves. One resolver for both git-reading verbs, so `gh-fetch`'s repo-scope
    fallback and `git-fetch`'s session snapshot cannot drift onto different rules — they
    did, and `git-fetch` wrote the engine's branch and the maintainer's worktree paths into
    every consumer's DATA tree for as long as they were separate.
    """
    return (
        os.environ.get("CONCLAVE_GIT_REMOTE_CWD")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or None
    )


def project_claude_dir() -> Path:
    """Project-side .claude/ dir (agents, skills, settings, CLAUDE.md). Sibling of the
    .conclave DATA root under the plugin; <root>/.claude for in-repo / test layouts."""
    return project_root() / ".claude"


def project_agents_dir() -> Path:
    """Project hired agent-defs (.claude/agents/)."""
    return project_claude_dir() / "agents"


def project_plans_dir() -> Path:
    """Harness-convention plans (.claude/plans/). The OTHER plan convention is
    `ops/specs/<NNN-slug>/plan*.md` in DATA, reachable from repo_root(); spec 116
    covers both because both are measured and neither is engine canon."""
    return project_claude_dir() / "plans"


def project_skills_dir() -> Path:
    """Project-side skills dir (.claude/skills/, live-reloaded router homes)."""
    return project_claude_dir() / "skills"


# A hired advisor's REAL files live in the DATA repo (spec 103 §4); the project-side
# dirs above hold per-item symlinks pointing back here. The `.gitignore` in CODE
# excludes `.claude/{agents,skills}` on exactly that understanding, so anything written
# as a real file over there belongs to no repository at all (#134).


def data_claude_dir() -> Path:
    """DATA-side .claude/ — where hired advisors actually live.

    Equal to `project_claude_dir()` on a colocated instance (no `.conclave` root, or
    one pointed at the project itself): then there is no second place to point at and
    the caller writes a real file. `is_split_layout()` is that question asked once.
    """
    return repo_root() / ".claude"


def data_agents_dir() -> Path:
    """DATA hired agent-defs (.conclave/.claude/agents/)."""
    return data_claude_dir() / "agents"


def data_skills_dir() -> Path:
    """DATA advisor SKILL dirs (.conclave/.claude/skills/)."""
    return data_claude_dir() / "skills"


def is_split_layout() -> bool:
    """True when DATA and CODE are two different roots.

    Compared as RESOLVED paths, and neither root need exist: `Path.resolve()` is
    non-strict, and a test layout that names the same directory two ways — `tmp` and
    `tmp/./` — must answer 'colocated', or the caller links a file to itself.
    """
    return repo_root().resolve() != project_root().resolve()


# Advisor SKILL-dir naming: current mint is `conclave-<id>` (router.py); legacy
# hires used `team.<id>`. During the #48 migration readers must tolerate both.
#
# Public because it was spelled in six modules and the seventh was one PR away (#69).
# It is a MIGRATION rule with an end date: when `team.` is finally dropped, every copy
# that was missed keeps accepting it, silently, which is the shape of the bug that
# made a `team.`-only scan reject every advisor the moment they migrated.
ADVISOR_SKILL_PREFIXES = ("conclave-", "team.")
_ADVISOR_SKILL_PREFIXES = ADVISOR_SKILL_PREFIXES   # pre-#69 name, kept for in-module use


def advisor_skill_dir(
    advisor_id: str,
    skills_base: Path | None = None,
    *,
    artifact: str | None = None,
) -> Path:
    """Resolve an advisor's SKILL directory, tolerating both the current
    `conclave-<id>` and legacy `team.<id>` layouts (#48).

    Returns the first existing dir, preferring the canonical `conclave-` prefix;
    when neither exists, returns the canonical `conclave-<id>` path so fresh
    provisioning always lands on the current layout. `skills_base` defaults to
    the project `.claude/skills/` where `advisor create` mints routers.

    `artifact` — a dir-relative path the caller is actually after (e.g.
    "memory/personality.md"). A half-migrated advisor can own BOTH layout dirs
    while the artifact sits under only one; resolving on directory existence
    alone then hands back a dir the file is not in, and the caller reports its
    own advisor's personality as unwritten. When given, prefixes are probed for
    the artifact first (canonical still wins on a tie), and only if no layout
    holds it does resolution fall back to plain directory existence — so a
    not-yet-written artifact still yields a sane write path.
    """
    base = skills_base if skills_base is not None else project_skills_dir()
    if artifact:
        for prefix in _ADVISOR_SKILL_PREFIXES:
            candidate = base / f"{prefix}{advisor_id}"
            if (candidate / artifact).exists():
                return candidate
    for prefix in _ADVISOR_SKILL_PREFIXES:
        candidate = base / f"{prefix}{advisor_id}"
        if candidate.is_dir():
            return candidate
    return base / f"conclave-{advisor_id}"


def iter_advisor_skills(skills_base: Path | None = None) -> Iterator[tuple[str, Path]]:
    """Discover advisor SKILL dirs across both the canonical `conclave-<id>` and
    legacy `team.<id>` layouts (#54 — the read-side twin of `advisor_skill_dir`).

    Yields `(bare_id, skill_md_path)` per advisor, deduped by bare id (canonical
    `conclave-` wins when both layouts exist), globally sorted by bare id for
    deterministic output. Lifecycle skills are NOT filtered — callers apply their
    own bare-id exclusion sets, whose semantics differ (bloat exempts quorum;
    phantom/versions only skip lifecycle). `skills_base` defaults to the project
    `.claude/skills/` where `advisor create` mints routers.
    """
    base = skills_base if skills_base is not None else project_skills_dir()
    found: dict[str, Path] = {}
    for prefix in _ADVISOR_SKILL_PREFIXES:  # conclave- first → wins on collision
        for skill_md in base.glob(f"{prefix}*/SKILL.md"):
            if skill_md.is_file():
                found.setdefault(skill_md.parent.name[len(prefix):], skill_md)
    for bare in sorted(found):
        yield bare, found[bare]


def iter_advisor_authored_files(skills_base: Path | None = None) -> Iterator[tuple[str, Path]]:
    """Yield `(bare_id, md_path)` for every advisor-*authored* markdown file — the
    SKILL.md router PLUS `memory/*.md` and `references/**/*.md` — across both layout
    prefixes (the write-side twin scope of `iter_advisor_skills`, #3).

    Unlike `iter_advisor_skills` (one deduped SKILL.md per advisor), this UNIONS files
    from both `conclave-<id>` and `team.<id>` dirs under the same bare id: during the
    #48 migration an advisor's router can live under `conclave-` while its rich content
    (personality.md, references) still sits under `team.-`. Ordered by (prefix, dir,
    file) for deterministic output. Callers apply their own lifecycle exclusion.
    """
    base = skills_base if skills_base is not None else project_skills_dir()
    for prefix in _ADVISOR_SKILL_PREFIXES:
        for adv_dir in sorted(base.glob(f"{prefix}*")):
            if not adv_dir.is_dir():
                continue
            bare = adv_dir.name[len(prefix):]
            skill_md = adv_dir / "SKILL.md"
            if skill_md.is_file():
                yield bare, skill_md
            for extra in sorted(adv_dir.glob("memory/*.md")):
                yield bare, extra
            for extra in sorted(adv_dir.glob("references/**/*.md")):
                yield bare, extra


def agent_memory_dir() -> Path: return repo_root() / "agent-memory"
def advisors_memory_dir() -> Path: return agent_memory_dir() / "advisors"
def executors_memory_dir() -> Path: return agent_memory_dir() / "executors"
def briefings_dir() -> Path: return advisors_memory_dir() / "briefings"
def sessions_dir() -> Path: return advisors_memory_dir() / "sessions"
# A SIBLING of sessions/, never a child of it (spec 117, design §1): seven consumers
# glob `sessions/*.md` and treat every hit as a closed session record, so an in-flight
# checkpoint nested there would be counted as a session that already ended.
def checkpoints_dir() -> Path: return advisors_memory_dir() / "checkpoints"
def decisions_dir() -> Path: return advisors_memory_dir() / "decisions"
def mentions_dir() -> Path: return advisors_memory_dir() / "mentions"
def hot_md_path() -> Path: return agent_memory_dir() / "hot.md"
# The tail of hot.md: lines compaction caps out of the live buffer are appended here
# rather than dropped, so the cap bounds what is shown and never what is kept (#139).
def hot_archive_path() -> Path: return agent_memory_dir() / "hot-archive.md"
def executor_memory_dir(eid: str) -> Path: return executors_memory_dir() / eid
def handoffs_dir() -> Path: return repo_root() / "ops" / "handoffs"
def gh_cache_dir() -> Path: return agent_memory_dir() / "gh-cache"


#: Every open p0 of the instance. The underscore keeps it out of the advisor-id namespace.
P0_SNAPSHOT = "_p0.md"


def p0_snapshot_path() -> Path: return gh_cache_dir() / P0_SNAPSHOT


def git_cache_dir() -> Path: return agent_memory_dir() / "git-cache"
def run_log_dir() -> Path:
    # CONCLAVE_RUN_LOG_DIR overrides the DATA-root location so the test harness can
    # contain observability writes to tmp instead of the real repo run-log (#53).
    override = os.environ.get("CONCLAVE_RUN_LOG_DIR")
    return Path(override) if override else agent_memory_dir() / "run-log"
def skills_dir() -> Path: return engine_root() / "skills"
def contracts_dir() -> Path: return engine_root() / "contracts"
def forge_dir() -> Path: return engine_root().parent / "skills" / "forge-operations"
def forge_references_dir() -> Path: return forge_dir() / "references"


def forge_templates_dir() -> Path: return forge_references_dir() / "templates"
def templates_dir() -> Path: return forge_templates_dir()


# spec 091: the engine-owned duty base. Derived from forge_dir() rather than from a
# source-relative offset, so CONCLAVE_ENGINE_ROOT keeps working when CODE is a plugin
# install rather than this checkout.
# spec 091 P2: the operator-owned norms file. DATA, not CODE — a self-evolving agent rewrites
# its own skill and duty files, so the one artifact that decides what is BINDING must live
# where the agent's own edits do not reach.
def instance_roster_dir() -> Path: return repo_root() / "roster"
def instance_norms_path() -> Path: return instance_roster_dir() / "norms.yaml"


def duty_roster_dir() -> Path: return forge_dir() / "roster"
def duty_schema_dir() -> Path: return duty_roster_dir() / "schema"
def duty_template_path() -> Path: return duty_roster_dir() / "templates" / "DUTY.md"


def snapshot_path_for_advisor(cache_type: str, advisor_id: str) -> Path:
    if cache_type == "gh":
        base = gh_cache_dir()
    elif cache_type == "git":
        base = git_cache_dir()
    else:
        raise ValueError(
            f'snapshot_path_for_advisor: invalid cache_type "{cache_type}" (must be gh or git)')
    return base / f"{advisor_id}.md"


def ensure_dir(d: Path | str) -> Path:
    p = Path(d)
    p.mkdir(parents=True, exist_ok=True)
    return p

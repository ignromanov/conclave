"""engine/cmd/audit.py — adapter for `engine audit <name>`.

Owns argparse, print, sys.exit contract (Q5). Delegates to per-audit adapter closures.

Extension contract (post-3A.2): each `_AUDITS[name]` closure is `(args: Namespace) -> int`
and owns its own output + exit code. Findings audits call `return _emit(module.run(...))` to
get the shared CRIT/WARN format and 0/1/2 exit codes. Non-Findings audits (scope-collision,
agent-configs) format and return their own exit codes (e.g. agent-configs 0/2, scope-collision 0/3).
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from enginelib.audit import Findings


def _emit(findings: Findings) -> int:
    """Print CRIT/WARN lines + summary; return 0 (clean) / 1 (crit) / 2 (warn)."""
    for msg in findings.crit:
        print(f"CRIT: {msg}")
    for msg in findings.warn:
        print(f"WARN: {msg}")
    print(f"=== Summary: {len(findings.crit)} CRIT, {len(findings.warn)} WARN ===")
    if findings.crit:
        return 1
    if findings.warn:
        return 2
    return 0


def _specs_registry(args: argparse.Namespace) -> int:
    from enginelib.audit import specs_registry
    from enginelib.paths import repo_root

    root = repo_root()
    specs = root / "ops" / "specs"
    return _emit(specs_registry.run(specs, specs / "REGISTRY.md"))


def _architecture_doc(args: argparse.Namespace) -> int:
    from enginelib.audit import architecture_doc
    from enginelib.paths import engine_root

    arch = (
        Path(args.arch)
        if args.arch
        else engine_root().parent / "skills" / "forge-operations" / "ARCHITECTURE.md"
    )
    scripts_dir = Path(args.scripts_dir) if args.scripts_dir else engine_root() / "scripts"
    contracts_dir = (
        Path(args.contracts_dir) if args.contracts_dir else engine_root() / "contracts"
    )
    return _emit(architecture_doc.run(arch, scripts_dir, contracts_dir))


def _phantom_skills(args: argparse.Namespace) -> int:
    from enginelib import paths
    from enginelib.audit import phantom_skills

    # Advisors live project-side (.claude/skills), not in engine/skills — default there
    # so the scan isn't silently empty (#3 D2). Agent defs are the sibling agents/ dir.
    skills_dir = Path(args.skills_dir) if args.skills_dir else paths.project_skills_dir()
    agents_dir = skills_dir.parent / "agents"
    findings = phantom_skills.run(skills_dir, agents_dir)
    for msg in findings.warn:
        print(f"WARN: {msg}")
    return 0


def _advisor_naming(args: argparse.Namespace) -> int:
    from enginelib.audit import advisor_naming
    from enginelib.paths import project_agents_dir

    return _emit(advisor_naming.run(project_agents_dir()))


def _identity_parity(args: argparse.Namespace) -> int:
    from enginelib.audit import identity_parity
    from enginelib.paths import project_agents_dir, project_skills_dir

    agents = Path(args.agents_dir[0]) if args.agents_dir else project_agents_dir()
    skills = Path(args.skills_dir) if args.skills_dir else project_skills_dir()
    # Print the denominator before the verdict: a clean run over an empty roster
    # and a clean run over the whole roster are the same two lines otherwise.
    roster = identity_parity.scanned(agents, skills)
    print(
        f"=== audit identity-parity — {len(roster)} advisor(s): "
        f"{', '.join(roster) or '(none)'} ==="
    )
    return _emit(identity_parity.run(agents, skills))


def _feedback_owners(args: argparse.Namespace) -> int:
    from enginelib.advisors import canonical_advisors
    from enginelib.audit import feedback_owners
    from feedback.paths import index_path

    # canonical_advisors(), not known_advisors(): Forge is defined under skills/ rather
    # than agents/, so the latter omits the owner of a fifth of the notebook.
    return _emit(feedback_owners.run(index_path(), canonical_advisors()))


def _registry_consistency(args: argparse.Namespace) -> int:
    from enginelib.audit import registry_consistency
    from enginelib.paths import project_claude_dir

    claude = project_claude_dir()
    return _emit(registry_consistency.run(
        claude / "skills",
        claude / "agents",
        claude / "CLAUDE.md",
    ))


def _overlays(args: argparse.Namespace) -> int:
    from enginelib.audit import overlays
    from enginelib.paths import contracts_dir, project_skills_dir

    rpt = overlays.run(project_skills_dir(), contracts_dir())
    for w in rpt.warn:
        print(f"WARN: {w}")
    for i in rpt.info:
        print(f"INFO: {i}")
    return 0


def _scope_collision(args: argparse.Namespace) -> int:
    from enginelib.audit import scope_collision
    from enginelib.paths import engine_root, project_agents_dir

    if args.agents_dir:
        dirs = [Path(d) for d in args.agents_dir]
    else:
        dirs = [
            project_agents_dir(),
            engine_root() / ".claude" / "agents",
        ]

    if not any(d.is_dir() for d in dirs):
        print("ERROR: no agents dirs found", file=sys.stderr)
        return 1

    collisions = scope_collision.run(dirs)

    if not collisions:
        print("Cat11 scope-collision: OK (no overlapping owns: across agents)")
        return 0

    print("Cat11 scope-collision: CRIT — overlapping owns: detected")
    for tok, agents in sorted(collisions.items()):
        print(f"  owns:{tok} claimed by: {', '.join(agents)}")
    return 3


def _agent_configs(args: argparse.Namespace) -> int:
    from enginelib.audit import agent_configs
    from enginelib.paths import project_claude_dir

    scan_dir = project_claude_dir()
    rpt = agent_configs.run(scan_dir)
    print(f"=== audit agent-configs — scanning {scan_dir} ===")
    for cat in rpt.categories:
        print("")
        print(f"[{cat.severity}] {cat.label}")
        for m in cat.matches[:5]:
            print(m)
    print("")
    print(f"=== Summary: {rpt.crit} CRIT, {rpt.warn} WARN ===")
    return 2 if rpt.crit > 0 else 0


def _bloat(args: argparse.Namespace) -> int:
    from enginelib.audit import bloat
    from enginelib.paths import briefings_dir, skills_dir

    skills = Path(args.skills_dir) if args.skills_dir else skills_dir()
    if args.forge_dir:
        forge_root = Path(args.forge_dir)
        forge_refs = forge_root / "references"
        forge_skill = forge_root / "SKILL.md"
    else:
        forge_refs = None
        forge_skill = None
    return _emit(bloat.run(skills, briefings_dir(), forge_refs, forge_skill))


def _versions(args: argparse.Namespace) -> int:
    from enginelib.audit import versions
    from enginelib.paths import forge_references_dir, skills_dir

    skills = Path(args.skills_dir) if args.skills_dir else skills_dir()
    if args.skills_dir:
        standard_file = skills / "team.forge" / "references" / "agent-model-version.md"
    else:
        standard_file = forge_references_dir() / "agent-model-version.md"
    rpt = versions.run(skills, standard_file)
    print(f"standard: {rpt.standard}")
    for line in rpt.entries:
        print(line)
    return 1 if rpt.crit > 0 else (2 if rpt.warn > 0 else 0)


def _routing_targets(args: argparse.Namespace) -> int:
    from enginelib.audit import routing_targets
    from enginelib.paths import engine_root

    repo = engine_root().parent
    commands = repo / "commands"
    agents = repo / "agents"

    surfaces: list[Path] = []
    for d in (commands, agents):
        surfaces.extend(sorted(d.rglob("*.md")))

    if not commands.is_dir() or not agents.is_dir() or not surfaces:
        print("ERROR: no commands/agents dirs found", file=sys.stderr)
        return 1

    roster = frozenset(
        p.stem.removeprefix("conclave-")
        for p in agents.glob("*.md")
        if not p.stem.startswith("exec-")  # executors are not advisors (#108 finding 13)
    )
    roots = [repo / "skills", repo / "engine" / "skills"]
    return _emit(routing_targets.run(surfaces, roots, roster))


def _output_discipline(args: argparse.Namespace) -> int:
    from enginelib.audit import output_discipline

    root = Path(args.transcripts_dir) if args.transcripts_dir else _default_transcripts()
    paths = sorted(root.glob("*.jsonl")) if root.is_dir() else []
    return _emit(output_discipline.run(paths))


def _default_transcripts() -> Path:
    """The harness's own transcript home for this project (102 §2.1).

    The sanitized-cwd transform is undocumented and has already changed once, so an
    absent directory yields zero paths and `run` reports `unrunnable` — never a
    guess, and never a clean result from a directory that was not there.
    """
    from enginelib.paths import project_root

    slug = "".join(c if c.isalnum() else "-" for c in str(project_root()))
    return Path.home() / ".claude" / "projects" / slug


def _skills(args: argparse.Namespace) -> int:
    from datetime import date

    from enginelib.audit import skills as skills_audit
    from enginelib.paths import repo_root

    today = date.today().isoformat()
    rpt = skills_audit.run(
        skills_audit.user_skills_dir(),
        repo_root() / ".claude" / "skills",
        skills_audit.plugins_json(),
        skills_audit.settings_json(),
        today,
    )
    if args.write:
        audit_dir = repo_root() / "agent-memory" / "advisors" / "audits"
        audit_dir.mkdir(parents=True, exist_ok=True)
        out = audit_dir / f"{today}-skills.md"
        out.write_text(rpt.markdown, encoding="utf-8")
        if not args.quiet:
            print(f"[audit-skills] wrote={out}")
    elif not args.quiet:
        print("[audit-skills] dry-run (pass --write to write report)")
    if not args.quiet:
        print(f"[audit-skills] user-skills={rpt.user_count} project-skills={rpt.project_count} plugins={rpt.plugin_count}")
    return 0


def _advisor_labels(args: argparse.Namespace) -> int:
    from enginelib import gh
    from enginelib.advisors import canonical_advisors
    from enginelib.audit import advisor_labels
    from enginelib.lifecycle.gh_fetch import resolve_repos
    from enginelib.roster import roster_get

    # canonical_advisors(), not known_advisors(): Forge is defined under skills/ rather
    # than agents/, and the id whose label went stale for twenty hours (#111) was Forge's.
    roster = canonical_advisors()

    # Same resolver the briefing's gh fetch uses, so the audit and the consumer it
    # protects can never disagree about which board is being measured. Fail-closed on
    # privacy: an empty scope is refused, never widened to account-wide (#50).
    repos = args.repo and [args.repo] or resolve_repos(roster_get("github.owner"))
    if not repos:
        print(
            "SKIP: no repo scope — declare github.ai_repo/github.main_repo in roster.yaml "
            "or pass --repo. This audit measured nothing.", file=sys.stderr)
        return 2

    ai_repo_slug = _data_repo_slug()

    findings = Findings()
    for repo in repos:
        try:
            if (
                not args.repo
                and advisor_labels.is_paired_data_repo(repo, repos, ai_repo_slug)
                and not gh.has_any_issues(repo)
            ):
                print(f"=== audit advisor-labels — {repo}: skipped (DATA repo with 0 issues) ===")
                continue
            labels = gh.list_labels(repo)
            counts, capped = gh.open_issue_label_counts(repo)
        except (RuntimeError, OSError) as exc:
            # Degrade to WARN, never to a clean exit. An unauthenticated gh and a board
            # in perfect parity produce the same empty finding list, and the whole point
            # of this audit is that an empty result must not read as "nothing to do".
            findings.warn.append(
                f"{repo}: gh unavailable, parity NOT measured — {str(exc).strip() or exc!r}")
            continue
        # The roster is named, not counted. The orphan direction accuses a label of
        # naming nobody, and it is only ever as right as the resolver behind it — six
        # advisor-discovery functions in this tree disagree about who is an advisor
        # (#69), and `canonical_advisors` skips project agent-defs when no anchor env
        # var is set. A short roster turns live labels into orphans; printing the ids
        # is what lets a reader see that before acting on the finding.
        print(f"=== audit advisor-labels — {repo}: {len(roster)} advisor(s) "
              f"({', '.join(roster) or 'none'}), "
              f"{len(advisor_labels.advisor_labels(labels))} advisor label(s) ===")
        rpt = advisor_labels.run(
            roster, labels, issue_counts=counts, capped=capped, repo=repo)
        findings.crit += rpt.crit
        findings.warn += rpt.warn
    return _emit(findings)


def _records(args: argparse.Namespace) -> int:
    from enginelib.audit import records
    from enginelib.paths import decisions_dir, mentions_dir, sessions_dir

    # The three corpora written by `render_record`. Each is also hand-edited, which is the
    # path this audit exists for — the writer now checks itself (#301).
    return _emit(records.run([sessions_dir(), decisions_dir(), mentions_dir()]))


def _frontmatter(args: argparse.Namespace) -> int:
    """Records whose frontmatter its declared type rejects (spec 084 §4)."""
    from enginelib.audit import frontmatter as fm_audit  # noqa: PLC0415
    from enginelib.paths import repo_root  # noqa: PLC0415

    # repo_root(), not project_root(): records live in DATA and project_root() is the CODE
    # checkout. Written the other way first, this audit reported "0 CRIT, 0 WARN" against
    # a tree holding 463 findings — a clean bill of health from a walk over a directory
    # that contains no records at all, caught only because the number to compare against
    # had already been measured.
    return _emit(fm_audit.run(repo_root()))


def _data_repo_slug() -> str:
    """`owner/repo` of the instance's DATA repo, or "" when the roster declares none."""
    from enginelib.roster import roster_get

    owner = (roster_get("github.owner") or "").strip()
    ai_repo = (roster_get("github.ai_repo") or "").strip()
    return ai_repo if "/" in ai_repo else (f"{owner}/{ai_repo}" if owner and ai_repo else "")


def _stale_refs(args: argparse.Namespace) -> int:
    """Flag open mentions and live handoffs that cite only closed issues or merged PRs."""
    from enginelib import gh
    from enginelib.audit import stale_refs
    from enginelib.lifecycle.gh_fetch import resolve_repos
    from enginelib.paths import handoffs_dir, mentions_dir
    from enginelib.roster import roster_get

    scope = resolve_repos(roster_get("github.owner"))
    repos = [args.repo] if args.repo else scope
    if not repos:
        print(
            "SKIP: no repo scope — declare github.ai_repo/github.main_repo in roster.yaml "
            "or pass --repo. This audit measured nothing.",
            file=sys.stderr,
        )
        return 2
    data_repo = _data_repo_slug()
    # What an unprefixed `#12` means. --repo narrows what is measured, not what refs mean.
    code_repo = next((r for r in scope if r != data_repo), repos[0])

    findings = Findings()
    closed: dict[str, set[int]] = {}
    for repo in repos:
        try:
            closed[repo] = gh.closed_issue_and_pr_numbers(repo)
        except (RuntimeError, OSError) as exc:
            findings.warn.append(
                f"{repo}: gh unavailable, stale refs NOT measured — {str(exc).strip() or exc!r}"
            )
    if not closed:
        return _emit(findings)

    m_dir = mentions_dir()
    mentions = [
        (p, p.read_text(encoding="utf-8", errors="replace"))
        for p in (sorted(m_dir.glob("*/open/*.md")) if m_dir.is_dir() else [])
    ]
    h_dir = handoffs_dir()
    handoffs = [
        (p, p.read_text(encoding="utf-8", errors="replace"))
        for p in (sorted(h_dir.glob("*.md")) if h_dir.is_dir() else [])
        if not p.name.startswith("_") and p.name != "INDEX.md"
    ]
    rpt = stale_refs.run(
        mentions, handoffs, closed, code_repo=code_repo, data_repo=data_repo)
    findings.crit += rpt.crit
    findings.warn += rpt.warn
    return _emit(findings)


# Maps CLI audit name → adapter callable `(args: Namespace) -> int`.
# Findings audits: call `_emit(module.run(...))`. Non-Findings: own their format + exit code.
_AUDITS: dict[str, Callable[[argparse.Namespace], int]] = {
    "specs-registry": _specs_registry,
    "scope-collision": _scope_collision,
    "bloat": _bloat,
    "architecture-doc": _architecture_doc,
    "phantom-skills": _phantom_skills,
    "registry-consistency": _registry_consistency,
    "advisor-naming": _advisor_naming,
    "advisor-labels": _advisor_labels,
    "identity-parity": _identity_parity,
    "feedback-owners": _feedback_owners,
    "overlays": _overlays,
    "agent-configs": _agent_configs,
    "skills": _skills,
    "versions": _versions,
    "routing-targets": _routing_targets,
    "output-discipline": _output_discipline,
    "records": _records,
    "frontmatter": _frontmatter,
    "stale-refs": _stale_refs,
}


def register(subparsers: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = subparsers.add_parser("audit", help="Run a named audit check.")
    # `nargs="?"` so `--list` can be asked without naming an audit. The cost is that a
    # bare `engine audit` no longer fails in argparse, so _run has to refuse it by hand
    # — argparse offers no "required unless" and faking one with a subcommand would
    # change the invocation every protocol doc already spells.
    p.add_argument("name", nargs="?", choices=list(_AUDITS), help="Audit to run.")
    p.add_argument(
        "--list",
        action="store_true",
        dest="list_audits",
        default=False,
        help="Print every audit name, one per line, and exit. The audit protocol's "
             "Run loop iterates this rather than a hand-kept list (#302).",
    )
    p.add_argument(
        "--agents-dir",
        dest="agents_dir",
        action="append",
        metavar="DIR",
        help="Override agents dir (repeatable; used by scope-collision).",
    )
    p.add_argument(
        "--transcripts-dir",
        dest="transcripts_dir",
        default=None,
        metavar="DIR",
        help="Override transcript dir (used by output-discipline).",
    )
    p.add_argument(
        "--arch",
        dest="arch",
        default=None,
        metavar="FILE",
        help="Override ARCHITECTURE.md path (used by architecture-doc).",
    )
    p.add_argument(
        "--scripts-dir",
        dest="scripts_dir",
        default=None,
        metavar="DIR",
        help="Override scripts dir (used by architecture-doc).",
    )
    p.add_argument(
        "--contracts-dir",
        dest="contracts_dir",
        default=None,
        metavar="DIR",
        help="Override contracts dir (used by architecture-doc).",
    )
    p.add_argument(
        "--skills-dir",
        dest="skills_dir",
        default=None,
        metavar="DIR",
        help="Override skills dir (used by phantom-skills, identity-parity).",
    )
    p.add_argument(
        "--forge-dir",
        dest="forge_dir",
        default=None,
        metavar="DIR",
        help="Override forge-operations root (SKILL.md + references/; used by bloat).",
    )
    p.add_argument(
        "--repo",
        dest="repo",
        default=None,
        metavar="OWNER/REPO",
        help="Override the board scope (used by advisor-labels).",
    )
    p.add_argument(
        "--quiet",
        action="store_true",
        dest="quiet",
        default=False,
        help="Suppress stdout (used by skills).",
    )
    p.add_argument(
        "--write",
        action="store_true",
        dest="write",
        default=False,
        help="Write report file to audits/ (used by skills; default is read-only).",
    )
    p.set_defaults(func=_run)


def _run(args: argparse.Namespace) -> int:
    if args.list_audits:
        # Sorted, because the consumer is a shell loop in a protocol doc and dict
        # insertion order would make the audit sequence depend on where the last
        # contributor happened to add their line.
        for name in sorted(_AUDITS):
            print(name)
        return 0
    if not args.name:
        print("audit: name is required (or --list to see them all)", file=sys.stderr)
        return 2
    return _AUDITS[args.name](args)

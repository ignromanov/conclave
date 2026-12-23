"""enginelib/register.py — discover advisors and build the Custom-Agents table;
also scaffold new Executor agents (create_executor).

I/O-free core: no stdout, no argparse, no sys.exit. File reads are fine.
CLI adapter lives in engine/cmd/register.py.

Advisor names include the full 'team.' prefix (the SKILL dir name).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from enginelib.advisors import registry_advisors


def discover_advisors(roster_dir: Path) -> list[str]:
    """Sorted BARE advisor ids from *roster_dir*'s SKILL dirs, lifecycle excluded.

    A list rather than a set because the caller prints it in order; the question
    itself is `enginelib.advisors.registry_advisors`, which is where the two skill-dir
    layouts and the lifecycle exclusion are known. This function used to answer it
    itself, with its own prefix tuple and its own exclusion set (#69).

    Bare ids (not dir-names) are the contract: the agent-def files consumers look up
    are bare `<id>.md`, so returning `team.<id>` mis-resolved the lookup (#48).
    """
    return sorted(registry_advisors(roster_dir))


_BLOCK_SCALAR_RE = re.compile(r"[>|][+-]?\d?")
# "e.g." and its kind end in a full stop without ending the sentence.
_SENTENCE_END_RE = re.compile(
    r"(?<=[.!?])(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\betc\.)(?<!\bvs\.)(?<!\bincl\.)\s+")


def _description_line(raw_yaml: str) -> str | None:
    """The `description:` line as written, for frontmatter PyYAML refuses or misreads."""
    m = re.search(r"^description:[ \t]*(.+)$", raw_yaml, re.MULTILINE)
    value = m.group(1).strip() if m else ""
    return None if not value or _BLOCK_SCALAR_RE.fullmatch(value) else value


def advisor_role(agent_file: Path) -> str:
    """Return the first sentence of the agent .md description, or '—' if absent.

    Parses YAML frontmatter (or bare YAML metadata stubs) via ``yaml.safe_load`` so folded
    (``>-``) and literal (``|``) block scalars resolve to their real text rather than leaking
    the block indicator into the table cell (#80). An unquoted colon or a leading `[` is not
    valid YAML for a string, yet people write both, so such a description is read as a line.

    DELIBERATE DEVIATION from bash: the bash ``|| echo "—"`` fallback was dead code
    (the pipe always exits 0, so empty string "" was returned on a missing file or
    missing description). Python honors the intent: return "—" when no description
    is found.
    """
    if not agent_file.is_file():
        return "—"
    import yaml  # noqa: PLC0415

    text = agent_file.read_text(encoding="utf-8")
    raw_yaml = text
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        fm_lines: list[str] = []
        closed = False
        for line in lines[1:]:
            if line.strip() == "---":
                closed = True
                break
            fm_lines.append(line)
        raw_yaml = "\n".join(fm_lines) if closed else ""
    if not raw_yaml.strip():
        return "—"
    try:
        data = yaml.safe_load(raw_yaml)
    except (yaml.YAMLError, ValueError):  # ValueError: a date such as 2026-13-45
        data = None
    desc = data.get("description") if isinstance(data, dict) else None
    if not isinstance(desc, str):
        desc = _description_line(raw_yaml)
    if desc is None:
        return "—"
    cleaned = " ".join(desc.split()).replace('"', "").replace("|", "").strip()
    if not cleaned:
        return "—"
    first_sentence = _SENTENCE_END_RE.split(cleaned, maxsplit=1)[0].strip()
    return first_sentence or "—"


def agents_table(advisors: list[str], agents_dir: Path) -> str:
    """Build the Custom-Agents markdown table for the given advisor list."""
    rows = ["| Agent | Purpose |", "|-------|---------|"]
    for a in advisors:
        rows.append(f"| `{a}` | {advisor_role(agents_dir / f'{a}.md')} |")
    return "\n".join(rows)


# ---------------------------------------------------------------------------
# Executor scaffolding — port of register-executor.sh
# ---------------------------------------------------------------------------

@dataclass
class ExecutorOpts:
    chosen_name: str
    role: str
    emoji: str
    color: str
    tools: str = ""


# The colours the harness renders for a subagent. Source: the `color` row of the subagent
# frontmatter reference (https://code.claude.com/docs/en/sub-agents). Anything else is accepted
# by YAML and dropped at render time, which is how seven shipped agents ended up sharing the
# same absence of a colour while appearing to be distinctly labelled.
VALID_AGENT_COLORS: frozenset[str] = frozenset(
    {"red", "blue", "green", "yellow", "purple", "orange", "pink", "cyan"}
)

# Executor roles and the tool scope each gets by default. A subagent whose `tools:` entries
# resolve to nothing fails to launch, so every role must map to a real list — the scaffold can
# never fall through to the free-text placeholder collapse in create_executor.
#   dev    — writes product code
#   test   — grades it, and must not be able to edit what it grades
#   skills — spec 112: writes adapter files and drives `engine skill bind`; searches the web
EXECUTOR_ROLE_TOOLS: dict[str, str] = {
    "dev": "Read, Write, Edit, Grep, Glob, Bash",
    "test": "Read, Grep, Glob, Bash",
    "skills": "Read, Write, Grep, Glob, Bash, WebSearch, WebFetch",
}


class EmojiCollisionError(Exception):
    """Raised when the requested emoji is reserved or already used by another agent."""


def create_executor(
    opts: ExecutorOpts,
    today: str,
    dry_run: bool = False,
) -> tuple[Path, Path]:
    """Scaffold a new Executor agent-def; return (agent_def_path, memory_dir).

    #68 create-path reconcile: emits the `agents/exec-<name>-<role>.md` agent-def
    the live roster actually uses (inline voice, `conclave:exec-*` dispatch), NOT a
    dead `skills/exec.<name>-<role>/` skill-dir. Memory lives at the canonical
    `agent-memory/executors/<name>-<role>/` (bare `<name>-<role>` — the parent dir
    already says "executors", so the `exec-`/`exec.` surface-prefix is dropped here).

    Raises ValueError (→ exit 2) on invalid inputs.
    Raises EmojiCollisionError (→ exit 3) on emoji collision.
    File reads are fine; no print/argparse/sys.exit.
    """
    from enginelib import paths, snapshot

    # 1. Validate inputs (faithful port of bash argument checks)
    if not opts.chosen_name:
        raise ValueError("missing --chosen-name")
    if re.search(r"[^a-zA-Z0-9_-]", opts.chosen_name):
        raise ValueError("invalid --chosen-name: must contain only alphanumeric, hyphen, underscore")
    if not opts.role:
        raise ValueError("missing --role")
    if not opts.emoji:
        raise ValueError("missing --emoji")
    if not opts.color:
        raise ValueError("missing --color")
    if opts.color not in VALID_AGENT_COLORS:
        raise ValueError(
            f"invalid --color: {opts.color} (must be one of {', '.join(sorted(VALID_AGENT_COLORS))})"
        )
    if opts.role not in EXECUTOR_ROLE_TOOLS:
        raise ValueError(
            f"invalid role: {opts.role} (must be {'|'.join(sorted(EXECUTOR_ROLE_TOOLS))})"
        )

    # 2. Tool scope. A subagent whose `tools:` entries resolve to nothing fails to launch, so
    #    this must never fall through to the free-text placeholder collapse below.
    tools = opts.tools or EXECUTOR_ROLE_TOOLS[opts.role]

    # 3. Reserved-emoji collision (bash: grep -A1 "## Reserved emojis" | tail -1)
    palette_lines = (paths.forge_references_dir() / "color-palette.md").read_text(encoding="utf-8").splitlines()
    reserved_line = ""
    for i, line in enumerate(palette_lines):
        if "## Reserved emojis" in line:
            if i + 1 < len(palette_lines):
                reserved_line = palette_lines[i + 1]
            break
    if reserved_line and opts.emoji in reserved_line:
        raise EmojiCollisionError(
            f"emoji collision: {opts.emoji} is reserved (see color-palette.md)"
        )

    # 4. Personality collision (bash: find skills_dir -maxdepth 2 -name personality.md)
    # -maxdepth 2 finds skills/<dir>/personality.md but NOT skills/<dir>/memory/personality.md
    # (depth 3). Faithful bash quirk: memory/personality.md is missed — preserve it.
    for pmd in paths.skills_dir().glob("*/personality.md"):
        for line in pmd.read_text(encoding="utf-8").splitlines():
            if re.match(rf"^# .*{re.escape(opts.emoji)}", line):
                raise EmojiCollisionError(
                    f"emoji collision: {opts.emoji} is used by another agent"
                )

    # 5. Target paths
    #    agent-def stem uses the hyphenated `exec-<name>-<role>` (flat agents/ dir needs
    #    the `exec-` prefix to disambiguate from advisor defs); memory slug is the bare
    #    `<name>-<role>` (the executors/ parent already scopes it — no surface-prefix).
    slug = f"exec-{opts.chosen_name}-{opts.role}"
    mem_slug = f"{opts.chosen_name}-{opts.role}"
    agent_def = paths.plugin_agents_dir() / f"{slug}.md"
    memory_dir = paths.repo_root() / "agent-memory" / "executors" / mem_slug

    # 6. Dry-run: validate only, no writes
    if dry_run:
        return agent_def, memory_dir

    # 7. Create directories
    agent_def.parent.mkdir(parents=True, exist_ok=True)
    memory_dir.mkdir(parents=True, exist_ok=True)

    # agent-def — literal identity substitutions, then collapse remaining free-text
    # placeholders to a self-introduction stub. The catch-all is character-class-bounded
    # (`[^}]` can't cross a `}}`), so it can't over-match between placeholders and it
    # handles multi-line placeholders; it MUST run AFTER the literal replaces above.
    tmpl = (paths.templates_dir() / "executor-agent.md").read_text(encoding="utf-8")
    rendered = tmpl
    rendered = rendered.replace("{{chosen-name}}", opts.chosen_name)
    rendered = rendered.replace("{{role}}", opts.role)
    rendered = rendered.replace("{{emoji}}", opts.emoji)
    rendered = rendered.replace("{{color}}", opts.color)
    rendered = rendered.replace("{{tools}}", tools)
    rendered = rendered.replace("{{YYYY-MM-DD}}", today)
    rendered = rendered.replace("{{Name}}", opts.chosen_name)
    rendered = rendered.replace("{{Emoji}}", opts.emoji)
    rendered = rendered.replace("{{Role description}}", f"{opts.role} worker")
    rendered = re.sub(r"\{\{[^}]*\}\}", "TBD by self-introduction", rendered)
    snapshot.snapshot_write(agent_def, rendered)

    # MEMORY.md — static heredoc (trailing blank line matches bash <<EOF)
    memory_content = (
        f"# Memory — {opts.chosen_name} (exec-{opts.chosen_name}-{opts.role})\n"
        "\n"
        "> Flaky-ledger style. ≤50 lines hard cap. Only new entries are appended here."
        " Oldest entries pruned manually on overflow.\n"
        "\n"
        "## Burns + wins\n"
        "\n"
    )
    snapshot.snapshot_write(memory_dir / "MEMORY.md", memory_content)

    return agent_def, memory_dir

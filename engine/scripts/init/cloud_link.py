#!/usr/bin/env python3
"""cloud_link.py — give sibling clones in a cloud session the layout an instance has on a computer.

A Claude Code cloud session clones each attached repository side by side:

    <parent>/<code repo>      the project
    <parent>/<DATA repo>      its instance: roster.yaml, agent-memory/, .claude/agents/

The engine looks for DATA at `<code repo>/.conclave` and for hired advisors at
`<code repo>/.claude/agents`. Without the links every advisor is "not in instance registry".

    python3 cloud_link.py --advisor sage-cto       # or --data <DATA clone>

It links the two directories, hides the links from `git status`, installs missing engine
dependencies, and writes ~/.conclave-env. No shell state survives between commands there, so each
command that calls the engine starts with `. ~/.conclave-env`. Running it again changes nothing.

Stdlib-only: it runs before the dependencies exist. On a computer it refuses, because the links it
would replace are the operator's own.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

# Interpreter floor, before the engine import below. See engine/__main__.py for the full note.
if sys.version_info < (3, 11):  # noqa: UP036 — see engine/__main__.py
    sys.stderr.write(
        f"Conclave requires Python 3.11 or newer.\n"
        f"This is Python {sys.version.split()[0]} at {sys.executable}.\n"
        f"Install a newer interpreter (e.g. `uv python install 3.13`) and re-run.\n"
    )
    sys.exit(1)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # engine/scripts
from enginelib.provision import missing_requirements  # noqa: E402

OWN_ENGINE = Path(__file__).resolve().parents[2]  # engine/


class LinkError(Exception):
    """A layout this script must not guess about. The message says what to do."""


def is_data_root(path: Path) -> bool:
    return (path / "roster.yaml").is_file() and (path / "agent-memory").is_dir()


def find_data_roots(start: Path) -> list[Path]:
    """DATA clones in *start*, beside it, or *start* itself. Links are skipped: a linked
    `.conclave` is a clone already counted under its own name."""
    found = {
        child.resolve()
        for base in (start, start.parent)
        for child in base.iterdir()
        if child.is_dir() and not child.is_symlink() and is_data_root(child)
    }
    if is_data_root(start):
        found.add(start.resolve())
    return sorted(found)


def choose_data_root(roots: list[Path], advisor: str | None) -> Path:
    if not roots:
        raise LinkError("no DATA repository found here: attach it to the session, or pass --data")
    if len(roots) == 1:
        return roots[0]
    hired = [r for r in roots if advisor and (r / ".claude" / "agents" / f"{advisor}.md").is_file()]
    # Forge ships in every instance, so a definition of it in one says nothing about the others.
    if len(hired) == 1 and advisor != "forge-chro":
        return hired[0]
    fits = hired if hired and advisor != "forge-chro" else roots
    with_code = [r for r in fits if (r.parent / main_repo(r)).is_dir()]
    if len(with_code) == 1:
        return with_code[0]
    names = ", ".join(str(r) for r in (with_code or fits))
    raise LinkError(f"more than one instance fits: {names}. Pass --data with the one you mean")


def main_repo(data: Path) -> str:
    """`github.main_repo` of roster.yaml, read without PyYAML."""
    match = re.search(
        r"^\s+main_repo:\s*[\"']?([\w.-]+)", (data / "roster.yaml").read_text(encoding="utf-8"), re.M
    )
    if not match or match.group(1) in ("null", "~"):
        raise LinkError(f"{data / 'roster.yaml'} names no github.main_repo: pass --code")
    return match.group(1)


def link(target: str, at: Path) -> bool:
    """Point *at* at *target*. True when something changed. Never replaces what a clone holds."""
    if at.is_symlink():
        if os.readlink(at) == target:
            return False
        if at.exists():
            raise LinkError(f"{at} already links to {os.readlink(at)}: nothing changed")
        at.unlink()
    elif at.exists():
        raise LinkError(f"{at} is a real file or directory, not a link: nothing changed")
    at.symlink_to(target)
    return True


def hide_from_git(code: Path, names: list[str]) -> None:
    """A `.conclave/` ignore rule matches a directory, not a link, so list the links locally."""
    out = subprocess.run(
        ["git", "rev-parse", "--git-path", "info/exclude"], cwd=code, capture_output=True, text=True
    )
    if out.returncode != 0:
        return
    exclude = (code / out.stdout.strip()).resolve()
    present = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    missing = [f"/{n}" for n in names if f"/{n}" not in present.splitlines()]
    if missing:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        head = present if not present or present.endswith("\n") else present + "\n"
        exclude.write_text(head + "\n".join(missing) + "\n", encoding="utf-8")


def install(requirements: list[str]) -> str:
    """Install into the interpreter that runs this. Returns the error, or ""."""
    cmd = [sys.executable, "-m", "pip", "install", "--quiet"]
    if sys.prefix == sys.base_prefix:
        cmd.append("--break-system-packages")
    out = subprocess.run([*cmd, *requirements], capture_output=True, text=True)
    return "" if out.returncode == 0 else (out.stderr.strip()[-500:] or "pip failed")


def env_text(engine: Path, data: Path, code: Path) -> str:
    values = {
        "CONCLAVE_ENGINE_ROOT": engine,
        "CONCLAVE_AI_ROOT": data,
        "CLAUDE_PROJECT_DIR": code,
        "PYTHONPATH": engine / "scripts",
    }
    return "".join(f"export {k}={shlex.quote(str(v))}\n" for k, v in values.items())


def run(args: argparse.Namespace) -> int:
    data = Path(args.data).resolve() if args.data else choose_data_root(
        find_data_roots(Path.cwd()), args.advisor)
    if not is_data_root(data):
        raise LinkError(f"{data} is not a DATA root: it needs roster.yaml and agent-memory/")
    code = Path(args.code).resolve() if args.code else data.parent / main_repo(data)
    if not code.is_dir():
        raise LinkError(f"{code} is missing: attach that repository to the session, or pass --code")

    link(os.path.relpath(data, code), code / ".conclave")
    link(".conclave/.claude", code / ".claude")
    hide_from_git(code, [".conclave", ".claude"])

    # Conclave's own instance works on the engine it has checked out, not on the installed plugin.
    checkout = code / "engine"
    engine = checkout if (checkout / "scripts" / "lifecycle" / "session_init.py").is_file() else OWN_ENGINE
    env_file = Path.home() / ".conclave-env"
    env_file.write_text(env_text(engine, data, code), encoding="utf-8")

    needed = missing_requirements()
    error = install(needed) if needed else ""
    if error:
        print(f"cloud-link: could not install {', '.join(needed)}: {error}", file=sys.stderr)
        return 1
    print(f"cloud-link: {code} ← {data}, engine {engine}")
    print(f"cloud-link: start every engine command with `. {env_file}`")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cloud_link.py", description="Link cloud clones into one instance.")
    parser.add_argument("--advisor", help="pick the instance that hired this advisor")
    parser.add_argument("--data", help="path of the DATA clone")
    parser.add_argument("--code", help="path of the project clone")
    args = parser.parse_args(argv)
    if os.environ.get("CLAUDE_CODE_REMOTE") != "true":
        print("cloud-link: not a cloud session, nothing to do")
        return 0
    try:
        return run(args)
    except LinkError as exc:
        print(f"cloud-link: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

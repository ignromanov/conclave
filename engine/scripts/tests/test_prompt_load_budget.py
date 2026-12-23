"""A lifecycle command's size is what a session pays, imports included.

A command file is a small part of what it costs: `!`cat …`` lines splice whole contracts in front of
it. Measured 2026-12-23 before the diet, `/conclave:start` delivered 98 702 characters from a body of
26 853, and `/conclave:done` another 103 773, mostly the same contracts again. Nothing counted it:
`audit bloat` caps protocols and advisor skills by their own line count and never read `commands/`.

`/conclave:start` is light on purpose (spec 125): it loads what choosing a task needs, and the contracts
arrive with `/conclave:processing`. A contract imported back into start is paid for by every quick question.

The ceilings sit ~15% above the measured size. Raising one is allowed and is a decision: first ask
whether the new text is an instruction, or the history of one. History belongs in git and the issue.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
COMMANDS = REPO / "commands"
CONTRACTS = REPO / "skills" / "advisor-contracts" / "references"

_IMPORT = re.compile(r"^!`cat \$\{CLAUDE_PLUGIN_ROOT\}/(\S+?)`", re.M)

#: Characters delivered into the session, body plus imports.
LOAD_CEILING = {
    "start": 8_500,
    "done": 40_000,
    "triage": 19_000,
    "processing": 39_000,
    "feedback": 9_500,
    "handoff": 7_500,
    "retro": 6_000,
    "forge": 5_000,
    "init": 3_000,
    "hire": 1_500,
}
CONTRACT_CEILING = 13_000


def delivered(text: str) -> int:
    return len(text) + sum(
        len((REPO / rel).read_text(encoding="utf-8")) for rel in _IMPORT.findall(text)
    )


def test_every_command_has_a_ceiling():
    assert {p.stem for p in COMMANDS.glob("*.md")} == set(LOAD_CEILING)


@pytest.mark.parametrize("name", sorted(LOAD_CEILING))
def test_a_command_stays_inside_its_load_budget(name):
    size = delivered((COMMANDS / f"{name}.md").read_text(encoding="utf-8"))
    assert size <= LOAD_CEILING[name], (
        f"/conclave:{name} delivers {size} characters, ceiling {LOAD_CEILING[name]}"
    )


def test_no_contract_outgrows_its_ceiling():
    fat = {p.name: n for p in CONTRACTS.glob("*.md")
           if (n := len(p.read_text(encoding="utf-8"))) > CONTRACT_CEILING}
    assert not fat, f"contracts over {CONTRACT_CEILING} characters: {fat}"


def test_the_measure_counts_imports_and_not_only_the_body():
    text = (COMMANDS / "processing.md").read_text(encoding="utf-8")
    assert _IMPORT.findall(text), "no import parsed — the budget would be measuring the body alone"
    assert delivered(text) > 2 * len(text)


def test_the_light_start_keeps_the_rules_whose_breach_is_expensive():
    """Their contracts load later, and the ceiling pushes toward cutting text from start."""
    text = " ".join((COMMANDS / "start.md").read_text(encoding="utf-8").split())
    assert "`-R <owner>/<repo>`" in text, "a private task can land in the public repository"
    assert "Only the operator's word in chat approves" in text
    assert "Invoke `/conclave:processing` **before the first change**" in text

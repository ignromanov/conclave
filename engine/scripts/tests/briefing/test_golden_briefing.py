"""The regression net that makes `collect()` extraction safe (plan 057 §4, T4).

Extraction has exactly one invariant: **the rendered briefing does not change.** Every
remaining task in plan 057 rewrites a `build()` into a formatter over a new `collect()`,
and until this file existed there was no instrument that would notice a row going
missing. The suite ran 2401 green with any such error in it.

WHY IT RENDERS THROUGH `render.build`, WHICH HAS NO PRODUCTION CALLER

Production is `engine/cmd/briefing.py` -> `briefing/__main__.py:main` -> `render_content`.
`render.build` is a second, test-only composition of the same 15 scans, and hanging a
golden on it would protect a path nothing ships through — except that
`test_dispatch_parity.py` holds the two dispatch literals byte-identical in keys and
order. The division is deliberate: parity keeps the two compositions equal, this file
keeps the scan outputs stable, and together they cover production. Delete the parity
gate and this net silently narrows to a path nobody runs.

WHY THE GOLDENS' PROVENANCE IS NOT THIS BRANCH

Captured by rendering the frozen instance against a worktree pinned at `e395235` —
master, before any of plan 057's commits. Capturing from the tree being edited verifies
nothing (session 2026-08-18), and this instance has shipped that mistake. The current
branch reproduces both files byte-for-byte, which is how the five 057 commits were shown
to be additive rather than merely believed to be.

REGENERATING: `CONCLAVE_UPDATE_GOLDEN=1 pytest <this file>` rewrites both files. Read the
diff before committing it — a golden regenerated to make a red test green is a deleted
test with extra steps.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from briefing import render
from briefing.scans import ScanCtx
from tests.briefing.synthetic_instance import ALPHA, BETA
from tests.briefing.synthetic_instance import build as build_instance

_GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
_INSTANCE_TOKEN = "<INSTANCE>"


@pytest.fixture
def frozen_instance(tmp_path, monkeypatch):
    """The frozen tree, with every resolver the render reaches pinned to it.

    All three env vars are set explicitly rather than inherited. `CONCLAVE_ENGINE_ROOT`
    decides where the briefing template is found (CODE); `CONCLAVE_AI_ROOT` decides the
    absolute `hot.md` path that `render._hot_footer` interpolates into the body (DATA);
    `CLAUDE_PROJECT_DIR` is popped because `_agents_dir_for` consults it first and an
    ambient export would point a roster walk at the operator's live tree.

    The chdir is load-bearing, not tidiness: `current_work` runs `git log` against
    `repo_root`, and left alone it would shell into the real checkout and put its commit
    log in the golden. It no longer covers `code_repo`, which since #314 derives the code
    repo from the DATA root instead of the process cwd — that section renders the
    placeholder here because `tmp_path` is not inside a git repository, which is a
    property of the frozen tree rather than of where the test happens to stand.
    """
    instance = build_instance(tmp_path / "instance")
    # parents: [0]=tests/briefing [1]=tests [2]=scripts [3]=engine. The var names the
    # engine/ DIR; one segment too high resolves shipped assets into a sibling of the
    # checkout, and enginelib.paths raises EngineRootMismatchWarning saying so (GH#232).
    engine_root = Path(__file__).resolve().parents[3]
    monkeypatch.setenv("CONCLAVE_ENGINE_ROOT", str(engine_root))
    monkeypatch.setenv("CONCLAVE_AI_ROOT", str(instance))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(instance)
    return instance


def _ctx(instance: Path, advisor: str) -> ScanCtx:
    """A ScanCtx over the frozen instance.

    Assembled here rather than via `briefing.paths` because the fixture's tree is not
    laid out as a `.conclave` sibling pair; the fields are the same ones
    `briefing/__main__.py:120-138` fills, in the same roles.
    """
    return ScanCtx(
        advisor=advisor,
        short_name=advisor.split("-")[0],
        repo_root=instance,
        decisions_dir=instance / "agent-memory" / "advisors" / "decisions",
        sessions_dir=instance / "agent-memory" / "advisors" / "sessions",
        mentions_dir=instance / "agent-memory" / "advisors" / "mentions",
        gh_cache_dir=instance / "agent-memory" / "gh-cache",
        personality_path=instance / ".claude" / "skills" / f"team.{advisor}" / "memory"
        / "personality.md",
        project_root=instance,
        plans_dir=instance / ".claude" / "plans",
    )


def _normalise(text: str, instance: Path) -> str:
    """Blank the wall-clock stamp and tokenise the instance path.

    BOTH spellings of the path are replaced, resolved first. On macOS `/tmp` is a
    symlink to `/private/tmp`, and `render._hot_footer` interpolates
    `hot_md_path()`, which resolves it — so a fixture rooted under `/tmp` renders
    `/private/tmp/...` while `str(tmp_path)` says `/tmp/...`. Replacing only the
    unresolved form leaves a one-line diff that looks like a real divergence and is
    not; that is exactly how this comparison first failed.
    """
    text = render._normalize_for_compare(text)  # noqa: SLF001
    for spelling in (str(instance.resolve()), str(instance)):
        text = text.replace(spelling, _INSTANCE_TOKEN)
    return text


def _render(instance: Path, advisor: str, tmp_path: Path) -> str:
    """Render one briefing and normalise the two parts that cannot be frozen.

    `generated_at` is a wall-clock stamp; the hot.md footer carries the instance's
    ABSOLUTE path. Both are normalised rather than removed — a golden that drops them
    would stop noticing if the stamp or the footer disappeared entirely.
    """
    out = tmp_path / f"{advisor}.rendered"
    render.build(_ctx(instance, advisor), out)
    return _normalise(out.read_text(encoding="utf-8"), instance)


@pytest.mark.parametrize("advisor", [ALPHA, BETA])
def test_the_rendered_briefing_is_unchanged(frozen_instance, tmp_path, advisor):
    rendered = _render(frozen_instance, advisor, tmp_path)
    golden_path = _GOLDEN_DIR / f"{advisor}.md"

    if os.environ.get("CONCLAVE_UPDATE_GOLDEN") == "1":
        golden_path.write_text(rendered, encoding="utf-8")
        pytest.skip(f"golden regenerated: {golden_path.name}")

    assert golden_path.is_file(), (
        f"{golden_path} is missing — regenerate with CONCLAVE_UPDATE_GOLDEN=1 and READ "
        "the diff; a golden created to make a red test green is a deleted test"
    )
    assert rendered == golden_path.read_text(encoding="utf-8"), (
        f"the rendered briefing for {advisor} differs from its golden. If the change is "
        "intended, regenerate with CONCLAVE_UPDATE_GOLDEN=1 and put the diff in the commit."
    )


# ---------------------------------------------------------------------------
# The net's intent, asserted separately from the byte comparison
# ---------------------------------------------------------------------------
#
# A golden file records WHAT the output is and says nothing about WHY that output is
# correct. Regenerated carelessly it happily records a defect. These three tests are
# the properties the fixture was built to expose, stated so they survive a regeneration.


def test_a_p0_on_one_advisor_is_visible_to_the_other(frozen_instance, tmp_path):
    """The executed defect of plan 057 §2, fixed in GH#269 — and its inversion held here.

    This test used to assert the defect: `p0.py` was titled "Global p0 blockers" and read
    exactly one advisor's cache, so the only p0 in this tree (beta's) was invisible to
    alpha and the same instance answered the question two ways at the same instant. It
    was written as the CURRENT behaviour with a note saying it is what must be edited when
    the scan is fixed. This is that edit.

    Kept at the RENDERED level rather than deleted in favour of the unit tests in
    `test_global_p0_is_global.py`: those call `p0.build` directly, and a section that is
    correct in isolation but unwired from the dispatch table renders nothing at all.
    """
    alpha = _render(frozen_instance, ALPHA, tmp_path)
    beta = _render(frozen_instance, BETA, tmp_path)
    assert "#202" in beta, "beta's own p0 vanished from beta's briefing"
    assert "#202" in alpha, (
        "alpha cannot see beta's p0 — the section is titled global and is not; if a "
        "filter was narrowed deliberately, the heading has to change in the same commit"
    )


def test_each_advisors_briefing_scopes_handoffs_and_discloses_others(frozen_instance, tmp_path):
    """GH#272: `interrupted.py` lists only handoffs for the active advisor and discloses others."""
    alpha_handoff = "2026-01-05-beta-coo-to-alpha-cto-resume.md"
    beta_handoff = "2026-01-06-alpha-cto-to-beta-coo-followup.md"

    alpha_rendered = _render(frozen_instance, ALPHA, tmp_path)
    assert alpha_handoff in alpha_rendered
    assert beta_handoff not in alpha_rendered
    assert "+1 open handoff(s) for other advisors" in alpha_rendered

    beta_rendered = _render(frozen_instance, BETA, tmp_path)
    assert beta_handoff in beta_rendered
    assert alpha_handoff not in beta_rendered
    assert "+1 open handoff(s) for other advisors" in beta_rendered


def test_a_retired_owner_id_lands_on_neither_advisor(frozen_instance, tmp_path):
    """GH#253: three predicates answer "does this spec belong to advisor X" and disagree.

    Spec 013 is owned by `forge`, a retired id that `_specfm` maps to `forge-chro` —
    who is on neither advisor's roster here. It must therefore appear in neither
    briefing. If a predicate change makes it appear in one, that is the disagreement
    GH#253 describes, arriving as a diff instead of as a surprise.
    """
    for advisor in (ALPHA, BETA):
        rendered = _render(frozen_instance, advisor, tmp_path)
        assert "013" not in rendered, f"spec 013 (owner: forge) surfaced under {advisor}"


@pytest.mark.parametrize("advisor", [ALPHA, BETA])
def test_the_production_entrypoint_renders_the_same_briefing(frozen_instance, advisor):
    """`briefing/__main__.py:main` — what `engine briefing build` actually runs.

    The parity gate holds the two dispatch DICTS equal, statically. It says nothing
    about the rest of the divergence: production builds its own `ScanCtx` from
    `briefing.paths` + `enginelib.advisors.personality_path` (__main__.py:120-138),
    gates the advisor against the on-disk registry, and resolves its own output path,
    while `render.build` is handed a ctx it never constructs. A resolver drifting
    inside that construction would leave the parity gate green, the golden above
    green, and production broken — so the claim "this net covers production" is
    asserted here directly rather than inferred from composition.

    Measured 2026-09-09 on this fixture: byte-identical to the `render.build` render.
    """
    from briefing.__main__ import main as briefing_main

    assert briefing_main([advisor]) == 0, "the production entry point refused the advisor"
    written = (
        frozen_instance / "agent-memory" / "advisors" / "briefings" / f"{advisor}.md"
    )
    assert written.is_file(), f"{written} was not written"
    rendered = _normalise(written.read_text(encoding="utf-8"), frozen_instance)
    assert rendered == (_GOLDEN_DIR / f"{advisor}.md").read_text(encoding="utf-8"), (
        f"the production path renders {advisor}'s briefing differently from the golden"
    )

"""What eight advisors tripped over while making their looks (feedback of 2026-12-23)."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from enginelib.board import BoardStore
from enginelib.board.personality_avatar import find_avatar_yaml_path
from enginelib.board.registry import ensure_project_meta
from enginelib.board.state import CANONICAL_STATES
from tests.board.sample_look import recipe
from tests.board.test_board_safety import _item, _project
from tests.cmd.helpers import run_engine

SKILL = Path(__file__).resolve().parents[4] / "skills" / "advisor-board" / "SKILL.md"
WIDE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 150"><rect width="9" height="9"/></svg>'


def test_a_narrower_drawing_gets_a_lower_place(tmp_path: Path) -> None:
    """The room keeps a drawing's proportions, so a stale height warned of overlaps nobody saw."""
    store = BoardStore(tmp_path)
    above, _ = store.pin_item("kai-cto", _item(kind="sketch_svg", frame="sticker", body=WIDE))
    below, _ = store.pin_item("kai-cto", _item(kind="sketch_svg", frame="sticker", body=WIDE))
    rect, _ = store.place("kai-cto", above.id, {"x": 900, "y": 300, "w": 100})
    assert rect.h == 75
    _, warnings = store.place("kai-cto", below.id, {"x": 900, "y": 380, "w": 100})
    assert warnings == []
    rect, _ = store.place("kai-cto", above.id, {"w": 120, "h": 200})
    assert rect.h == 200  # a height you name is yours
    rect, _ = store.place("kai-cto", above.id, {"x": 40})
    assert rect.h == 200


def test_assign_keeps_the_name_the_pack_gives_itself(tmp_path: Path) -> None:
    root = _project(tmp_path, "kai-cto")
    pack = root / "agent-memory" / "advisors" / "avatars" / "kai-cto"
    pack.mkdir(parents=True)
    (pack / "idle.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 360"><circle r="9"/></svg>')
    (pack / "avatar.yaml").write_text(
        "id: kai-heron\ndisplay_name: Heron\nformat: svg\nstates: {idle: idle.svg}\n")
    r = run_engine("avatar", "assign", "--advisor", "kai-cto", "--custom", str(pack),
                   env={"CONCLAVE_AI_ROOT": str(root)})
    assert r.returncode == 0, r.stderr
    saved = yaml.safe_load(Path(r.stdout.strip()).read_text())
    assert (saved["id"], saved["display_name"]) == ("kai-heron", "Heron")


def test_room_link_opens_one_board(tmp_path: Path) -> None:
    root = _project(tmp_path, "kai-cto")
    env = {"CONCLAVE_AI_ROOT": str(root), "CONCLAVE_ROOM_HOME": str(tmp_path / "room")}
    r = run_engine("room", "link", "--advisor", "kai-cto", env=env)
    project = ensure_project_meta(root).project_id
    assert r.stdout.strip() == f"http://127.0.0.1:8420/#focus={project}/kai-cto", r.stderr
    assert run_engine("room", "link", "--advisor", "kia-cto", env=env).returncode == 1


def test_the_skill_lists_every_state_a_pack_may_draw() -> None:
    line = next(ln for ln in SKILL.read_text(encoding="utf-8").splitlines()
                if ln.startswith("The 16 states:"))
    assert set(re.findall(r"`([a-z]+)`", line.split(". Before")[0])) == set(CANONICAL_STATES)


def _drawing(color: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 360"><defs><linearGradient id="a">'
        f'<stop offset="0" stop-color="{color}"/></linearGradient></defs>'
        '<rect width="240" height="360" fill="url(#a)"/></svg>'
    )


def test_three_drafts_are_shown_before_there_is_an_avatar(tmp_path: Path) -> None:
    root = _project(tmp_path, "kai-cto")
    drafts = [tmp_path / "1.svg", tmp_path / "2.svg", tmp_path / "3.yaml"]
    drafts[0].write_text(_drawing("#ff0000"))
    drafts[1].write_text(_drawing("#0000ff"))
    drafts[2].write_text(yaml.safe_dump(recipe()))
    flags = [part for draft in drafts for part in ("--option", str(draft))]
    r = run_engine("avatar", "render", "--advisor", "kai-cto", "--format", "svg", *flags,
                   env={"CONCLAVE_AI_ROOT": str(root)})
    assert r.returncode == 0, r.stderr
    out = Path(r.stdout.strip())
    sheet = out.read_text()
    assert out.name == "kai-cto-options.svg" and sheet.count("<image ") == 3
    assert [f">{n}</text>" in sheet for n in (1, 2, 3)] == [True] * 3
    assert 'id="a"' not in sheet, "ids of one draft must not reach another"
    assert not find_avatar_yaml_path("kai-cto", root).exists(), "showing drafts assigns nothing"


def test_a_draft_the_room_would_refuse_is_not_shown(tmp_path: Path) -> None:
    root = _project(tmp_path, "kai-cto")
    bad = tmp_path / "1.svg"
    bad.write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>')
    r = run_engine("avatar", "render", "--advisor", "kai-cto", "--option", str(bad),
                   env={"CONCLAVE_AI_ROOT": str(root)})
    assert r.returncode != 0 and str(bad) in r.stderr

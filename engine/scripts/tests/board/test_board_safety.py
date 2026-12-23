"""Task 8: nothing on a board disappears without a word."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from enginelib.board import BoardDamagedError, BoardItem, BoardStore, format_iso
from enginelib.board import store as store_module
from enginelib.board.models import AvatarRef, BoardTheme
from enginelib.board.personality_avatar import (
    find_avatar_yaml_path,
    resolve_advisor_avatar_readonly,
    write_avatar_file,
)
from enginelib.board.registry import RoomRegistry, ensure_project_meta, project_meta_path
from enginelib.board.validators import validate_sketch_svg, validate_svg_fragment
from tests.board.sample_look import recipe
from tests.cmd.helpers import run_engine

T0 = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
TOKEN = "ghp_" + "a1B2" * 8


def _item(now: datetime = T0, **fields) -> BoardItem:
    ts = format_iso(now)
    return BoardItem(**{"id": "", "title": "Note", "created_at": ts, "updated_at": ts, **fields})


def _pin(store: BoardStore, now: datetime = T0, **fields) -> BoardItem:
    return store.pin_item("kai-cto", _item(now, **fields), now=now)[0]


def _project(tmp_path: Path, *advisors: str) -> Path:
    root = tmp_path / "proj" / ".conclave"
    root.mkdir(parents=True)
    (root / "roster.yaml").write_text("project:\n  name: Demo\n", encoding="utf-8")
    for advisor in advisors:
        skill = root / ".claude" / "skills" / f"conclave-{advisor}"
        (skill / "memory").mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: conclave-{advisor}\n---\n", encoding="utf-8")
        (skill / "memory" / "personality.md").write_text(
            f"# {advisor}\n\n| **Name** | {advisor} |\n| **Role** | CTO |\n", encoding="utf-8"
        )
    return root


def test_bad_color_patch_is_refused_and_board_survives(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    kept = _pin(store, scope="permanent")
    with pytest.raises(ValueError, match="color"):
        store.edit_item("kai-cto", kept.id, {"color": "zzz"})
    with pytest.raises(ValueError, match="accent"):
        store.set_theme("kai-cto", accent="red")
    assert [it.id for it in store.list_items("kai-cto", now=T0)] == [kept.id]


@pytest.mark.parametrize("which", ["durable_path", "session_path"])
def test_damaged_board_refuses_every_write_and_keeps_bytes(tmp_path: Path, which: str) -> None:
    store = BoardStore(tmp_path)
    tracked = _pin(store, scope="permanent")
    _pin(store)
    path = getattr(store, which)("kai-cto")
    broken = b"<<<<<<< HEAD\n" + path.read_bytes()
    path.write_bytes(broken)

    writes = [
        lambda: _pin(store),
        lambda: store.edit_item("kai-cto", tracked.id, {"title": "x"}),
        lambda: store.unpin_item("kai-cto", tracked.id),
        lambda: store.demote_item("kai-cto", tracked.id),
        lambda: store.place("kai-cto", tracked.id, {"x": 5}),
        lambda: store.set_theme("kai-cto", motto="x"),
        lambda: store.add_comment("kai-cto", tracked.id, by="lumen-cro", body="x"),
        lambda: store.purge_item("kai-cto", tracked.id, reason="x"),
    ]
    for write in writes:
        with pytest.raises(BoardDamagedError, match=path.name):
            write()
    assert path.read_bytes() == broken
    assert path.name in (store.load_merged("kai-cto").damaged or "")
    assert not any(ev.event == "purge" for ev in store.read_archive("kai-cto"))


def test_ensure_board_does_not_replace_a_conflicted_file(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    path = store.durable_path("kai-cto")
    path.parent.mkdir(parents=True)
    path.write_text("<<<<<<< HEAD", encoding="utf-8")
    with pytest.raises(BoardDamagedError):
        store.ensure_board("kai-cto")
    assert path.read_text(encoding="utf-8") == "<<<<<<< HEAD"


def test_damaged_registry_and_project_meta_refuse_write_and_keep_bytes(tmp_path: Path) -> None:
    root = _project(tmp_path)
    registry = RoomRegistry(home=tmp_path / "room")
    registry.register_project(root)
    registry.path.write_text("{truncated", encoding="utf-8")
    with pytest.raises(BoardDamagedError):
        registry.register_project(root)
    with pytest.raises(BoardDamagedError):
        registry.record_session("prj_x", "kai-cto", "s1")
    assert registry.path.read_text(encoding="utf-8") == "{truncated"
    assert registry.list_projects() == []

    project_meta_path(root).write_text("{truncated", encoding="utf-8")
    with pytest.raises(BoardDamagedError):
        ensure_project_meta(root)
    assert project_meta_path(root).read_text(encoding="utf-8") == "{truncated"


def test_replace_renews_expiry_and_keeps_color_tags_and_place(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    old = _pin(store, color="rose", tags=["status"], kind="checklist",
               checklist=[{"text": "old", "done": False}])
    place = store.load_merged("kai-cto", now=T0).positions[old.id]
    later = T0 + timedelta(days=6)
    new, _ = store.pin_item("kai-cto", _item(later, title="Today"), replace_id=old.id, now=later)

    assert new.id == old.id
    assert new.expires_at == format_iso(later + timedelta(days=7))
    assert (new.color, new.tags, new.kind) == ("rose", ["status"], "checklist")
    assert new.checklist is None and new.created_at == old.created_at
    after = T0 + timedelta(days=8)
    assert store.prune_expired("kai-cto", now=after) == []
    assert store.load_merged("kai-cto", now=after).positions[old.id] == place
    with pytest.raises(ValueError, match="promote"):
        store.pin_item("kai-cto", _item(scope="permanent"), replace_id=old.id, now=later)


@pytest.mark.parametrize("verb, scope", [("promote_item", "session"), ("demote_item", "permanent")])
def test_promote_and_demote_survive_failed_second_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verb: str, scope: str
) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store, scope=scope, body="precious")
    real, calls = store_module.atomic_write_json, []

    def second_fails(path: Path, payload: dict) -> None:
        calls.append(path)
        if len(calls) == 2:
            raise OSError("disk full")
        real(path, payload)

    monkeypatch.setattr(store_module, "atomic_write_json", second_fails)
    with pytest.raises(OSError):
        getattr(store, verb)("kai-cto", item.id, now=T0)
    monkeypatch.undo()

    assert len(calls) == 2
    assert [it.body for it in store.list_items("kai-cto", now=T0)] == ["precious"]
    store.unpin_item("kai-cto", item.id, now=T0)
    assert store.list_items("kai-cto", now=T0) == []  # the leftover copy does not come back


def test_mistyped_advisor_does_not_create_a_board(tmp_path: Path) -> None:
    root = _project(tmp_path, "kai-cto")
    env = {"CONCLAVE_AI_ROOT": str(root), "CONCLAVE_ROOM_HOME": str(tmp_path / "room")}
    for args in (["pin", "--body", "x"], ["unpin", "nope"], ["state", "waiting"], ["init"]):
        r = run_engine("board", *args, "--advisor", "kia-cto", env=env)
        assert r.returncode == 1 and "kia-cto" in r.stderr, args
    store = BoardStore(root)
    for verb in (store.unpin_item, store.promote_item, store.demote_item):
        with pytest.raises(KeyError):
            verb("kia-cto", "nope")
    assert store.list_boards() == []


def test_unknown_fields_survive_rewrite(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store, scope="permanent")
    path = store.durable_path("kai-cto")
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["theme"]["glow"] = "soft"
    raw["items"][0]["mood"] = "calm"
    path.write_text(json.dumps(raw), encoding="utf-8")

    store.set_theme("kai-cto", motto="New")
    store.edit_item("kai-cto", item.id, {"title": "New"})
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert (raw["theme"]["glow"], raw["items"][0]["mood"]) == ("soft", "calm")


def test_secret_is_refused_in_every_text_field(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store)
    svg = f'<svg viewBox="0 0 9 9"><text>{TOKEN}</text></svg>'
    attempts = [
        lambda: _pin(store, title=TOKEN),
        lambda: _pin(store, tags=[TOKEN]),
        lambda: _pin(store, checklist=[{"text": TOKEN}]),
        lambda: _pin(store, kind="sketch_svg", body=svg),
        lambda: store.set_theme("kai-cto", motto=TOKEN),
        lambda: store.set_theme("kai-cto", backdrop_svg=svg),
        lambda: store.ensure_board("lumen-cro", motto=TOKEN),
        lambda: store.set_expressive_state("kai-cto", "waiting", TOKEN),
        lambda: store.add_comment("kai-cto", item.id, by="lumen-cro", body=TOKEN),
        lambda: store.purge_item("kai-cto", item.id, reason=TOKEN),
    ]
    for attempt in attempts:
        with pytest.raises(ValueError, match="secret"):
            attempt()
    assert not any(TOKEN in p.read_text() for p in tmp_path.rglob("*") if p.is_file())


def test_purge_scrubs_tags_comments_and_log_and_warns_about_git(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item = _pin(store, title="leak-title", body="leak-body", tags=["leak-tag"])
    store.add_comment("kai-cto", item.id, by="lumen-cro", body="leak-comment")
    store.promote_item("kai-cto", item.id)
    with store.events_path("kai-cto").open("a", encoding="utf-8") as fh:
        fh.write(f'{{"item_id": "{item.id}", torn line\n')

    result = store.purge_item("kai-cto", item.id, reason="client name")
    left = "".join(p.read_text() for p in tmp_path.rglob("*") if p.is_file())
    assert "leak-" not in left
    assert "torn line" in left
    assert any("git history" in w for w in result.warnings)
    assert any("unreadable log" in w for w in result.warnings)


def test_purge_of_unknown_item_is_an_error_not_a_tombstone(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    _pin(store)
    with pytest.raises(KeyError, match="nothing purged"):
        store.purge_item("kai-cto", "itm_typo", reason="x")
    assert not any(ev.event == "purge" for ev in store.read_archive("kai-cto"))


def test_refreshed_card_that_burns_unseen_is_counted(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    card = _pin(store)
    store.mark_viewed("kai-cto", now=T0 + timedelta(days=1))
    later = T0 + timedelta(days=2)
    store.pin_item("kai-cto", _item(later, title="news"), replace_id=card.id, now=later)
    store.prune_expired("kai-cto", now=later + timedelta(days=8))
    assert store.load_merged("kai-cto").expired_unread_count == 1


@pytest.mark.parametrize("broken", [
    "recipe: {hair: [unclosed",
    "format: modular_svg\nrecipe:\n  hair: mohawk-xxl\n",
    "format: hologram\n",
    "format: modular_svg\n",
    "format: modular_svg\ncustom_layers:\n  - layer: tail\n",
    "- just\n- a list\n",
])
def test_bad_avatar_yaml_is_kept_reported_and_harms_no_teammate(
    tmp_path: Path, broken: str
) -> None:
    root = _project(tmp_path, "kai-cto", "lumen-cro")
    path = find_avatar_yaml_path("lumen-cro", root)
    path.write_text(broken, encoding="utf-8")

    ref, _ = resolve_advisor_avatar_readonly("lumen-cro", root)
    assert ref.error and "avatar.yaml" in ref.error and ref.recipe is None
    healthy = AvatarRef(recipe=recipe())
    write_avatar_file("kai-cto", root, healthy)
    assert resolve_advisor_avatar_readonly("kai-cto", root)[0].error is None
    with pytest.raises(BoardDamagedError):
        write_avatar_file("lumen-cro", root, healthy)
    assert path.read_text(encoding="utf-8") == broken


def test_avatar_init_override_keeps_the_rest_of_the_look(tmp_path: Path) -> None:
    root = _project(tmp_path, "kai-cto")
    env = {"CONCLAVE_AI_ROOT": str(root)}
    base = ("avatar", "init", "--advisor", "kai-cto")
    whole = [f"--{k.replace('_', '-')}={v}" for k, v in recipe(hair="bald", accent="#123456").items()]
    r = run_engine(*base, *whole, env=env)
    assert r.returncode == 0, r.stderr
    layer = tmp_path / "cape.svg"
    layer.write_text('<path d="M0 0h9" fill="{{accent}}"/>', encoding="utf-8")
    r = run_engine("avatar", "layer-add", "--advisor", "kai-cto", "--layer", "torso",
                   "--file", str(layer), env=env)
    assert r.returncode == 0, r.stderr
    assert run_engine(*base, "--prop", "compass", env=env).returncode == 0

    ref, _ = resolve_advisor_avatar_readonly("kai-cto", root)
    assert ref.recipe is not None
    assert (ref.recipe["hair"], ref.recipe["accent"], ref.recipe["prop"]) == (
        "bald", "#123456", "compass")
    assert [spec.file for spec in ref.custom_layers] == ["avatar-layers/cape.svg"]


def test_advisor_create_makes_no_avatar(tmp_path: Path) -> None:
    root = tmp_path / "data"
    root.mkdir()
    r = run_engine("advisor", "create", "--id", "iris-cto", "--role", "CTO", "--color", "cyan",
                   env={"CONCLAVE_AI_ROOT": str(root)})
    assert r.returncode == 0, r.stderr
    assert list(root.rglob("personality.md"))
    assert not list(root.rglob("avatar*"))


def test_reset_look_is_bare_and_keeps_the_notes(tmp_path: Path) -> None:
    store = BoardStore(_project(tmp_path, "kai-cto"))
    note = _pin(store)
    store.set_theme("kai-cto", surface="cork", motto="Old", now=T0)
    store.set_theme("kai-cto", reset=True, now=T0)
    view = store.load_merged("kai-cto", now=T0)
    assert view.theme == BoardTheme()
    assert [it.id for it in view.items] == [note.id]
    logged = store.read_archive("kai-cto")
    assert any((ev.before or {}).get("theme", {}).get("motto") == "Old" for ev in logged)


@pytest.mark.parametrize("bad", [
    '<image href="//evil.example/a.png"/>',
    '<use href="data:image/svg+xml,x"/>',
    '<a href="java&#115;cript:x()"><path d="M0 0"/></a>',
    '<rect fill="url(//evil.example/x)"/>',
    '<rect fill="u\\72l(//evil.example/x)"/>',
    '<rect mask="image-set(x)"/>',
    '<rect style="fill:red"/>',
    "<style>*{}</style>",
    "<foreignObject/>",
    '<rect onload="x()"/>',
    "<rect>",
    '<!--><path onload="x()"/>-->',
    "<title><path/></title>",
])
def test_svg_allow_list_refuses(bad: str) -> None:
    assert validate_svg_fragment(bad)
    assert validate_sketch_svg(f'<svg viewBox="0 0 9 9">{bad}</svg>')


def test_svg_allow_list_accepts_what_advisors_draw() -> None:
    drawing = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><!-- sky --><defs>'
        '<linearGradient id="g"><stop offset="0" stop-color="#fff"/></linearGradient></defs>'
        '<g transform="rotate(5 4 4)"><rect width="9" height="9" fill="url(#g)"/></g>'
        '<use href="#g"/><text x="1" y="2" font-family="serif">hi (there)</text></svg>'
    )
    assert validate_sketch_svg(drawing) == []
    assert validate_svg_fragment('<g stroke="{{ink}}"><path d="M0 0" fill="{{accent}}"/></g>') == []
    assert validate_sketch_svg("<g><path/></g>")  # a sketch is one whole <svg>
    assert validate_sketch_svg("<svg/><svg/>")

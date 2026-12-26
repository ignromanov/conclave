"""engine/cmd/board_data.py — adapter for `engine board data <verb>` (Spec 126)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from engine.cmd.board import _board_args, _target, _warn
from engine.live.builtins import BUILTINS, Subject
from engine.live.runner import run_item
from engine.live.suggest import ROLE_IDEAS, STARTER
from enginelib.board import BoardItem, format_iso, utc_now
from enginelib.board.live import every_seconds, parse_json_result, read_source, result_text
from enginelib.board.registry import (
    RoomRegistry,
    code_root_of,
    project_id_for,
    read_project_meta,
)


def subject_for(data_root: Path, advisor: str) -> Subject:
    """`advisor` must be a validated id."""
    root = Path(data_root).resolve()
    meta = read_project_meta(root)
    project_id = meta.project_id if meta else project_id_for(root)
    code = next(
        (
            entry.code_root
            for entry in RoomRegistry().load().projects
            if entry.data_root == str(root) and entry.code_root
        ),
        None,
    )
    return Subject(
        project_id=project_id,
        data_root=root,
        code_root=code_root_of(root, code),
        advisor=advisor,
    )


def _list(args: Any) -> int:
    args._runlog_verb = "board-data-list"
    for builtin in BUILTINS.values():
        print(f"{builtin.name:<11} {builtin.about} (every {builtin.every})")
    return 0


def _suggest(args: Any) -> int:
    t = _target(args, "data-suggest")
    print("Built in, a good start:")
    for name in STARTER:
        print(f"- {name} — {BUILTINS[name].about}")
    ideas = ROLE_IDEAS.get(t.key.rsplit("-", 1)[-1], [])
    if ideas:
        print("\nIdeas for your role (no built-in yet):")
        for title, measure in ideas:
            print(f"* {title}: {measure}")
    return 0


def _add(args: Any) -> int:
    t = _target(args, "data-add")
    builtin = BUILTINS.get(args.builtin)
    if builtin is None:
        raise ValueError(f"no built-in {args.builtin!r} (there are: {', '.join(BUILTINS)})")
    if args.every and every_seconds(args.every) < every_seconds(builtin.min_every):
        raise ValueError(f"{builtin.name} runs at most every {builtin.min_every}: {args.every} is too short")
    now = format_iso(utc_now())
    item = BoardItem(
        id="",
        scope="permanent",
        kind="card",
        session_id=os.environ.get("CLAUDE_CODE_SESSION_ID") or None,
        title=args.title or builtin.title,
        body=builtin.about,
        source={
            "type": "builtin",
            "name": builtin.name,
            "args": {},
            "every": args.every or builtin.every,
        },
        created_at=now,
        updated_at=now,
    )
    stored, warnings = t.store.pin_item(t.key, item, by=t.caller)
    _warn(warnings)
    print(stored.id)
    return 0


def _run(args: Any) -> int:
    t = _target(args, "data-run")
    item = next((it for it in t.store.list_items(t.key) if it.id == args.item_id), None)
    if item is None:
        raise ValueError(f"item not found: {args.item_id}")
    if read_source(item) is None:
        raise ValueError(f"{item.id} is not a data sticker")
    entry = run_item(
        t.store, t.key, item, subject_for(t.store.data_root, t.key), utc_now()
    )
    if entry.status != "ok" or entry.result is None:
        print(f"{entry.status}: {entry.reason}")
        return 1
    print(result_text(parse_json_result(entry.result)))
    return 0


def register(vsub: Any) -> None:
    p = vsub.add_parser("data", help="Data stickers: cards whose value refreshes itself.")
    dsub = p.add_subparsers(dest="data_verb", required=True)

    ls = dsub.add_parser("list", help="The built-in sources and what each shows.")
    ls.set_defaults(func=_list)

    sg = dsub.add_parser("suggest", help="A starter set for your role.")
    _board_args(sg, project=False)
    sg.set_defaults(func=_suggest)

    ad = dsub.add_parser("add", help="Hang a data sticker on your board.")
    _board_args(ad, project=False)
    ad.add_argument("--builtin", required=True, help="A name from `data list`.")
    ad.add_argument("--title", default="")
    ad.add_argument("--every", default="", help="1m to 24h, like 15m or 2h.")
    ad.set_defaults(func=_add)

    rn = dsub.add_parser("run", help="Run a sticker's source once and print the result.")
    rn.add_argument("item_id")
    _board_args(rn, project=False)
    rn.set_defaults(func=_run)

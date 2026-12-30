"""engine/cmd/board_data.py — adapter for `engine board data <verb>` (Spec 126)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from engine.cmd.board import _board_args, _target, _warn
from engine.live.builtins import BUILTINS, Subject
from engine.live.runner import read_paths, read_script, run_item
from engine.live.sandbox import RunRefused
from engine.live.suggest import ROLE_IDEAS, STARTER
from enginelib.board import BoardItem, format_iso, utc_now
from enginelib.board.files import validated
from enginelib.board.grants import check_needs
from enginelib.board.live import (
    ScriptSource,
    every_seconds,
    parse_json_result,
    plain_text,
    read_source,
    result_text,
)
from enginelib.board.registry import (
    RoomRegistry,
    judge_code_root,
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
    code_root, code_why = judge_code_root(root, code)
    return Subject(
        project_id=project_id,
        data_root=root,
        code_root=code_root,
        advisor=advisor,
        code_why=code_why,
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


def _builtin_card(args: Any) -> tuple[str, str, dict[str, Any]]:
    """Title, body and source of a sticker of a built-in."""
    if args.network or args.secret or args.read:
        raise ValueError("--network, --secret and --read go with --file only")
    builtin = BUILTINS.get(args.builtin)
    if builtin is None:
        raise ValueError(f"no built-in {args.builtin!r} (there are: {', '.join(BUILTINS)})")
    if args.every and every_seconds(args.every) < every_seconds(builtin.min_every):
        raise ValueError(f"{builtin.name} runs at most every {builtin.min_every}: {args.every} is too short")
    source: dict[str, Any] = {
        "type": "builtin",
        "name": builtin.name,
        "args": {},
        "every": args.every or builtin.every,
    }
    return args.title or builtin.title, builtin.about, source


def _script_card(args: Any, subject: Subject) -> tuple[str, str, dict[str, Any]]:
    """Title, body and source of a sticker of a script in the advisor's scripts folder."""
    if not args.title:
        raise ValueError("--title is required with --file")
    source = validated(
        ScriptSource,
        {
            "type": "script",
            "file": f"{subject.advisor}/{args.file}",
            "every": args.every or "15m",
            "needs": {"network": args.network, "secrets": args.secret, "read": args.read},
        },
    )
    check_needs(source.needs)
    try:
        read_script(subject, source)
        read_paths(subject, source.needs)
    except RunRefused as exc:
        raise ValueError(exc.detail) from None
    # The first line is all an engine that knows no data stickers shows, so it says what the
    # card shows; the file is named after it.
    body = (
        f"{args.title}: refreshed every {source.every} by a script of {subject.advisor}.\n"
        f"Script {source.file}"
    )
    return args.title, body, source.model_dump(mode="json")


def _add(args: Any) -> int:
    t = _target(args, "data-add")
    if args.file is None:
        title, body, source = _builtin_card(args)
    else:
        title, body, source = _script_card(args, subject_for(t.store.data_root, t.key))
    now = format_iso(utc_now())
    item = BoardItem(
        id="",
        scope="permanent",
        kind="card",
        session_id=os.environ.get("CLAUDE_CODE_SESSION_ID") or None,
        title=title,
        body=body,
        source=source,
        created_at=now,
        updated_at=now,
    )
    stored, warnings = t.store.pin_item(t.key, item, by=t.caller)
    _warn(warnings)
    print(stored.id)
    return 0


def _print_needs(source: ScriptSource) -> None:
    """What the script asks for. The names come from a file in git, so they are data."""
    print("It asks for:")
    for label, names in (
        ("network", source.needs.network),
        ("secrets", source.needs.secrets),
        ("read", source.needs.read),
    ):
        if names:
            print(f"  {label}: {', '.join(map(plain_text, names))}")
    print("The operator allows it in the room; there is no command for it.")


def _run(args: Any) -> int:
    t = _target(args, "data-run")
    item = next((it for it in t.store.list_items(t.key) if it.id == args.item_id), None)
    if item is None:
        raise ValueError(f"item not found: {args.item_id}")
    source = read_source(item)
    if source is None:
        raise ValueError(f"{item.id} is not a data sticker")
    subject = subject_for(t.store.data_root, t.key)
    entry = run_item(t.store, t.key, item, subject, utc_now(), keep_blocked=False)
    if entry.status != "ok" or entry.result is None:
        print(f"{entry.status}: {entry.reason}")
        if isinstance(source, ScriptSource) and entry.reason_code == "needs_grant":
            _print_needs(source)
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
    what = ad.add_mutually_exclusive_group(required=True)
    what.add_argument("--builtin", help="A name from `data list`.")
    what.add_argument("--file", help="A .py, .sh or .js file of your scripts folder.")
    ad.add_argument("--title", default="", help="Required with --file.")
    for flag, about in (
        ("--network", "A host the script needs to reach."),
        ("--secret", "A variable of the environment the script needs."),
        ("--read", "A path the script needs, relative ones from the data folder."),
    ):
        ad.add_argument(flag, action="append", default=[], metavar="NAME", help=about)
    ad.add_argument("--every", default="", help="1m to 24h, like 15m or 2h.")
    ad.set_defaults(func=_add)

    rn = dsub.add_parser("run", help="Run a sticker's source once and print the result.")
    rn.add_argument("item_id")
    _board_args(rn, project=False)
    rn.set_defaults(func=_run)

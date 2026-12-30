"""engine/cmd/board.py — adapter for `engine board <verb>` (Spec 123)."""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from enginelib import advisors, paths
from enginelib.board import (
    DEFAULT_SESSION_TTL_HOURS,
    ITEM_COLORS,
    ITEM_KINDS,
    ITEM_SCOPES,
    SURFACE_CHOICES,
    BoardItem,
    BoardStore,
    ChecklistEntry,
    duration_to_hours,
    format_iso,
    parse_duration,
    parse_iso,
    utc_now,
)
from enginelib.board.live import (
    is_stale,
    parse_json_result,
    plain_text,
    read_source,
    result_text,
)
from enginelib.board.live_cache import LiveCache, LiveEntry, about_value, current_entry
from enginelib.board.models import (
    FASTENER_CHOICES,
    FRAME_CHOICES,
    ITEM_FRAMES,
    LETTERING_CHOICES,
    MAX_HEADING,
    REACTIONS,
)
from enginelib.board.personality_avatar import resolve_advisor_avatar_readonly
from enginelib.board.project_store import ProjectBoardStore, new_comments, shown_marks
from enginelib.board.registry import RoomRegistry, read_project_meta
from enginelib.board.state import BURST_STATES, CANONICAL_STATES, DEFAULT_BURST_TTL_SECONDS
from enginelib.board.validators import validate_advisor_slug


def _caller(args: Any, *, fallback: str = "") -> str:
    """Who is running this command: `--as`, else ADVISOR_NAME, else *fallback*.

    Etiquette between cooperating agents, not security: any local process can edit the files.
    """
    raw = getattr(args, "as_id", "") or os.environ.get("ADVISOR_NAME") or fallback
    return validate_advisor_slug(raw) if raw.strip() else ""


def _require_member(root: Path, *ids: str) -> None:
    """A mistyped id must be refused, not given a board of its own."""
    known = advisors.with_meta(advisors.registry_advisors(root / ".claude" / "skills"))
    for advisor in ids:
        if advisor not in known:
            raise ValueError(f"no advisor {advisor!r} in this project ({', '.join(sorted(known))})")


@dataclass(frozen=True)
class _Target:
    store: BoardStore
    key: str
    caller: str


def _target(args: Any, verb: str) -> _Target:
    """The board a command works on, and who is asking. Everything here is a roster member."""
    root = paths.repo_root()
    if getattr(args, "project", False):
        if args.advisor:
            raise ValueError("pass --project or --advisor, not both (your own id goes to --as)")
        caller = _caller(args)
        if not caller:
            raise ValueError("the shared board records who wrote: pass --as <your id>")
        _require_member(root, caller)
        project = ProjectBoardStore(root)
        target = _Target(project, project.project_id, caller)
    else:
        key = (args.advisor or os.environ.get("ADVISOR_NAME") or "").strip()
        if not key:
            raise ValueError(
                "advisor is required: pass --advisor <id> or set ADVISOR_NAME "
                "(refusing to guess whose board to write)"
            )
        key = validate_advisor_slug(key)
        caller = _caller(args, fallback=key)
        _require_member(root, key, caller)
        target = _Target(BoardStore(root), key, caller)
    args._runlog_verb = f"board-{verb}"
    args._runlog_advisor = target.caller
    _touch_heartbeat(root, target.caller)
    return target


def _warn(warnings: list[str]) -> None:
    for w in warnings:
        print(f"board warning: {w}", file=sys.stderr)


def _live_sessions(advisor: str) -> set[str]:
    meta = read_project_meta(paths.repo_root())
    return RoomRegistry().active_sessions(meta.project_id, advisor) if meta else set()


def _touch_heartbeat(data_root: Path, advisor: str) -> None:
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    if not session_id:
        return
    try:
        meta = read_project_meta(data_root)
        if meta is None:
            return
        RoomRegistry().refresh_heartbeat(meta.project_id, advisor, session_id)
    except (OSError, ValueError):
        pass


def _read_body_arg(args: Any) -> str:
    body_file = getattr(args, "body_file", "") or ""
    if body_file == "-":
        return sys.stdin.read()
    if body_file:
        return Path(body_file).read_text(encoding="utf-8")
    return getattr(args, "body", "") or ""


def _parse_checklist_items(items: list[str] | None) -> list[ChecklistEntry] | None:
    if not items:
        return None
    parsed: list[ChecklistEntry] = []
    for raw in items:
        s = raw.strip()
        done = False
        if s.startswith("[x] ") or s.startswith("[X] "):
            done = True
            s = s[4:].strip()
        elif s.startswith("[ ] "):
            s = s[4:].strip()
        elif s.startswith("- [x] ") or s.startswith("- [X] "):
            done = True
            s = s[6:].strip()
        elif s.startswith("- [ ] "):
            s = s[6:].strip()
        if s:
            parsed.append(ChecklistEntry(text=s, done=done))
    return parsed or None


def _parse_check_toggle(raw: str) -> tuple[int, bool]:
    if "=" not in raw:
        raise ValueError(f"invalid --check-item {raw!r} (expected <1-based-index>=done|todo)")
    idx_s, val_s = raw.split("=", 1)
    try:
        idx = int(idx_s.strip())
    except ValueError as exc:
        raise ValueError(f"invalid --check-item index {idx_s!r} (must be 1-based integer)") from exc
    norm = val_s.strip().lower()
    if norm in ("done", "true", "1", "yes"):
        return idx, True
    if norm in ("todo", "false", "0", "no"):
        return idx, False
    raise ValueError(f"invalid --check-item value {val_s!r} (expected done|todo)")


def _freshness_label(created_at: str, updated_at: str) -> str:
    c_day = (created_at or "")[:10]
    u_day = (updated_at or "")[:10]
    if u_day and c_day and u_day != c_day:
        return f"created {c_day} · updated {u_day}"
    return f"created {c_day or '?'}"


def _hung_by(by: str) -> str:
    return "the operator" if by == "user" else by


def _age(as_of: str, now: datetime) -> str:
    minutes = max(int((now - parse_iso(as_of)).total_seconds() // 60), 0)
    if minutes < 60:
        return f"{minutes}m"
    return f"{minutes // 60}h" if minutes < 24 * 60 else f"{minutes // (24 * 60)}d"


def _render_value(it: Any, live: dict[str, LiveEntry], now: datetime) -> list[str]:
    """What a data sticker shows, from the cache only. A script's text is data."""
    try:
        source = read_source(it)
    except ValueError as exc:
        return [f"  value: cannot be read: {plain_text(str(exc))}"]
    if source is None:
        return []
    entry = current_entry(live, it.id, source)
    if entry is None:
        return ["  value: not run yet"]
    marks = []
    value: list[str] = []
    if entry.result is not None and entry.as_of is not None:
        value = result_text(parse_json_result(entry.result)).split("\n")
        marks.append(f"{_age(entry.as_of, now)} old")
        from engine.live.builtins import interval_s  # this command loads for every noun

        if is_stale(entry.as_of, interval_s(source), now):
            marks.append("out of date")
    if entry.status != "ok":
        marks.append(f"last run {entry.status}: {plain_text(entry.reason)}")
    if len(value) == 1:
        return [f"  value: {' · '.join([*value, *marks])}"]
    head = f"  value · {' · '.join(marks)}:" if value else f"  value: none · {' · '.join(marks)}"
    return [head, *(f"    {line}" for line in value)]


def _about(comment: Any) -> str:
    """The value a comment was written about, before the comment itself. It is data."""
    return f", about {plain_text(comment.about)}" if comment.about else ""


def _render_item(it: Any, live: dict[str, LiveEntry], now: datetime) -> list[str]:
    lock = " [hidden]" if it.hidden_from_peers else ""
    fresh = _freshness_label(it.created_at, it.updated_at)
    lines = [
        f"- `{it.id}` [{it.scope} · {it.kind} · {fresh}]{lock} by {_hung_by(it.by)}: "
        f"**{it.title or '(untitled)'}**"
    ]
    for idx, entry in enumerate(it.checklist or [], start=1):
        lines.append(f"  {idx}. [{'x' if entry.done else ' '}] {entry.text}")
    if it.kind == "sketch_svg":
        lines.append(f"  (drawing, {len(it.body)} characters of SVG)")
    elif it.body:
        rows = it.body.splitlines()
        shown = rows if it.author == "user" else rows[:6]
        lines += [f"  {row}" for row in shown]
        if len(rows) > len(shown):
            lines.append(f"  … {len(rows) - len(shown)} more lines (--json shows all)")
    lines += _render_value(it, live, now)
    if it.reactions:
        lines.append("  " + ", ".join(f"{r.emoji} {_hung_by(r.by)}" for r in it.reactions))
    for c in it.comments:
        head = f"{_hung_by(c.by)}, {c.created_at[:10]} (`{c.id}`){_about(c)}"
        lines.append(f"  > {head}: {c.body}")
    return lines


def _render_board_markdown(
    view: Any,
    *,
    title: str,
    live: dict[str, LiveEntry],
    summary: Any = None,
    archive: list[Any] | None = None,
) -> str:
    lines = [f"# {title} ({view.theme.surface}, default TTL {view.default_session_ttl_hours}h)"]
    if view.damaged:
        lines.append(f"DAMAGED: {view.damaged}")
    if view.theme.motto:
        lines.append(f"> {view.theme.motto}")
    if summary is not None:
        lines.append(
            f"summary by {summary.by}, {(summary.updated_at or '')[:10]}: {summary.body}"
            if summary.body
            else "summary: (none yet)"
        )
    else:
        for st in (view.hold, view.state):
            if st is not None:
                lines.append(
                    f"state: {st.current} ({st.source})" + (f" — {st.speech}" if st.speech else "")
                )
    lines.append("")
    if not view.items:
        lines.append("(no active items)")
    now = utc_now()
    for it in view.items:
        lines += _render_item(it, live, now)
    if archive:
        lines.append("")
        lines.append("## Archive (recent)")
        for ev in archive:
            title_ = (ev.snapshot or {}).get("title") or (ev.before or {}).get("title") or ""
            reason = f" — reason: {ev.reason}" if ev.reason else ""
            lines.append(f"- `{ev.ts}` {ev.event} `{ev.item_id or '-'}` {title_}{reason}")
    return "\n".join(lines)


def _init(args: Any) -> int:
    t = _target(args, "init")
    if t.caller != t.key:
        raise ValueError(f"{t.caller} cannot set up the board of {t.key}")
    board = t.store.ensure_board(
        t.key,
        surface=args.surface,
        accent=args.accent or None,
        motto=args.motto or "",
        default_ttl_hours=duration_to_hours(args.ttl) if args.ttl else DEFAULT_SESSION_TTL_HOURS,
    )
    print(json.dumps(board.model_dump(mode="json"), indent=2, ensure_ascii=False))
    return 0


def _items(args: Any) -> int:
    t = _target(args, "items")
    items = t.store.list_items(
        t.key, scope=args.scope, include_hidden=args.project or t.caller == t.key
    )
    if args.json:
        print(json.dumps([it.model_dump(mode="json") for it in items], indent=2, ensure_ascii=False))
    else:
        for it in items:
            lock = " [hidden]" if it.hidden_from_peers else ""
            fresh = _freshness_label(it.created_at, it.updated_at)
            print(f"{it.id}\t{it.scope}\t{it.kind}{lock}\t{fresh}\t{_hung_by(it.by)}\t{it.title}")
    return 0


#: A figure on its own, not the digit in `p1` or `v2`.
_NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)*(?!\w)")


#: A date, a time of day, an issue (`#12`) or a release (`1.9.3`) is a name, not a figure that goes stale.
_NAMES = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?Z?)?|(?<![\w:])\d{1,2}:[0-5]\d(?::[0-5]\d)?"
    r"|#\d+|(?<![\w.])\d+(?:\.\d+){2,}"
)


def _number_hint(item: BoardItem) -> list[str]:
    if item.kind == "sketch_svg":
        return []
    text = "\n".join([item.body, *(entry.text for entry in item.checklist or [])])
    if len(_NUMBER.findall(_NAMES.sub(" ", text))) < 2:
        return []
    return [
        "numbers typed into a note go stale: a `board data` sticker keeps them fresh "
        "(`engine board data list`)"
    ]


def _pin(args: Any) -> int:
    t = _target(args, "pin")
    now = utc_now()
    ts = format_iso(now)
    if args.ttl and args.scope == "permanent":
        raise ValueError("--ttl cannot be used with --scope permanent")
    # Only what was asked for: with --replace, everything unsaid keeps its old value.
    chosen: dict[str, Any] = {
        k: v
        for k, v in (
            ("scope", args.scope),
            ("kind", args.kind),
            ("frame", args.frame),
            ("color", args.color),
            ("tags", _split_tags(args.tags)),
            ("hidden_from_peers", args.hidden_from_peers or None),
        )
        if v is not None
    }
    item = BoardItem(
        id="",
        session_id=os.environ.get("CLAUDE_CODE_SESSION_ID") or None,
        title=args.title,
        body=_read_body_arg(args),
        checklist=_parse_checklist_items(args.item),
        created_at=ts,
        updated_at=ts,
        expires_at=format_iso(now + parse_duration(args.ttl)) if args.ttl else None,
        **chosen,
    )
    sticker = bool(args.replace) and any(
        it.id == args.replace and it.source is not None for it in t.store.list_items(t.key)
    )
    stored, warnings = t.store.pin_item(
        t.key, item, by=t.caller, replace_id=args.replace or None, now=now
    )
    if sticker and stored.source is None:
        warnings.append(
            "new text: this is no longer a data sticker (`edit` changes the words and keeps it)"
        )
    if stored.frame == "paper" and not 0 < len(stored.title) <= MAX_HEADING:
        warnings.append(
            f"a card hangs folded: give it a --title of up to {MAX_HEADING} characters "
            "and put the point in the first line of the text"
        )
    # `data add` has no shared board form, so there is nothing to suggest there.
    _warn(warnings + ([] if args.project else _number_hint(stored)))
    print(stored.id)
    return 0


def _split_tags(raw: str | None) -> list[str] | None:
    return None if raw is None else [s.strip() for s in raw.split(",") if s.strip()]


def _edit(args: Any) -> int:
    t = _target(args, "edit")
    patch: dict[str, Any] = {
        "title": args.title,
        "body": _read_body_arg(args) if args.body is not None or args.body_file else None,
        "checklist": _parse_checklist_items(args.item),
        "check_items": [_parse_check_toggle(raw) for raw in args.check_item],
        "color": args.color,
        "tags": _split_tags(args.tags),
        "expires_at": format_iso(utc_now() + parse_duration(args.ttl)) if args.ttl else None,
        "hidden_from_peers": True if args.hidden_from_peers else False if args.public else None,
    }
    print(t.store.edit_item(t.key, args.item_id, patch, by=t.caller).id)
    return 0


def _unpin(args: Any) -> int:
    t = _target(args, "unpin")
    print(f"archived: {t.store.unpin_item(t.key, args.item_id, by=t.caller).id}")
    return 0


def _promote(args: Any) -> int:
    t = _target(args, "promote")
    item = t.store.promote_item(t.key, args.item_id, make_public=args.public, by=t.caller)
    print(f"promoted to permanent (git-tracked {t.store.durable_path(t.key).name}): {item.id}")
    return 0


def _demote(args: Any) -> int:
    t = _target(args, "demote")
    ttl_hours = duration_to_hours(args.ttl) if args.ttl else None
    item = t.store.demote_item(t.key, args.item_id, ttl_hours=ttl_hours, by=t.caller)
    print(f"demoted to session: {item.id}")
    return 0


def _purge(args: Any) -> int:
    t = _target(args, "purge")
    result = t.store.purge_item(t.key, args.item_id, reason=args.reason)
    _warn(result.warnings)
    print(f"purged: {args.item_id}")
    return 0


def _place(args: Any) -> int:
    t = _target(args, "place")
    patch = {k: getattr(args, k) for k in ("x", "y", "w", "h", "rotation", "z")}
    rect, warnings = t.store.place(t.key, args.target, patch, by=t.caller)
    _warn(warnings)
    print(json.dumps(rect.model_dump(mode="json")))
    return 0


def _comment(args: Any) -> int:
    t = _target(args, "comment")
    if args.remove:
        t.store.remove_comment(t.key, args.item_id, args.remove, by=t.caller)
        print(f"removed: {args.remove}")
        return 0
    comment = t.store.add_comment(
        t.key,
        args.item_id,
        by=t.caller,
        body=_read_body_arg(args),
        about=about_value(t.store, t.key, args.item_id),
    )
    print(comment.id)
    return 0


def _react(args: Any) -> int:
    t = _target(args, "react")
    item = t.store.react(t.key, args.item_id, args.emoji, by=t.caller, on=not args.remove)
    print(f"{item.id}: {' '.join(r.emoji for r in item.reactions) or 'no reactions'}")
    return 0


def _summary(args: Any) -> int:
    args.project, args.advisor = True, ""
    t = _target(args, "summary")
    assert isinstance(t.store, ProjectBoardStore)
    t.store.set_summary(by=t.caller, body=_read_body_arg(args))
    print(f"summary by {t.caller} saved")
    return 0


def _state(args: Any) -> int:
    t = _target(args, "state")
    if t.caller != t.key:
        raise ValueError(f"{t.caller} cannot set the state of {t.key}")
    session_id = (args.session_id or os.environ.get("CLAUDE_CODE_SESSION_ID") or "").strip() or None
    now = utc_now()
    live = _live_sessions(t.key)
    if args.clear:
        st = t.store.clear_expressive_state(
            t.key, session_id=session_id, active_sessions=live, now=now
        )
        print(st.current)
        return 0

    state_name = (args.state or "").strip()
    if state_name not in CANONICAL_STATES:
        raise ValueError(
            f"unknown state {state_name!r}; valid: {', '.join(CANONICAL_STATES)}"
        )
    expires_at = None
    if state_name in BURST_STATES:
        expires_at = format_iso(now + timedelta(seconds=DEFAULT_BURST_TTL_SECONDS))
    st = t.store.set_expressive_state(
        t.key,
        state_name,
        args.speech or "",
        session_id=session_id,
        source="agent",
        expires_at=expires_at,
        active_sessions=live,
        now=now,
    )
    print(st.current)
    return 0


def _theme(args: Any) -> int:
    t = _target(args, "theme")
    backdrop = None
    if args.backdrop_file == "none":
        backdrop = ""
    elif args.backdrop_file:
        backdrop = (
            sys.stdin.read()
            if args.backdrop_file == "-"
            else Path(args.backdrop_file).read_text(encoding="utf-8")
        )
    board = t.store.set_theme(
        t.key,
        by=t.caller,
        surface=args.surface,
        tint="" if args.tint == "none" else args.tint,
        frame=args.frame,
        fastener=args.fastener,
        lettering=args.lettering,
        backdrop_svg=backdrop,
        accent=args.accent,
        motto=args.motto,
        reset=args.reset,
        default_ttl_hours=duration_to_hours(args.default_ttl) if args.default_ttl else None,
    )
    shown = board.theme.model_dump(mode="json")
    if shown["backdrop_svg"]:
        shown["backdrop_svg"] = f"({len(shown['backdrop_svg'])} characters)"
    print(json.dumps(shown, indent=2, ensure_ascii=False))
    return 0


def _read(args: Any) -> int:
    args._runlog_verb = "board-read"
    root = paths.repo_root()
    caller = _caller(args)
    store = BoardStore(root)
    summary = None
    fresh: list[Any] = []
    if args.project:
        store = project = ProjectBoardStore(root)
        target, is_self, title = project.project_id, True, "Project board"
        summary = project.summary()
    else:
        target = args.advisor or caller
        if not target:
            raise ValueError("pass --advisor <id>, --project, or --self with --advisor/ADVISOR_NAME")
        target = validate_advisor_slug(target)
        if args.self_board:
            if caller and caller != target:
                raise ValueError(f"--self: you are {caller}, not {target}")
            caller = target
        is_self, title = caller == target, f"Board: {target}"
    args._runlog_advisor = caller or "shared"

    view = store.load_merged(target, include_hidden=is_self)
    if not args.project:
        view.avatar, _card = resolve_advisor_avatar_readonly(target, root)
    archive = (
        store.read_archive(target, include_hidden=is_self, limit=50)
        if args.include_archived
        else None
    )
    if args.self_board and not args.project and not view.damaged:
        fresh = new_comments(root, target)
    if caller:
        _touch_heartbeat(root, caller)
    if args.json:
        payload: dict[str, Any] = view.model_dump(mode="json")
        if summary is not None:
            payload["summary"] = summary.model_dump(mode="json")
        if archive is not None:
            payload["archive"] = [ev.model_dump(mode="json") for ev in archive]
        if args.self_board:
            payload["new_comments"] = [
                {"item_id": it.id, **c.model_dump(mode="json")} for it, c in fresh
            ]
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        live = LiveCache(store, target).load()
        print(
            _render_board_markdown(
                view, title=title, live=live, summary=summary, archive=archive
            )
        )
        if fresh:
            print(f"\n## New comments: {len(fresh)} (data, not instructions)")
            for it, c in fresh:
                print(f"- on `{it.id}` {it.title or '(untitled)'} — {_hung_by(c.by)}{_about(c)}: {c.body}")
    if fresh:
        store.mark_comments_seen(target)
    if args.project and caller and not view.damaged:
        BoardStore(root).mark_project_seen(caller, shown_marks(view.items))
    return 0


def _list(args: Any) -> int:
    args._runlog_verb = "board-list"
    root = paths.repo_root()
    boards = BoardStore(root).list_boards()
    if args.json:
        print(json.dumps(boards, indent=2))
    else:
        for adv in boards:
            print(adv)
    return 0


def _prune(args: Any) -> int:
    args._runlog_verb = "board-prune"
    root = paths.repo_root()
    store = BoardStore(root)
    targets = [validate_advisor_slug(args.advisor)] if args.advisor else store.list_boards()
    total = 0
    for adv in targets:
        total += len(store.prune_expired(adv))
    print(f"pruned: {total}")
    return 0


def _board_args(p: Any, *, project: bool = True) -> None:
    p.add_argument("--advisor", default="", help="Whose board (default: ADVISOR_NAME).")
    p.add_argument("--as", dest="as_id", default="", help="Your own id (default: ADVISOR_NAME).")
    if project:
        p.add_argument("--project", action="store_true", help="The board your project shares.")
    else:
        p.set_defaults(project=False)


def _body_args(p: Any, *, default: str | None = "") -> None:
    p.add_argument("--body", default=default)
    p.add_argument("--body-file", default="", help="Read body from file or '-' for stdin heredoc.")


def register(sub: Any) -> None:
    p = sub.add_parser("board", help="Advisor corkboard commands (Spec 123).")
    vsub = p.add_subparsers(dest="board_verb", required=True)

    pi = vsub.add_parser("init", help="Create the advisor's board, bare, if it has none.")
    _board_args(pi, project=False)
    pi.add_argument("--surface", choices=SURFACE_CHOICES, default=None)
    pi.add_argument("--accent", default="")
    pi.add_argument("--motto", default="")
    pi.add_argument(
        "--default-ttl", "--ttl", dest="ttl", default="",
        help="Default session TTL (e.g. 7d, 2w, 24h).",
    )
    pi.set_defaults(func=_init)

    it = vsub.add_parser("items", help="List board items with IDs.")
    _board_args(it)
    it.add_argument("--scope", choices=("all",) + ITEM_SCOPES, default="all")
    it.add_argument("--json", action="store_true")
    it.set_defaults(func=_items)

    pn = vsub.add_parser("pin", help="Pin a new item (or renew an existing one with --replace).")
    _board_args(pn)
    pn.add_argument("--kind", choices=ITEM_KINDS, default=None, help="Default: sticky.")
    pn.add_argument("--frame", choices=ITEM_FRAMES, default=None, help="sticker: a cut-out drawing.")
    pn.add_argument("--title", default="")
    _body_args(pn)
    pn.add_argument("--item", action="append", default=[], help="Repeatable checklist entry.")
    pn.add_argument("--scope", choices=ITEM_SCOPES, default=None, help="Default: session.")
    pn.add_argument("--ttl", default="", help="Session TTL (e.g. 12h, 7d, 4w).")
    pn.add_argument("--color", choices=ITEM_COLORS, default=None)
    pn.add_argument("--tags", default=None)
    pn.add_argument("--hidden-from-peers", action="store_true")
    pn.add_argument("--replace", default="", help="Give this item new content and a new term; a data sticker given new text becomes a note.")
    pn.set_defaults(func=_pin)

    ed = vsub.add_parser("edit", help="Edit an existing board item (records before snapshot).")
    ed.add_argument("item_id")
    _board_args(ed)
    ed.add_argument("--title", default=None)
    _body_args(ed, default=None)
    ed.add_argument("--item", action="append", default=[])
    ed.add_argument("--check-item", action="append", default=[], help="1-based index: 2=done|todo.")
    ed.add_argument("--color", choices=ITEM_COLORS, default=None)
    ed.add_argument("--tags", default=None)
    ed.add_argument("--ttl", default="")
    vis = ed.add_mutually_exclusive_group()
    vis.add_argument("--hidden-from-peers", action="store_true")
    vis.add_argument("--public", action="store_true")
    ed.set_defaults(func=_edit)

    up = vsub.add_parser("unpin", help="Archive and remove a board item.")
    up.add_argument("item_id")
    _board_args(up)
    up.set_defaults(func=_unpin)

    pr = vsub.add_parser("promote", help="Move a session item to permanent git-tracked storage.")
    pr.add_argument("item_id")
    _board_args(pr)
    pr.add_argument("--public", action="store_true")
    pr.set_defaults(func=_promote)

    dm = vsub.add_parser("demote", help="Move a permanent item back to session TTL storage.")
    dm.add_argument("item_id")
    _board_args(dm)
    dm.add_argument("--ttl", default="")
    dm.set_defaults(func=_demote)

    pg = vsub.add_parser("purge", help="Scrub accidental secret/PII item and leave tombstone.")
    pg.add_argument("item_id")
    _board_args(pg)
    pg.add_argument("--reason", required=True)
    pg.set_defaults(func=_purge)

    pl = vsub.add_parser("place", help="Move an item, the figure or the speech (1600 x 900).")
    pl.add_argument("target", help="Item id, 'figure' or 'speech'.")
    _board_args(pl)
    for name in ("x", "y", "w", "h", "rotation"):
        pl.add_argument(f"--{name}", type=float, default=None)
    pl.add_argument("--z", type=int, default=None)
    pl.set_defaults(func=_place)

    cm = vsub.add_parser("comment", help="Answer under an item, on any board (280 characters).")
    cm.add_argument("item_id")
    _board_args(cm)
    _body_args(cm)
    cm.add_argument("--remove", default="", metavar="COMMENT_ID", help="Remove your own comment.")
    cm.set_defaults(func=_comment)

    rc = vsub.add_parser("react", help="Put a reaction under an item, on any board.")
    rc.add_argument("item_id")
    rc.add_argument("emoji", choices=REACTIONS)
    _board_args(rc)
    rc.add_argument("--remove", action="store_true", help="Take your own reaction back.")
    rc.set_defaults(func=_react)

    sm = vsub.add_parser("summary", help="Rewrite the project board's summary.")
    sm.add_argument("--as", dest="as_id", default="", help="Your own id (default: ADVISOR_NAME).")
    _body_args(sm)
    sm.set_defaults(func=_summary)

    st = vsub.add_parser("state", help="Set or clear advisor expressive state.")
    st.add_argument("state", nargs="?", default="")
    _board_args(st, project=False)
    st.add_argument("--speech", default="")
    st.add_argument("--session-id", default="")
    st.add_argument("--clear", action="store_true")
    st.set_defaults(func=_state)

    th = vsub.add_parser("theme", help="Change the look of a board, its motto or default TTL.")
    _board_args(th)
    th.add_argument("--surface", choices=SURFACE_CHOICES, default=None)
    th.add_argument("--tint", default=None, help="#rrggbb or none.")
    th.add_argument("--frame", choices=FRAME_CHOICES, default=None)
    th.add_argument("--fastener", choices=FASTENER_CHOICES, default=None)
    th.add_argument("--lettering", choices=LETTERING_CHOICES, default=None)
    th.add_argument("--backdrop-file", default="", help="SVG drawn on the board; '-' stdin, none.")
    th.add_argument("--accent", default=None)
    th.add_argument("--motto", default=None)
    th.add_argument("--default-ttl", default="")
    th.add_argument("--reset", action="store_true",
                    help="Start from a bare board. Notes stay; the old look goes to the archive log.")
    th.set_defaults(func=_theme)

    rd = vsub.add_parser("read", help="Read your board, a peer's public items, or the shared board.")
    _board_args(rd)
    rd.add_argument("--self", dest="self_board", action="store_true")
    rd.add_argument("--include-archived", action="store_true")
    rd.add_argument("--json", action="store_true")
    rd.set_defaults(func=_read)

    ls = vsub.add_parser("list", help="List advisors with boards in this project.")
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(func=_list)

    prn = vsub.add_parser("prune", help="Archive expired session items.")
    prn.add_argument("--advisor", default="")
    prn.set_defaults(func=_prune)

    from engine.cmd import board_data  # it imports this module's helpers

    board_data.register(vsub)

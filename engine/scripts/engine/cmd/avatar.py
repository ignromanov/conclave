"""engine/cmd/avatar.py — adapter for `engine avatar <verb>` (Spec 123)."""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from engine.avatar_render import load_recipe_file
from enginelib import paths
from enginelib.board import BoardStore
from enginelib.board.avatar import load_manifest, validate_pack
from enginelib.board.avatar_compose import validate_custom_layer_svg
from enginelib.board.models import (
    CUSTOM_LAYER_NAMES,
    AvatarRef,
    CustomLayerSpec,
)
from enginelib.board.motion import motion_errors
from enginelib.board.personality_avatar import (
    find_avatar_yaml_path,
    find_personality_path,
    read_avatar_file,
    read_identity_card,
    retire_avatar,
    write_avatar_file,
)
from enginelib.board.registry import room_home
from enginelib.board.slicer import slice_sheet
from enginelib.board.svg1_recipe import TRAITS, missing_traits
from enginelib.board.validators import validate_advisor_slug

_SAFE_LAYER_SLUG_RE = re.compile(r"[^a-z0-9-]+")


def _init(args: Any) -> int:
    advisor = validate_advisor_slug(args.advisor or os.environ.get("ADVISOR_NAME") or "")
    args._runlog_verb = "avatar-init"
    args._runlog_advisor = advisor
    root = paths.repo_root()

    if args.format == "custom":
        if not args.custom:
            raise ValueError("--format custom requires --custom <dir>")
        return _assign_custom(advisor, root, Path(args.custom))

    chosen: dict[str, Any] = load_recipe_file(Path(args.recipe)) if args.recipe else {}
    for name in (*TRAITS, "tag_code"):
        value = getattr(args, name)
        if value:
            chosen[name] = value
    if not chosen:
        raise ValueError("say what you look like: --recipe <file.yaml> or a flag per trait")

    # Naming some traits changes those; the rest of an existing look stays as it was.
    existing = read_avatar_file(find_avatar_yaml_path(advisor, root))
    all_mine = not missing_traits(chosen)
    p_path = find_personality_path(advisor, root)
    card = read_identity_card(p_path.read_text(encoding="utf-8")) if p_path.is_file() else {}
    ref = AvatarRef(
        format="modular_svg",
        id=f"{advisor}-modular",
        display_name=f"{card.get('Name') or advisor} (SVG-1)",
        recipe={**((existing.recipe or {}) if existing else {}), **chosen},
        custom_layers=existing.custom_layers if existing else [],
        schema_version=existing.schema_version if existing and not all_mine else 2,
    )
    out = write_avatar_file(advisor, root, ref)
    print(str(out))
    return 0


def _assign_custom(advisor: str, root: Path, pack_dir: Path) -> int:
    errs = validate_pack(pack_dir)
    if errs:
        raise ValueError("invalid avatar pack: " + "; ".join(errs))
    resolved = pack_dir.resolve()
    try:
        rel = str(resolved.relative_to(root.resolve()))
    except ValueError:
        rel = str(resolved)
    pack = load_manifest(pack_dir)
    ref = AvatarRef(
        format="custom",
        id=pack.id or f"{advisor}-custom",
        display_name=pack.display_name or None,
        path=rel,
        persisted=True,
    )
    out = write_avatar_file(advisor, root, ref)
    print(str(out))
    return 0


def _assign(args: Any) -> int:
    advisor = validate_advisor_slug(args.advisor or os.environ.get("ADVISOR_NAME") or "")
    args._runlog_verb = "avatar-assign"
    args._runlog_advisor = advisor
    root = paths.repo_root()
    return _assign_custom(advisor, root, Path(args.custom))


def _reset(args: Any) -> int:
    advisor = validate_advisor_slug(args.advisor or os.environ.get("ADVISOR_NAME") or "")
    args._runlog_verb = "avatar-reset"
    args._runlog_advisor = advisor
    root = paths.repo_root()
    backup = retire_avatar(
        advisor,
        root,
        room_home().parent / "avatar-backups" / root.resolve().parent.name,
        now=datetime.now(UTC),
    )
    if backup is None:
        print(f"{advisor} has no avatar")
        return 0
    preview = BoardStore(root).runtime_dir / "previews"
    for stem in (advisor, f"{advisor}-options"):
        for ext in ("png", "svg"):
            (preview / f"{stem}.{ext}").unlink(missing_ok=True)
    print(f"backup: {backup}")
    return 0


def _parse_map_entry(raw: str) -> tuple[str, tuple[int, int]]:
    if "=" not in raw or "," not in raw:
        raise ValueError(f"invalid --map entry {raw!r} (expected state=col,row)")
    state, coords = raw.split("=", 1)
    c_s, r_s = coords.split(",", 1)
    return state.strip(), (int(c_s.strip()), int(r_s.strip()))


def _slice_sheet(args: Any) -> int:
    args._runlog_verb = "avatar-slice-sheet"
    mapping = dict(_parse_map_entry(entry) for entry in args.map)
    out_dir = slice_sheet(
        Path(args.input),
        cols=args.cols,
        rows=args.rows,
        mapping=mapping,
        out_dir=Path(args.out),
        pack_id=args.pack_id or Path(args.out).name,
        display_name=args.display_name or "",
        key_color=None if args.no_key else args.key_color,
        tolerance=args.key_tolerance,
        flood_fill=not args.no_flood_fill,
    )
    print(str(out_dir))
    return 0


def _slugify_layer_name(raw: str) -> str:
    slug = _SAFE_LAYER_SLUG_RE.sub("-", raw.strip().lower()).strip("-")
    return slug or "custom-layer"


def _layer_add(args: Any) -> int:
    advisor = validate_advisor_slug(args.advisor or os.environ.get("ADVISOR_NAME") or "")
    args._runlog_verb = "avatar-layer-add"
    args._runlog_advisor = advisor
    root = paths.repo_root()

    if args.stdin:
        svg_text = sys.stdin.read()
    elif args.file:
        svg_text = Path(args.file).read_text(encoding="utf-8")
    else:
        raise ValueError("pass --file <path> or --stdin (heredoc <<'EOF')")

    errs = validate_custom_layer_svg(svg_text) or motion_errors(svg_text)
    if errs:
        raise ValueError("invalid custom SVG layer: " + "; ".join(errs))

    raw_name = args.name or (Path(args.file).stem if args.file else args.layer)
    slug = _slugify_layer_name(raw_name)
    rel = f"avatar-layers/{slug}.svg"

    av_path = find_avatar_yaml_path(advisor, root)
    avatar = read_avatar_file(av_path)
    if avatar is None:
        raise ValueError(f"{advisor} has no avatar to draw on yet: start with `avatar init`")
    layer_path = av_path.parent / rel
    layer_path.parent.mkdir(parents=True, exist_ok=True)
    layer_path.write_text(svg_text, encoding="utf-8")

    states = [s.strip() for s in (args.states or "").split(",") if s.strip()]
    new_spec = CustomLayerSpec(
        layer=args.layer,
        mode=args.mode,
        file=rel,
        states=states,
    )
    updated_layers = [spec for spec in avatar.custom_layers if spec.file != rel]
    updated_layers.append(new_spec)

    ref = avatar.model_copy(update={"custom_layers": updated_layers})
    write_avatar_file(advisor, root, ref)
    print(str(layer_path))
    return 0


def _layers(args: Any) -> int:
    advisor = validate_advisor_slug(args.advisor or os.environ.get("ADVISOR_NAME") or "")
    args._runlog_verb = "avatar-layers"
    args._runlog_advisor = advisor
    root = paths.repo_root()
    avatar = read_avatar_file(find_avatar_yaml_path(advisor, root))
    layers = avatar.custom_layers if avatar is not None else []
    if args.json:
        print(json.dumps([spec.model_dump(exclude_none=True) for spec in layers], indent=2))
    else:
        for idx, spec in enumerate(layers, start=1):
            st = f" states={','.join(spec.states)}" if spec.states else ""
            print(f"{idx}\t{spec.layer}\t{spec.mode}\t{spec.file or '(inline)'}{st}")
    return 0


def _layer_remove(args: Any) -> int:
    advisor = validate_advisor_slug(args.advisor or os.environ.get("ADVISOR_NAME") or "")
    args._runlog_verb = "avatar-layer-remove"
    args._runlog_advisor = advisor
    root = paths.repo_root()
    av_path = find_avatar_yaml_path(advisor, root)
    avatar = read_avatar_file(av_path)
    if avatar is None or not avatar.custom_layers:
        raise ValueError(f"no custom layers defined for {advisor}")

    layers = list(avatar.custom_layers)
    removed: CustomLayerSpec | None = None
    if args.index is not None:
        if args.index < 1 or args.index > len(layers):
            raise ValueError(f"--index {args.index} out of range (1..{len(layers)})")
        removed = layers.pop(args.index - 1)
    elif args.file:
        target = args.file.strip()
        for i, spec in enumerate(layers):
            if spec.file == target:
                removed = layers.pop(i)
                break
        if removed is None:
            raise ValueError(f"custom layer not found: {target}")
    else:
        raise ValueError("pass --file <relpath> or --index <1-based>")

    write_avatar_file(advisor, root, avatar.model_copy(update={"custom_layers": layers}))
    if removed.file:
        print(f"detached: {removed.file} (the drawing stays at {av_path.parent / removed.file})")
    else:
        print(f"removed: inline {removed.layer} layer")
    return 0


def _render(args: Any) -> int:
    from engine.avatar_render import (
        rasterize_svg_to_png,
        render_advisor_contact_sheet_svg,
        render_advisor_svg,
        render_options_sheet_svg,
    )

    advisor = validate_advisor_slug(args.advisor or os.environ.get("ADVISOR_NAME") or "")
    args._runlog_verb = "avatar-render"
    args._runlog_advisor = advisor
    root = paths.repo_root()
    if args.option:
        svg = render_options_sheet_svg([Path(p) for p in args.option])
    elif read_avatar_file(find_avatar_yaml_path(advisor, root)) is None:
        raise ValueError(f"{advisor} has no avatar yet: show the operator drafts with --option")
    elif args.states:
        state_list = [s.strip() for s in args.states.split(",") if s.strip()]
        svg = render_advisor_contact_sheet_svg(
            advisor, root, states=state_list, grid=bool(args.grid), cols=args.cols
        )
    else:
        svg = render_advisor_svg(advisor, root, state=args.state, grid=bool(args.grid))

    store = BoardStore(root)
    store.ensure_runtime_gitignore()
    ext = "svg" if args.format == "svg" else "png"
    stem = f"{advisor}-options" if args.option else advisor
    default_out = store.runtime_dir / "previews" / f"{stem}.{ext}"
    out_path = Path(args.out) if args.out else default_out
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if args.format == "svg":
        out_path.write_text(svg, encoding="utf-8")
        print(str(out_path))
    else:
        written, backend = rasterize_svg_to_png(svg, out_path, scale=args.scale)
        print(f"{written} ({backend})", file=sys.stderr)
        print(str(written))
    return 0


def _validate(args: Any) -> int:
    args._runlog_verb = "avatar-validate"
    errs = validate_pack(Path(args.dir))
    if errs:
        for err in errs:
            print(err, file=sys.stderr)
        return 1
    print("ok")
    return 0


def register(sub: Any) -> None:
    p = sub.add_parser("avatar", help="Advisor avatar commands (SVG-1 + optional Option B raster).")
    vsub = p.add_subparsers(dest="avatar_verb", required=True)

    pi = vsub.add_parser("init", help="Write/update memory/avatar.yaml + personality.md pointer.")
    pi.add_argument("--advisor", default="")
    pi.add_argument("--format", choices=("modular_svg", "custom"), default="modular_svg")
    pi.add_argument("--recipe", default="", help="YAML recipe file to load.")
    pi.add_argument("--custom", default="", help="Custom avatar pack dir (for --format custom).")
    for name, values in TRAITS.items():
        pi.add_argument(
            f"--{name.replace('_', '-')}", dest=name, default="",
            choices=values or None, metavar=None if values else "#rrggbb",
        )
    pi.add_argument("--tag-code", dest="tag_code", default="")
    pi.set_defaults(func=_init)

    pa = vsub.add_parser("assign", help="Assign a validated custom avatar pack directory.")
    pa.add_argument("--advisor", default="")
    pa.add_argument("--custom", required=True)
    pa.set_defaults(func=_assign)

    rs = vsub.add_parser(
        "reset", help="Take the avatar off and start from nothing. A backup is kept and printed."
    )
    rs.add_argument("--advisor", default="")
    rs.set_defaults(func=_reset)

    ps = vsub.add_parser("slice-sheet", help="Slice a pose sheet into transparent WebP poses.")
    ps.add_argument("--input", required=True)
    ps.add_argument("--cols", type=int, required=True)
    ps.add_argument("--rows", type=int, required=True)
    ps.add_argument("--map", action="append", required=True, help="Repeatable state=col,row.")
    ps.add_argument("--out", required=True)
    ps.add_argument("--pack-id", default="")
    ps.add_argument("--display-name", default="")
    ps.add_argument("--key-color", default="#FF00FF")
    ps.add_argument("--key-tolerance", type=int, default=24)
    ps.add_argument("--no-key", action="store_true")
    ps.add_argument("--no-flood-fill", action="store_true")
    ps.set_defaults(func=_slice_sheet)

    pv = vsub.add_parser("validate", help="Validate an avatar pack directory.")
    pv.add_argument("dir")
    pv.set_defaults(func=_validate)

    la = vsub.add_parser(
        "layer-add", help="Add/update a freeform custom SVG layer on an advisor avatar."
    )
    la.add_argument("--advisor", default="")
    la.add_argument("--layer", choices=CUSTOM_LAYER_NAMES, required=True)
    la.add_argument("--mode", choices=("overlay", "replace", "under"), default="overlay")
    la.add_argument("--file", default="", help="Path to SVG fragment or <svg> file.")
    la.add_argument("--stdin", action="store_true", help="Read SVG fragment from stdin heredoc.")
    la.add_argument("--name", default="", help="Filename slug under memory/avatar-layers/.")
    la.add_argument("--states", default="", help="Optional comma-separated state filter.")
    la.set_defaults(func=_layer_add)

    ll = vsub.add_parser("layers", help="List custom SVG layers attached to an advisor.")
    ll.add_argument("--advisor", default="")
    ll.add_argument("--json", action="store_true")
    ll.set_defaults(func=_layers)

    lr = vsub.add_parser("layer-remove", help="Detach a custom SVG layer from memory/avatar.yaml.")
    lr.add_argument("--advisor", default="")
    grp = lr.add_mutually_exclusive_group(required=True)
    grp.add_argument("--file", default="")
    grp.add_argument("--index", type=int, default=None)
    lr.set_defaults(func=_layer_remove)

    rn = vsub.add_parser(
        "render", help="Render an advisor avatar (with custom layers) to PNG/SVG for visual review."
    )
    rn.add_argument("--advisor", default="")
    rn.add_argument("--state", default="working")
    rn.add_argument("--states", default="", help="Comma-separated states for a contact sheet.")
    rn.add_argument(
        "--option", action="append", default=[], metavar="FILE",
        help="Repeatable: a draft pose or a .yaml recipe. Draws them numbered side by side, "
        "before there is an avatar, and assigns nothing.",
    )
    rn.add_argument("--grid", action="store_true", help="Overlay 20px calibration grid & anchors.")
    rn.add_argument("--cols", type=int, default=3)
    rn.add_argument("--format", choices=("png", "svg"), default="png")
    rn.add_argument("--scale", type=int, default=2)
    rn.add_argument("--out", default="")
    rn.set_defaults(func=_render)

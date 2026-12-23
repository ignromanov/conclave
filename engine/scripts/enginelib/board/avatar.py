"""enginelib.board.avatar — avatar.yaml manifest loader, 16-state fallback & pack validator."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from enginelib.board.motion import motion_errors
from enginelib.board.state import CANONICAL_STATES
from enginelib.board.svg1_recipe import ModularSvgRecipe
from enginelib.board.validators import validate_sketch_svg

MAX_RASTER_BYTES = 512 * 1024
MAX_SVG_POSE_BYTES = 128 * 1024

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"

FALLBACK_CHAINS: dict[str, tuple[str, ...]] = {
    "idle": (),
    "starting": ("idle",),
    "reading": ("working", "idle"),
    "thinking": ("working", "idle"),
    "sketching": ("working", "idle"),
    "working": ("idle",),
    "waiting": ("idle",),
    "stuck": ("thinking", "idle"),
    "objecting": ("idle",),
    "handoff": ("idle",),
    "sarcastic": ("idle",),
    "eureka": ("celebrating", "done", "idle"),
    "celebrating": ("done", "idle"),
    "done": ("idle",),
    "error": ("stuck", "thinking", "idle"),
    "offline": ("idle",),
}


class AvatarManifest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: int = 1
    id: str = ""
    display_name: str = ""
    format: Literal["modular_svg", "raster", "svg", "custom"] = "modular_svg"
    aspect: str = "2:3"
    anchor: str = "bottom-center"
    style_note: str = ""
    path: str | None = None
    states: dict[str, str] = Field(default_factory=dict)
    recipe: dict[str, Any] | None = None


def has_valid_raster_magic(path: Path) -> bool:
    """Verify PNG, WebP, or JPEG magic bytes."""
    if not path.is_file():
        return False
    try:
        header = path.read_bytes()[:12]
    except OSError:
        return False
    if header.startswith(_PNG_MAGIC):
        return True
    if header.startswith(_JPEG_MAGIC):
        return True
    return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"


def load_manifest(pack_dir: Path) -> AvatarManifest:
    manifest_path = Path(pack_dir) / "avatar.yaml"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"missing avatar.yaml in {pack_dir}")
    raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"avatar.yaml must be a YAML mapping: {manifest_path}")
    return AvatarManifest.model_validate(raw)


def resolve_pose(manifest: AvatarManifest, state: str) -> tuple[str, str]:
    """Resolve `(resolved_state, relpath)` using the 16-state deterministic fallback chain."""
    if manifest.format == "modular_svg":
        return (state if state in CANONICAL_STATES else "offline", "")
    candidates = (state,) + FALLBACK_CHAINS.get(state, ("idle",))
    for cand in candidates:
        if cand in manifest.states:
            return cand, manifest.states[cand]
    if manifest.states:
        first_state = next(iter(manifest.states))
        return first_state, manifest.states[first_state]
    raise ValueError(f"avatar pack {manifest.id!r} declares no poses")


def validate_pack(pack_dir: Path) -> list[str]:
    """Validate an avatar pack directory; returns empty list when valid."""
    errors: list[str] = []
    root = Path(pack_dir).resolve()
    manifest_path = root / "avatar.yaml"
    if not manifest_path.is_file():
        return [f"missing avatar.yaml in {root}"]

    try:
        raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return [f"invalid YAML in avatar.yaml: {exc}"]

    if not isinstance(raw, dict):
        return ["avatar.yaml must be a YAML mapping"]

    if raw.get("format") == "sprite_sheet":
        return ["sprite_sheet is slicing-only input — run `engine avatar slice-sheet` first"]

    try:
        manifest = AvatarManifest.model_validate(raw)
    except ValueError as exc:
        return [f"invalid avatar.yaml schema: {exc}"]

    if manifest.format == "modular_svg":
        if manifest.recipe is not None:
            try:
                ModularSvgRecipe.model_validate(manifest.recipe)
            except ValueError as exc:
                errors.append(f"invalid modular_svg recipe: {exc}")
        return errors

    if manifest.format in ("raster", "svg"):
        if not manifest.states:
            errors.append(f"format '{manifest.format}' requires at least one state pose")
            return errors
        for state_name, rel in manifest.states.items():
            if not rel or ".." in Path(rel).parts or Path(rel).is_absolute():
                errors.append(f"invalid pose path for state '{state_name}': {rel!r}")
                continue
            target = (root / rel).resolve()
            if not target.is_relative_to(root):
                errors.append(f"path traversal detected for state '{state_name}': {rel!r}")
                continue
            if not target.is_file():
                errors.append(f"missing pose file for state '{state_name}': {rel}")
                continue
            size = target.stat().st_size
            if manifest.format == "raster":
                if target.suffix.lower() not in (".png", ".webp", ".jpg", ".jpeg"):
                    errors.append(f"unsupported raster extension for '{state_name}': {rel}")
                elif size > MAX_RASTER_BYTES:
                    errors.append(
                        f"raster pose '{state_name}' exceeds {MAX_RASTER_BYTES} bytes ({size})"
                    )
                elif not has_valid_raster_magic(target):
                    errors.append(f"invalid raster magic bytes for '{state_name}': {rel}")
            else:
                if target.suffix.lower() != ".svg":
                    errors.append(f"unsupported svg extension for '{state_name}': {rel}")
                elif size > MAX_SVG_POSE_BYTES:
                    errors.append(
                        f"svg pose '{state_name}' exceeds {MAX_SVG_POSE_BYTES} bytes ({size})"
                    )
                else:
                    svg_errs = validate_sketch_svg(
                        target.read_text(encoding="utf-8", errors="replace"),
                        max_bytes=MAX_SVG_POSE_BYTES,
                    )
                    svg_errs = svg_errs or motion_errors(target.read_text(encoding="utf-8"))
                    for err in svg_errs:
                        errors.append(f"unsafe svg pose '{state_name}': {err}")
    return errors

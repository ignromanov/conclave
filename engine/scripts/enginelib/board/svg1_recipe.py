"""enginelib.board.svg1_recipe — strict 13-axis SVG-1 schema & deterministic seeder.

Matches `.conclave/ops/specs/123-agent-corkboard-room/svg1-kit/README.md` exactly.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_validator

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

BODY_BUILDS: tuple[str, ...] = ("slim", "balanced", "broad")
FACE_SHAPES: tuple[str, ...] = ("oval", "angular", "square", "soft", "long")
FACE_DETAILS: tuple[str, ...] = ("none", "freckles", "laugh-lines", "tired-eyes", "beauty-mark")
HAIR_STYLES: tuple[str, ...] = (
    "short-sweep",
    "side-part",
    "wavy-mid",
    "long-straight",
    "long-wavy",
    "bun-high",
    "bun-low",
    "bob-sharp",
    "curly-full",
    "afro-crop",
    "buzz",
    "undercut",
    "ponytail",
    "bald",
)
HEADWEAR_STYLES: tuple[str, ...] = (
    "none",
    "beanie",
    "beret",
    "flat-cap",
    "headscarf",
    "cap",
    "headband",
)
FACIAL_HAIR_STYLES: tuple[str, ...] = (
    "none",
    "stubble",
    "trimmed-beard",
    "full-beard",
    "mustache",
    "goatee",
)
GLASSES_STYLES: tuple[str, ...] = (
    "none",
    "round-wire",
    "square-horn",
    "half-rim",
    "cat-eye",
    "aviator-wire",
    "tinted-visor",
)
OUTFIT_STYLES: tuple[str, ...] = (
    "chore-jacket",
    "long-trench",
    "blazer-tie",
    "blazer-open",
    "ribbed-sweater",
    "cardigan",
    "utility-vest",
    "studio-hoodie",
    "turtleneck",
    "rolled-shirt",
    "lab-coat",
    "bomber-jacket",
)
BOTTOM_STYLES: tuple[str, ...] = (
    "straight-pants",
    "pleated-trousers",
    "wide-culottes",
    "midi-skirt",
    "cargo-pants",
    "cuffed-denim",
)
FOOTWEAR_STYLES: tuple[str, ...] = (
    "oxfords",
    "work-boots",
    "sneakers",
    "loafers",
    "chelsea-boots",
)
ACCESSORY_STYLES: tuple[str, ...] = (
    "none",
    "lanyard-badge",
    "draped-scarf",
    "neck-headphones",
    "comms-earpiece",
    "pocket-chart",
    "stopwatch-chain",
    "messenger-strap",
    "silk-neckerchief",
    "clipboard",
)
LAPEL_PIN_STYLES: tuple[str, ...] = (
    "none",
    "diamond",
    "shield",
    "compass-star",
    "enamel-stripes",
    "quill",
)
PROP_STYLES: tuple[str, ...] = (
    "lamp",
    "lens",
    "shield",
    "notebook",
    "blueprint",
    "compass",
    "stopwatch",
    "film",
    "hourglass",
    "pulse",
    "megaphone",
    "scales",
    "wrench",
    "coffee-mug",
    "abacus-chart",
    "key",
)

BodyBuild = Literal["slim", "balanced", "broad"]
FaceShape = Literal["oval", "angular", "square", "soft", "long"]
FaceDetail = Literal["none", "freckles", "laugh-lines", "tired-eyes", "beauty-mark"]
HairStyle = Literal[
    "short-sweep",
    "side-part",
    "wavy-mid",
    "long-straight",
    "long-wavy",
    "bun-high",
    "bun-low",
    "bob-sharp",
    "curly-full",
    "afro-crop",
    "buzz",
    "undercut",
    "ponytail",
    "bald",
]
HeadwearStyle = Literal["none", "beanie", "beret", "flat-cap", "headscarf", "cap", "headband"]
FacialHairStyle = Literal["none", "stubble", "trimmed-beard", "full-beard", "mustache", "goatee"]
GlassesStyle = Literal[
    "none", "round-wire", "square-horn", "half-rim", "cat-eye", "aviator-wire", "tinted-visor"
]
OutfitStyle = Literal[
    "chore-jacket",
    "long-trench",
    "blazer-tie",
    "blazer-open",
    "ribbed-sweater",
    "cardigan",
    "utility-vest",
    "studio-hoodie",
    "turtleneck",
    "rolled-shirt",
    "lab-coat",
    "bomber-jacket",
]
BottomStyle = Literal[
    "straight-pants",
    "pleated-trousers",
    "wide-culottes",
    "midi-skirt",
    "cargo-pants",
    "cuffed-denim",
]
FootwearStyle = Literal["oxfords", "work-boots", "sneakers", "loafers", "chelsea-boots"]
AccessoryStyle = Literal[
    "none",
    "lanyard-badge",
    "draped-scarf",
    "neck-headphones",
    "comms-earpiece",
    "pocket-chart",
    "stopwatch-chain",
    "messenger-strap",
    "silk-neckerchief",
    "clipboard",
]
LapelPinStyle = Literal["none", "diamond", "shield", "compass-star", "enamel-stripes", "quill"]
PropStyle = Literal[
    "lamp",
    "lens",
    "shield",
    "notebook",
    "blueprint",
    "compass",
    "stopwatch",
    "film",
    "hourglass",
    "pulse",
    "megaphone",
    "scales",
    "wrench",
    "coffee-mug",
    "abacus-chart",
    "key",
]

_COLOR_NAME_MAP: dict[str, tuple[str, str]] = {
    "emerald": ("#2f7a4d", "#d09a3a"),
    "green": ("#2f7a4d", "#e0a22b"),
    "teal": ("#28707a", "#c9963e"),
    "cyan": ("#2f6f80", "#d49c3a"),
    "blue": ("#2f5d8c", "#6f777d"),
    "indigo": ("#47578c", "#c97416"),
    "purple": ("#6b549b", "#c9963e"),
    "magenta": ("#862b55", "#d09a3a"),
    "red": ("#9e2b25", "#3f5a6b"),
    "crimson": ("#9e2b25", "#3f5a6b"),
    "amber": ("#c97416", "#3f5a6b"),
    "orange": ("#b85d19", "#2b5d4e"),
    "yellow": ("#b8842f", "#2b5d4e"),
    "slate": ("#3f5a6b", "#b5472f"),
    "gray": ("#5b636a", "#2f5d8c"),
    "grey": ("#5b636a", "#2f5d8c"),
}

_SKIN_PALETTE = ("#edd0b7", "#e3c4a4", "#dcb795", "#c8966e", "#a9744f", "#7f5236")
_HAIR_PALETTE = ("#24221f", "#3a2f28", "#4d3826", "#6b4f32", "#595c61", "#8c7a66", "#2a2b34")
_JACKET_PALETTE = ("#5d6f68", "#33434e", "#5b636a", "#2f7a4d", "#744437", "#3d4f73", "#6d583c", "#47555e")
_SHIRT_PALETTE = ("#efe4cc", "#e9e2d3", "#e6e1d6", "#f0dfb4", "#e4e7ea")
_PANTS_PALETTE = ("#343a3b", "#262b30", "#33393e", "#2b302c", "#3b3530")

_ROLE_WARDROBE: tuple[tuple[str, dict[str, tuple[str, ...]]], ...] = (
    ("cto|architect|infra|engineer|dev|systems", {
        "outfit": ("ribbed-sweater", "chore-jacket", "rolled-shirt", "studio-hoodie", "utility-vest"),
        "prop": ("blueprint", "wrench", "notebook", "pulse", "key"),
        "accessory": ("lanyard-badge", "neck-headphones", "pocket-chart", "clipboard"),
        "lapel_pin": ("enamel-stripes", "diamond", "compass-star"),
    }),
    ("privacy|security|ciso|trust|legal|compliance", {
        "outfit": ("long-trench", "blazer-tie", "blazer-open", "turtleneck"),
        "prop": ("shield", "scales", "key", "lens"),
        "accessory": ("draped-scarf", "lanyard-badge", "comms-earpiece", "none"),
        "lapel_pin": ("shield", "quill", "diamond"),
    }),
    ("growth|cro|marketing|revenue|cmo|monetiz", {
        "outfit": ("chore-jacket", "blazer-open", "cardigan", "bomber-jacket"),
        "prop": ("lamp", "megaphone", "abacus-chart", "lens", "compass"),
        "accessory": ("pocket-chart", "silk-neckerchief", "messenger-strap", "stopwatch-chain"),
        "lapel_pin": ("diamond", "compass-star", "enamel-stripes"),
    }),
    ("ceo|coo|ops|strategy|product|cpo|chro|mentor", {
        "outfit": ("blazer-open", "cardigan", "utility-vest", "turtleneck", "long-trench"),
        "prop": ("compass", "stopwatch", "hourglass", "notebook", "film"),
        "accessory": ("draped-scarf", "stopwatch-chain", "silk-neckerchief", "clipboard"),
        "lapel_pin": ("compass-star", "diamond", "quill"),
    }),
    ("data|research|science|qa|analyst|finance|cfo", {
        "outfit": ("lab-coat", "cardigan", "utility-vest", "blazer-tie", "ribbed-sweater"),
        "prop": ("lens", "abacus-chart", "pulse", "scales", "coffee-mug"),
        "accessory": ("pocket-chart", "clipboard", "lanyard-badge", "none"),
        "lapel_pin": ("diamond", "enamel-stripes", "shield"),
    }),
)


class ModularSvgRecipe(BaseModel):
    """Strict 13-axis SVG-1 recipe matching `svg1-kit/README.md`."""

    model_config = ConfigDict(extra="forbid")

    body_build: BodyBuild = "balanced"
    face_shape: FaceShape = "oval"
    face_detail: FaceDetail = "none"
    hair: HairStyle = "short-sweep"
    headwear: HeadwearStyle = "none"
    facial_hair: FacialHairStyle = "none"
    glasses: GlassesStyle = "none"
    outfit: OutfitStyle = "chore-jacket"
    bottoms: BottomStyle = "straight-pants"
    footwear: FootwearStyle = "oxfords"
    accessory: AccessoryStyle = "none"
    lapel_pin: LapelPinStyle = "none"
    prop: PropStyle = "notebook"
    tag_code: str = ""
    ink: str = "#22231f"
    skin: str = "#dcb795"
    hair_color: str = "#3a2f28"
    jacket: str = "#5d6f68"
    shirt: str = "#efe4cc"
    pants: str = "#343a3b"
    accent: str = "#b5472f"
    secondary: str = "#d09a3a"

    @field_validator("ink", "skin", "hair_color", "jacket", "shirt", "pants", "accent", "secondary")
    @classmethod
    def _validate_hex(cls, value: str) -> str:
        raw = value.strip()
        if not _HEX_RE.match(raw):
            raise ValueError(f"invalid hex color {value!r} (expected #rrggbb)")
        return raw.lower()


def _pick(pool: tuple[str, ...], digest: bytes, offset: int, avoid: set[str] | None = None) -> str:
    idx = digest[offset % len(digest)] % len(pool)
    if avoid:
        for step in range(len(pool)):
            cand = pool[(idx + step) % len(pool)]
            if cand not in avoid:
                return cand
    return pool[idx]


def _tag_code_for(advisor_id: str, role: str) -> str:
    token = (role or advisor_id).split()[0]
    letters = re.sub(r"[^A-Za-z]", "", token)[:3].upper() or "ADV"
    num = (hashlib.sha256(advisor_id.encode("utf-8")).digest()[0] % 9) + 1
    return f"{letters}-0{num}"


def _resolve_accent_pair(color: str, digest: bytes) -> tuple[str, str]:
    raw = (color or "").strip().lower()
    if _HEX_RE.match(raw):
        return raw, "#6f777d"
    if raw in _COLOR_NAME_MAP:
        return _COLOR_NAME_MAP[raw]
    default_accents = ("#2f5d8c", "#2f7a4d", "#9e2b25", "#b85d19", "#6b549b", "#28707a")
    default_secs = ("#6f777d", "#d09a3a", "#3f5a6b", "#b8842f")
    return _pick(default_accents, digest, 11), _pick(default_secs, digest, 12)


def seed_modular_svg_recipe(
    advisor_id: str,
    *,
    role: str = "",
    color: str = "",
    existing: list[dict[str, Any]] | None = None,
    overrides: dict[str, Any] | None = None,
) -> ModularSvgRecipe:
    """Deterministically cast a role-aware, teammate-distinct SVG-1 recipe."""
    digest = hashlib.sha256(f"svg1:{advisor_id}".encode()).digest()
    existing_list = existing or []

    used_hair = {str(r.get("hair")) for r in existing_list if r.get("hair")}
    used_outfit = {str(r.get("outfit")) for r in existing_list if r.get("outfit")}
    used_prop = {str(r.get("prop")) for r in existing_list if r.get("prop")}
    used_jacket = {str(r.get("jacket", "")).lower() for r in existing_list if r.get("jacket")}

    outfit_pool: tuple[str, ...] = OUTFIT_STYLES
    prop_pool: tuple[str, ...] = PROP_STYLES
    acc_pool: tuple[str, ...] = ACCESSORY_STYLES
    pin_pool: tuple[str, ...] = LAPEL_PIN_STYLES
    role_lower = (role or "").lower()
    for pat, wardrobe in _ROLE_WARDROBE:
        if re.search(pat, role_lower):
            outfit_pool = wardrobe["outfit"]
            prop_pool = wardrobe["prop"]
            acc_pool = wardrobe["accessory"]
            pin_pool = wardrobe["lapel_pin"]
            break

    accent, secondary = _resolve_accent_pair(color, digest)
    outfit = _pick(outfit_pool, digest, 3, avoid=used_outfit)
    bottoms = _pick(BOTTOM_STYLES, digest, 4)
    footwear = _pick(FOOTWEAR_STYLES, digest, 5)
    # Stylist rule: avoid work-boots with midi-skirt
    if bottoms == "midi-skirt" and footwear == "work-boots":
        footwear = "loafers"
    accessory = _pick(acc_pool, digest, 6)
    # Stylist rule: avoid tie + scarf overlap
    if outfit == "blazer-tie" and accessory in ("draped-scarf", "silk-neckerchief"):
        accessory = "lanyard-badge"
    prop = _pick(prop_pool, digest, 7, avoid=used_prop)
    # Stylist rule: don't wear stopwatch-chain while holding stopwatch
    if prop == "stopwatch" and accessory == "stopwatch-chain":
        accessory = "pocket-chart"

    data: dict[str, Any] = {
        "body_build": _pick(BODY_BUILDS, digest, 0),
        "face_shape": _pick(FACE_SHAPES, digest, 1),
        "face_detail": _pick(FACE_DETAILS, digest, 2),
        "hair": _pick(HAIR_STYLES, digest, 8, avoid=used_hair),
        "headwear": "none" if digest[9] % 5 != 0 else _pick(HEADWEAR_STYLES[1:], digest, 9),
        "facial_hair": "none" if digest[10] % 3 != 0 else _pick(FACIAL_HAIR_STYLES[1:], digest, 10),
        "glasses": "none" if digest[13] % 2 == 0 else _pick(GLASSES_STYLES[1:], digest, 13),
        "outfit": outfit,
        "bottoms": bottoms,
        "footwear": footwear,
        "accessory": accessory,
        "lapel_pin": _pick(pin_pool, digest, 14),
        "prop": prop,
        "tag_code": _tag_code_for(advisor_id, role),
        "ink": "#22231f",
        "skin": _pick(_SKIN_PALETTE, digest, 15),
        "hair_color": _pick(_HAIR_PALETTE, digest, 16),
        "jacket": _pick(_JACKET_PALETTE, digest, 17, avoid=used_jacket),
        "shirt": _pick(_SHIRT_PALETTE, digest, 18),
        "pants": _pick(_PANTS_PALETTE, digest, 19),
        "accent": accent,
        "secondary": secondary,
    }
    if overrides:
        for k, v in overrides.items():
            if v is not None:
                data[k] = v
    return ModularSvgRecipe.model_validate(data)

"""enginelib.board.svg1_recipe — the strict SVG-1 recipe: 13 traits and 8 colors.

The engine never picks a trait for an advisor: there are no defaults, no palettes and no casting
here, and a recipe that leaves something out is refused with the names of what is missing.
"""
from __future__ import annotations

import re
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, field_validator

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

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


class ModularSvgRecipe(BaseModel):
    """What an advisor decided to look like. Every trait and color is the advisor's own choice."""

    model_config = ConfigDict(extra="forbid")

    body_build: BodyBuild
    face_shape: FaceShape
    face_detail: FaceDetail
    hair: HairStyle
    headwear: HeadwearStyle
    facial_hair: FacialHairStyle
    glasses: GlassesStyle
    outfit: OutfitStyle
    bottoms: BottomStyle
    footwear: FootwearStyle
    accessory: AccessoryStyle
    lapel_pin: LapelPinStyle
    prop: PropStyle
    ink: str
    skin: str
    hair_color: str
    jacket: str
    shirt: str
    pants: str
    accent: str
    secondary: str
    tag_code: str = ""

    @field_validator("ink", "skin", "hair_color", "jacket", "shirt", "pants", "accent", "secondary")
    @classmethod
    def _validate_hex(cls, value: str) -> str:
        raw = value.strip()
        if not _HEX_RE.match(raw):
            raise ValueError(f"invalid hex color {value!r} (expected #rrggbb)")
        return raw.lower()


#: Trait -> its possible values; an empty tuple means a `#rrggbb` color.
TRAITS: dict[str, tuple[str, ...]] = {
    name: get_args(field.annotation)
    for name, field in ModularSvgRecipe.model_fields.items()
    if field.is_required()
}


def missing_traits(recipe: dict[str, Any]) -> list[str]:
    return [name for name in TRAITS if recipe.get(name) in (None, "")]

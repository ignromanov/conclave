"""enginelib.board.look — which parts of its look an advisor has not made itself yet."""
from __future__ import annotations

from pathlib import Path

from enginelib.board.models import BoardTheme
from enginelib.board.personality_avatar import find_avatar_yaml_path, read_avatar_file

#: The look older engines gave every new board.
_OLD_DEFAULT_LOOK = {
    "surface": "cork", "tint": "", "frame": "walnut", "fastener": "pin", "lettering": "serif",
    "accent": "#2f5d8c", "motto": "", "backdrop_svg": "",
}


def unmade_parts(advisor_id: str, data_root: Path, theme: BoardTheme) -> list[str]:
    """Short phrases for the session start; empty when the whole look is the advisor's own."""
    parts: list[str] = []
    avatar = read_avatar_file(find_avatar_yaml_path(advisor_id, data_root))
    if avatar is None:
        parts.append("no avatar")
    elif avatar.format == "modular_svg" and avatar.schema_version < 2:
        parts.append("avatar from an older engine that filled traits in")
    look = theme.model_dump(include=set(_OLD_DEFAULT_LOOK))
    if look == _OLD_DEFAULT_LOOK:
        parts.append("board look from an older engine")
    elif look == BoardTheme().model_dump(include=set(_OLD_DEFAULT_LOOK)):
        parts.append("bare board")
    return parts

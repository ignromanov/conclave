"""enginelib.board.code_root — whether a folder may stand as a project's code root (Spec 126, 5.3).

A script with no `needs` and the built-ins are given the code root without a grant, so a folder
that holds more than the one project must not pass for it: a session can be opened anywhere.
"""
from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

# Folders of the system, of homes and of temporary files. A code folder may lie in one of them,
# but must neither be one nor hold one.
_SHARED = (
    "/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/dev", "/proc", "/sys", "/boot", "/run",
    "/var", "/opt", "/srv", "/root", "/home", "/mnt", "/media", "/tmp", "/var/tmp",
    "/private", "/private/etc", "/private/var", "/private/tmp", "/var/folders", "/System",
    "/Library", "/Applications", "/Users", "/Volumes",
)


# The names DATA has inside its project's folder.
_DATA_NAMES = (".conclave", ".ai")


class _Entry(Protocol):
    data_root: str
    code_root: str | None


def _resolved(path: Path) -> Path | None:
    try:
        return path.resolve()
    except (OSError, RuntimeError):  # a link that loops
        return None


def _is_checkout(folder: Path) -> bool:
    return os.path.exists(folder / ".git")  # a folder, or the file of a worktree or submodule


def _holds(code: Path, data: Path) -> bool:
    """Whether DATA is a direct child of the folder, itself or through a link there, and under a
    name that says the folder is its project: one of `_DATA_NAMES`, or any in a git checkout."""
    names = [data.name] if data.parent == code else []
    try:
        with os.scandir(code) as entries:
            names += [e.name for e in entries if e.is_symlink() and _resolved(Path(e.path)) == data]
    except OSError:
        pass
    return bool(names) and (_is_checkout(code) or any(n in _DATA_NAMES for n in names))


def _is_workspace(code: Path, data: Path) -> bool:
    """A folder where clones are kept: no checkout itself, two or more directly in it besides
    DATA. It has no `.git` of its own, so none of them is its submodule."""
    if _is_checkout(code):
        return False
    try:
        with os.scandir(code) as entries:
            clones = sum(
                e.is_dir(follow_symlinks=False)
                and _is_checkout(Path(e.path))
                and _resolved(Path(e.path)) != data
                for e in entries
            )
    except FileNotFoundError:
        return False
    except OSError:  # what cannot be looked into is not taken
        return True
    return clones >= 2


def _sibling_clone(code: Path, data: Path) -> bool:
    """A repository cloned beside the DATA repository, with no DATA of its own."""
    return (
        code.parent == data.parent
        and (code / ".git").exists()
        and not (code / ".conclave").exists()
    )


def why_not(data_root: Path, code: Path, projects: Iterable[_Entry]) -> str:
    """Why `code` is not taken as the code root of the project at `data_root`, or nothing.
    `projects` are the ones the room knows; all paths are compared with links followed."""
    data, code = data_root.resolve(), code.resolve()
    if code == Path(code.anchor):
        return "it is the root of the disk"
    if Path.home().resolve().is_relative_to(code):
        return "it is or holds the home folder"
    shared = (_resolved(Path(p)) for p in (*_SHARED, tempfile.gettempdir()))
    if any(folder and folder.is_relative_to(code) for folder in shared):
        return "it is or holds a folder of the system or of temporary files"
    if _is_workspace(code, data):
        return "it holds several git repositories and is none itself"
    own = _holds(code, data)
    if not own and not _sibling_clone(code, data):
        return (
            "it is no git checkout with the project's data in it, holds no .conclave or .ai of "
            "this project, and is not a repository beside the data"
        )
    for entry in projects:
        theirs = _resolved(Path(entry.data_root))
        if theirs is None or theirs == data or not theirs.is_dir():
            continue
        if theirs.is_relative_to(code):
            return "it holds the data of another project the room knows"
        said = [Path(entry.code_root)] if entry.code_root else []
        if theirs.name == ".conclave":
            said.append(theirs.parent)
        for folder in filter(None, map(_resolved, said)):
            # A recorded folder that is not theirs by the same rule takes nothing from others.
            if not folder.is_dir() or not folder.is_relative_to(code):
                continue
            if _is_workspace(folder, theirs) or not (
                _holds(folder, theirs) or _sibling_clone(folder, theirs)
            ):
                continue
            # The same folder for both: the one whose data is in it has the better claim.
            if folder != code or not own:
                return "it holds the code of another project the room knows"
    return ""

"""The book of grants: it allows exactly the bytes and needs the operator saw, and nothing on doubt."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from engine.live import sandbox
from enginelib.board.files import BoardDamagedError, atomic_write_text
from enginelib.board.grants import STEERING, STEERING_PREFIXES, Grant, GrantBook, check_needs
from enginelib.board.live import Needs

SHA = "a" * 64
OTHER_SHA = "a" * 63 + "b"


def _needs(**asked) -> Needs:
    return Needs(**asked)


def _asked() -> Needs:
    return _needs(network=["api.example.com", "files.example.org"], secrets=["API_TOKEN"],
                  read=["notes", "data/counts.json"])


ROOT = "/invented/alpha/.conclave"
OTHER_ROOT = "/invented/beta/.conclave"


def _grant(project: str = "prj_1", file: str = "sage-cto/ci.py", **changed) -> Grant:
    fields = {
        "project_id": project, "data_root": ROOT, "file": file, "sha256": SHA, "needs": _asked(),
        "granted_at": "2026-12-27T10:00:00Z", "text": "print('hi')\n",
    }
    return Grant(**{**fields, **changed})


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch) -> Path:
    """A home of its own, so that no test can reach the real one."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(home / ".conclave" / "room"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return home


@pytest.fixture
def book(home) -> GrantBook:
    return GrantBook()


def _file(home: Path) -> Path:
    return home / ".conclave" / "room" / "grants.json"


def _allows(book: GrantBook, **changed) -> bool:
    asked = {"project_id": "prj_1", "data_root": ROOT, "file": "sage-cto/ci.py", "sha256": SHA, "needs": _asked()}
    return book.allows(**{**asked, **changed})


# ── what a grant covers ───────────────────────────────────────────────────


def test_nothing_is_allowed_before_a_grant(book):
    assert not _allows(book)
    assert book.last("prj_1", ROOT, "sage-cto/ci.py") is None


def test_a_grant_allows_what_was_granted_in_another_book(book, home):
    book.give(_grant())
    assert _allows(GrantBook())
    assert GrantBook(home / ".conclave" / "room").last("prj_1", ROOT, "sage-cto/ci.py") == _grant()


def test_order_and_duplicates_of_needs_do_not_matter(book):
    book.give(_grant())
    same = _needs(network=["files.example.org", "api.example.com", "api.example.com"],
                  secrets=["API_TOKEN", "API_TOKEN"], read=["data/counts.json", "notes"])
    assert _allows(book, needs=same)


@pytest.mark.parametrize("changed", [
    {"sha256": OTHER_SHA},
    {"project_id": "prj_2"},
    {"file": "sage-cto/other.py"},
    {"needs": _needs()},
])
def test_another_file_bytes_or_project_is_not_allowed(book, changed):
    book.give(_grant())
    assert not _allows(book, **changed)


@pytest.mark.parametrize("field,values", [
    ("network", ["api.example.com", "files.example.org", "more.example.com"]),
    ("network", ["api.example.com"]),
    ("network", ["API.example.com", "files.example.org"]),
    ("secrets", ["API_TOKEN", "MORE_TOKEN"]),
    ("secrets", []),
    ("read", ["notes"]),
    ("read", ["notes", "data/counts.json", "more"]),
])
def test_one_need_more_or_less_is_not_allowed(book, field, values):
    book.give(_grant())
    assert not _allows(book, needs=_asked().model_copy(update={field: values}))


def test_a_new_grant_replaces_the_old_one_of_that_file(book):
    book.give(_grant())
    book.give(_grant(file="sage-cto/other.py"))
    book.give(_grant(sha256=OTHER_SHA, text="print('new')\n"))
    assert not _allows(book)
    assert _allows(book, sha256=OTHER_SHA)
    assert book.last("prj_1", ROOT, "sage-cto/ci.py").text == "print('new')\n"
    assert _allows(book, file="sage-cto/other.py")


def test_the_kept_text_does_not_decide(book):
    book.give(_grant(text="something else entirely"))
    assert _allows(book)


def test_revoke_takes_back_only_that_grant(book):
    book.give(_grant())
    book.give(_grant(project="prj_2"))
    assert book.revoke("prj_1", ROOT, "sage-cto/ci.py")
    assert not _allows(book)
    assert book.last("prj_1", ROOT, "sage-cto/ci.py") is None
    assert _allows(book, project_id="prj_2")
    assert not book.revoke("prj_1", ROOT, "sage-cto/ci.py")


def test_revoke_in_an_empty_book_writes_nothing(book, home):
    assert not book.revoke("prj_1", ROOT, "sage-cto/ci.py")
    assert not _file(home).exists()


def test_needs_that_may_not_be_granted_are_not_kept(book, home):
    with pytest.raises(ValueError):
        book.give(_grant(needs=_needs(network=["*"])))
    assert not _file(home).exists()


def test_a_read_path_that_now_leads_to_keys_stops_the_grant(book, home):
    target = home / "shared"
    target.mkdir()
    needs = _needs(read=["~/shared"])
    book.give(_grant(needs=needs))
    assert _allows(book, needs=needs)
    target.rmdir()
    (home / ".ssh").mkdir()
    target.symlink_to(home / ".ssh")
    assert not _allows(book, needs=needs)


# ── the file ──────────────────────────────────────────────────────────────


def test_the_file_is_private_from_the_start(book, home, monkeypatch):
    modes = []
    replace = os.replace

    def seen(source, target):
        modes.append(os.stat(source).st_mode & 0o777)
        replace(source, target)

    monkeypatch.setattr(os, "replace", seen)
    old = os.umask(0)
    try:
        book.give(_grant())
        book.give(_grant(file="sage-cto/other.py"))
    finally:
        os.umask(old)
    assert modes == [0o600, 0o600]
    assert _file(home).stat().st_mode & 0o777 == 0o600


def test_a_change_is_on_the_disk_before_it_is_reported(book, home, monkeypatch):
    done = []
    fsync, replace = os.fsync, os.replace

    def synced(fd):
        done.append("folder" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        fsync(fd)

    def replaced(source, target):
        done.append("replace")
        replace(source, target)

    monkeypatch.setattr(os, "fsync", synced)
    monkeypatch.setattr(os, "replace", replaced)
    book.give(_grant())
    assert done == ["file", "replace", "folder"]
    done.clear()
    assert book.revoke("prj_1", ROOT, "sage-cto/ci.py")
    assert done == ["file", "replace", "folder"]
    done.clear()
    atomic_write_text(home / "other.json", "{}")
    assert done == ["replace"]


def test_a_folder_that_will_not_sync_does_not_unmake_a_change(book, home, monkeypatch):
    fsync = os.fsync

    def failing(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("invented")
        fsync(fd)

    monkeypatch.setattr(os, "fsync", failing)
    book.give(_grant())
    assert book.last("prj_1", ROOT, "sage-cto/ci.py") is not None
    assert book.revoke("prj_1", ROOT, "sage-cto/ci.py")
    assert book.last("prj_1", ROOT, "sage-cto/ci.py") is None


def _entry(**changed) -> dict:
    return {**_grant().model_dump(mode="json"), **changed}


@pytest.mark.parametrize("content", [
    b"", b"{", b"\xff\xfe", b"[]", b"{}", b"null", b"[" * 100_000,
    json.dumps({"version": 2, "grants": [_entry()]}).encode(),
    json.dumps({"grants": [_entry()]}).encode(),
    json.dumps({"version": 1, "grants": [_entry(until="2027-01-01")]}).encode(),
    json.dumps({"version": 1, "grants": [_entry(), {"file": "x"}]}).encode(),
    json.dumps({"version": 1, "grants": [_entry()], "revoked": []}).encode(),
])
def test_a_damaged_or_foreign_file_allows_nothing_and_stays(book, home, content):
    _file(home).parent.mkdir(parents=True)
    _file(home).write_bytes(content)
    assert not _allows(book)
    assert book.last("prj_1", ROOT, "sage-cto/ci.py") is None
    with pytest.raises(BoardDamagedError, match="nothing was written"):
        book.give(_grant())
    with pytest.raises(BoardDamagedError):
        book.revoke("prj_1", ROOT, "sage-cto/ci.py")
    assert _file(home).read_bytes() == content


def test_a_text_that_cannot_be_written_leaves_the_book_as_it_was(book, home):
    book.give(_grant())
    before = _file(home).read_bytes()
    with pytest.raises(ValueError):
        book.give(_grant(sha256=OTHER_SHA, text="\udcff"))
    assert _file(home).read_bytes() == before
    assert list(_file(home).parent.iterdir()) == [_file(home)]


# ── two engines at once ───────────────────────────────────────────────────


def test_writers_at_once_lose_nothing(book):
    old = [f"sage-cto/old{n}.py" for n in range(20)]
    new = [f"sage-cto/new{n}.py" for n in range(20)]
    for file in old:
        book.give(_grant(file=file))
    with ThreadPoolExecutor(8) as pool:
        jobs = [pool.submit(GrantBook().revoke, "prj_1", ROOT, file) for file in old]
        jobs += [pool.submit(GrantBook().give, _grant(file=file)) for file in new]
        for job in jobs:
            job.result()
    assert [f for f in old if _allows(book, file=f)] == []
    assert [f for f in new if not _allows(book, file=f)] == []


_WRITER = """
import sys
from enginelib.board.grants import Grant, GrantBook
from enginelib.board.live import Needs

who = sys.argv[1]
print("ready", flush=True)
sys.stdin.readline()
for n in range(40):
    GrantBook().revoke("prj_1", "/invented/alpha/.conclave", f"{who}/old{n}.py")
    GrantBook().give(Grant(project_id="prj_1", data_root="/invented/alpha/.conclave", file=f"{who}/new{n}.py", sha256="a" * 64,
                           needs=Needs(), granted_at="2026-12-27T10:00:00Z", text=""))
"""


def test_two_processes_lose_nothing(book):
    for who in ("one", "two"):
        for n in range(40):
            book.give(_grant(file=f"{who}/old{n}.py", needs=_needs()))
    scripts = str(Path(__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": scripts}
    running = [
        subprocess.Popen([sys.executable, "-c", _WRITER, who], env=env, text=True,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        for who in ("one", "two")
    ]
    try:
        assert [proc.stdout.readline() for proc in running] == ["ready\n", "ready\n"]
        for proc in running:  # both are loaded: let them go together
            proc.stdin.write("go\n")
            proc.stdin.flush()
        for proc in running:
            proc.communicate(timeout=60)
    finally:
        for proc in running:
            proc.kill()
    assert [proc.returncode for proc in running] == [0, 0]
    for who in ("one", "two"):
        for n in range(40):
            assert book.last("prj_1", ROOT, f"{who}/old{n}.py") is None
            assert book.last("prj_1", ROOT, f"{who}/new{n}.py") is not None


# ── what may be asked for ─────────────────────────────────────────────────


@pytest.mark.parametrize("needs", [
    {},
    {"network": ["api.github.com", "xn--bcher-kva.example", "A-1.Example.COM"]},
    {"secrets": ["GH_TOKEN", "A", "TOKEN_2"]},
    {"read": ["notes", "./data/counts.json", "a..b/..c", ".github"]},
    {"read": ["~/projects/other", "/opt/data", "/var/log/app.log"]},
])
def test_an_ordinary_ask_passes(needs):
    check_needs(_needs(**needs))


@pytest.mark.parametrize("host", [
    "*", "*.example.com", "api.*.com", "127.0.0.1", "10.1", "0x7f.0x1", "2130706433", "::1",
    "[::1]", "fe80::1%en0", "https://api.example.com", "api.example.com/path",
    "api.example.com:443", "user@example.com", "example.com.", ".example.com", "-a.example.com",
    "a..example.com", "", " api.example.com", "api.example.com\n", "exämple.com",
    "a" * 64 + ".com", "localhost", "app.localhost", "mac.local", "localhost.localdomain",
])
def test_a_host_that_is_not_one_plain_name_is_refused(host):
    with pytest.raises(ValueError, match="network"):
        check_needs(_needs(network=["api.example.com", host]))


@pytest.mark.parametrize("name", [
    "gh_token", "1TOKEN", "_TOKEN", "GH-TOKEN", "GH TOKEN", "GH_TOKEN\n", "", "A=B", "ТОКЕН",
    "PATH", "HOME", "LD_PRELOAD", "DYLD_INSERT_LIBRARIES", "NODE_OPTIONS", "PYTHONPATH",
])
def test_a_secret_name_that_is_not_one_is_refused(name):
    with pytest.raises(ValueError, match="secret"):
        check_needs(_needs(secrets=[name]))


def test_every_variable_the_sandbox_refuses_is_refused_here(tmp_path):
    for name in [*STEERING, *(f"{p}X" for p in STEERING_PREFIXES)]:
        with pytest.raises(ValueError):
            check_needs(_needs(secrets=[name]))
        with pytest.raises(sandbox.RunRefused, match="cannot be given"):
            sandbox.build_settings(
                sandbox.Access(read=(), env={name: "x"}), tmp_path, tmp_path, tmp_path
            )


def test_a_refused_value_is_not_repeated():
    for needs in (_needs(secrets=["invented-value-123"]),
                  _needs(network=["https://invented-value-123@example.com"])):
        with pytest.raises(ValueError) as refusal:
            check_needs(needs)
        assert "invented-value-123" not in str(refusal.value)


@pytest.mark.parametrize("path", [
    "..", "../other", "notes/../../other", "a/..",
    "", "a\nb", "a\x00b", "notes/*", "data?", "[a]", "~nobody/notes",
    "/", "//", "~", "~/", "/opt/..",
    "~/.ssh", "~/.ssh/id_ed25519", "~/.SSH", "~/.claude/projects", "~/.Config/gh", "~/.aws",
    "~/.conclave/room", "~/.conclave/room/grants.json", "~/.conclave",
    "~/notes/../.ssh",
])
def test_a_read_path_out_of_bounds_is_refused(path):
    with pytest.raises(ValueError, match="read"):
        check_needs(_needs(read=[path]))


def test_home_and_what_holds_it_are_refused_in_any_case(home):
    for path in (home, home.parent, str(home).upper(), str(home / ".ssh").upper()):
        with pytest.raises(ValueError):
            check_needs(_needs(read=[str(path)]))


def test_a_normal_folder_of_the_home_passes(home):
    check_needs(_needs(read=["~/Librarian", "~/notes/.github", "~/a.b", str(home) + "x"]))


@pytest.mark.parametrize("path", [
    "~/.claude.json", "~/.git-credentials", "~/.gitconfig", "~/.netrc", "~/.npmrc", "~/.pypirc",
    "~/.gnupg", "~/.docker/config.json", "~/.kube", "~/.sshx", "~/.anything/below/it",
    "~/Library", "~/Library/Keychains", "~/library/Cookies", "~/notes/../.netrc",
])
def test_hidden_names_of_the_home_and_library_are_refused(path):
    with pytest.raises(ValueError, match="read"):
        check_needs(_needs(read=[path]))


def test_a_hidden_name_that_is_a_link_is_refused_both_ways(home, tmp_path):
    dotfiles = home / "dotfiles"
    dotfiles.mkdir()
    (dotfiles / "netrc").write_text("invented")
    (home / ".netrc").symlink_to(dotfiles / "netrc")
    (home / ".elsewhere").symlink_to(tmp_path)
    for path in ("~/.netrc", dotfiles, dotfiles / "netrc", "~/.elsewhere/below"):
        with pytest.raises(ValueError):
            check_needs(_needs(read=[str(path)]))


@pytest.mark.parametrize("path", [
    "/System", "/System/Volumes", "/System/Volumes/Data", "/System/Volumes/Data/Users/me/.ssh",
    "/system/volumes/data", "/.vol", "/.vol/16777220/2", "/.VOL/1",
])
def test_a_second_spelling_of_the_disk_is_refused(path):
    with pytest.raises(ValueError, match="read"):
        check_needs(_needs(read=[path]))


def test_a_folder_beside_the_second_spellings_passes():
    check_needs(_needs(read=["/System/Library/Fonts", "/.volumes"]))


@pytest.mark.parametrize("path", [
    ".env", "web/.env.production", ".envs/x", "a.pem", "certs/B.KEY", "x/.git/config",
    ".claude/settings.local.json", "~/p/a.pem", "/opt/data/.ENV",
])
def test_a_name_that_is_never_readable_is_refused(path):
    with pytest.raises(ValueError, match="never readable"):
        check_needs(_needs(read=[path]))


def test_the_whole_project_passes():
    check_needs(_needs(read=[".", "./"]))


def test_a_link_to_keys_or_home_is_refused(home, tmp_path):
    (home / ".ssh").mkdir()
    link = tmp_path / "innocent"
    link.symlink_to(home / ".ssh")
    wide = tmp_path / "wide"
    wide.symlink_to(home)
    for path in (link, link / "id_ed25519", wide, wide / ".aws"):
        with pytest.raises(ValueError):
            check_needs(_needs(read=[str(path)]))


def test_a_private_folder_that_is_a_link_is_refused_where_it_leads(home, tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (home / ".aws").symlink_to(vault)
    for path in (vault, vault / "credentials"):
        with pytest.raises(ValueError):
            check_needs(_needs(read=[str(path)]))


def test_the_moved_settings_of_claude_and_the_room_are_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    for name in ("claude", "claude/projects", "room", "room/grants.json"):
        with pytest.raises(ValueError):
            check_needs(_needs(read=[str(tmp_path / name)]))


@pytest.mark.parametrize("path", [
    ".git", "web/.GIT", ".git/modules", "vendor/.git/refs", ".claude", "web/.Claude", ".claude/",
    "/opt/data/.git", "/opt/data/.git/info", "/opt/data/.claude",
])
def test_the_folder_of_a_never_readable_file_is_not_given(path):
    with pytest.raises(ValueError, match="read path"):
        check_needs(_needs(read=[path]))


@pytest.mark.parametrize("name", [".git", ".git/info", ".claude"])
def test_a_link_to_such_a_folder_is_refused_where_it_leads(tmp_path, name):
    (tmp_path / "p" / name).mkdir(parents=True)
    (tmp_path / "p" / "innocent").symlink_to(tmp_path / "p" / name)
    with pytest.raises(ValueError, match="read path"):
        check_needs(_needs(read=[str(tmp_path / "p" / "innocent")]))


def test_a_folder_inside_a_worktree_of_claude_is_still_given(tmp_path):
    check_needs(_needs(read=[
        str(tmp_path / ".claude" / "worktrees" / "w" / "src"), ".claude/worktrees/w",
    ]))


@pytest.mark.parametrize("path", [".git/modules/sub/config", "p/.git/modules/a/b/CONFIG"])
def test_the_config_of_a_submodule_is_never_readable(path):
    with pytest.raises(ValueError, match="never readable"):
        check_needs(_needs(read=[path]))


# ── the root it was given at ──────────────────────────────────────────────


def test_another_root_with_the_same_id_and_bytes_is_not_allowed(book):
    book.give(_grant())
    assert not _allows(book, data_root=OTHER_ROOT)
    assert book.last("prj_1", OTHER_ROOT, "sage-cto/ci.py") is None


def test_two_roots_with_one_id_keep_a_grant_each(book):
    book.give(_grant())
    book.give(_grant(data_root=OTHER_ROOT, sha256=OTHER_SHA))
    assert _allows(book) and _allows(book, data_root=OTHER_ROOT, sha256=OTHER_SHA)
    assert book.revoke("prj_1", OTHER_ROOT, "sage-cto/ci.py")
    assert _allows(book) and not _allows(book, data_root=OTHER_ROOT, sha256=OTHER_SHA)


def test_a_record_without_a_root_never_matches(book, home):
    book.give(_grant())
    path = _file(home)
    stored = json.loads(path.read_text(encoding="utf-8"))
    del stored["grants"][0]["data_root"]
    path.write_text(json.dumps(stored), encoding="utf-8")
    for root in (ROOT, "", ".", str(Path.cwd())):
        assert not _allows(book, data_root=root)

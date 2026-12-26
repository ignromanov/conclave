"""The last results of data stickers: what survives a failure, and when a source is due."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from enginelib.board.live import BuiltinSource, parse_result
from enginelib.board.live_cache import LiveCache, next_due, source_key
from enginelib.board.store import BoardStore


def _nested(depth: int) -> list:
    data: list = []
    for _ in range(depth):
        data = [data]
    return data


NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
MINUTE, HOUR = timedelta(minutes=1), timedelta(hours=1)


def _source(every: str = "1m", name: str = "open-prs") -> BuiltinSource:
    return BuiltinSource(type="builtin", name=name, every=every)


def _number(value: int):
    return parse_result(json.dumps({"show": "number", "value": value}))


@pytest.fixture
def cache(tmp_path):
    return LiveCache(BoardStore(tmp_path), "vera-cto")


def _file(tmp_path):
    return tmp_path / "agent-memory/advisors/boards/.runtime/live/vera-cto.json"


def _fail(cache, source, now=NOW, status="failed"):
    return cache.bad("a", source, status, "exit", "it broke", now)


def test_a_good_run_is_kept_across_instances(cache, tmp_path):
    cache.good("a", _source(), _number(74), NOW)
    entry = LiveCache(BoardStore(tmp_path), "vera-cto").load()["a"]
    assert (entry.status, entry.as_of, entry.tried_at) == (
        "ok", "2026-12-26T12:00:00Z", "2026-12-26T12:00:00Z",
    )
    assert entry.source_key == source_key(_source())
    assert _file(tmp_path).is_file()


def test_the_time_the_result_states_wins(cache):
    result = parse_result('{"show": "number", "value": 1, "as_of": "2026-12-20T00:00:00Z"}')
    assert cache.good("a", _source(), result, NOW).as_of == "2026-12-20T00:00:00Z"


def test_a_failure_keeps_the_last_good_value(cache):
    cache.good("a", _source(), _number(74), NOW)
    _fail(cache, _source(), NOW + MINUTE)
    entry = cache.load()["a"]
    assert entry.result is not None and entry.result["value"] == 74
    assert entry.as_of == "2026-12-26T12:00:00Z"
    assert (entry.status, entry.failures, entry.reason_code, entry.reason) == (
        "failed", 1, "exit", "it broke",
    )
    assert [value for _, value in entry.points] == [74.0]


def test_history_keeps_sixty_points(cache):
    for i in range(61):
        entry = cache.good("a", _source(), _number(i), NOW + i * MINUTE)
    assert len(entry.points) == 60
    assert entry.points[0] == ("2026-12-26T12:01:00Z", 1.0)
    absent = parse_result('{"show": "absent", "reason": "no data"}')
    after = cache.good("a", _source(), absent, NOW + 61 * MINUTE)
    assert after.points == entry.points
    assert cache.load()["a"].points == entry.points


def test_a_new_source_starts_clean(cache):
    old = cache.good("a", _source(), _number(74), NOW)
    other = _source(name="open-issues")
    assert next_due(old, other, NOW) == NOW
    entry = _fail(cache, other)
    assert (entry.result, entry.as_of, entry.points, entry.failures) == (None, None, [], 1)


def test_a_source_that_never_ran_is_due_now():
    assert next_due(None, _source(), NOW) == NOW


def test_backoff(cache):
    source = _source()
    for _ in range(2):
        entry = _fail(cache, source)
    assert next_due(entry, source, NOW) == NOW + MINUTE
    assert next_due(_fail(cache, source), source, NOW) == NOW + HOUR
    good = cache.good("a", source, _number(1), NOW)
    assert next_due(good, source, NOW) == NOW + MINUTE


def test_backoff_never_shortens_a_long_interval(cache):
    source = _source("6h")
    for _ in range(3):
        entry = _fail(cache, source)
    assert next_due(entry, source, NOW) == NOW + 6 * HOUR


def test_blocked_is_not_a_failure(cache):
    entry = _fail(cache, _source(), status="blocked")
    assert (entry.status, entry.failures) == ("blocked", 0)
    assert next_due(entry, _source(), NOW) == NOW + MINUTE


def test_blocked_after_failures_is_due_after_every(cache):
    for _ in range(3):
        _fail(cache, _source())
    entry = _fail(cache, _source(), status="blocked")
    assert entry.failures == 3
    assert next_due(entry, _source(), NOW) == NOW + MINUTE


def test_a_try_from_the_future_is_due_now(cache):
    entry = cache.good("a", _source(), _number(1), NOW + HOUR)
    assert next_due(entry, _source(), NOW) == NOW


def test_drop_missing(cache):
    cache.good("a", _source(), _number(1), NOW)
    cache.good("b", _source(), _number(2), NOW)
    cache.drop_missing({"b", "c"})
    assert set(cache.load()) == {"b"}


@pytest.mark.parametrize(
    "garbage",
    [b"{", b"\xff\xfe", b"[]", b'{"items": []}', b"[" * 200_000],
    ids=["cut", "not-utf8", "list", "items-list", "too-deep"],
)
def test_damaged_cache_reads_as_empty(cache, tmp_path, garbage):
    _file(tmp_path).parent.mkdir(parents=True)
    _file(tmp_path).write_bytes(garbage)
    assert cache.load() == {}
    cache.good("a", _source(), _number(1), NOW)
    assert set(cache.load()) == {"a"}


@pytest.mark.parametrize(
    "damage",
    [
        {"tried_at": "yesterday"},
        {"as_of": "0001-01-01T00:00:00+05:00"},
        {"result": {"show": "number", "value": "74"}},
        {"points": [["2026-12-26T12:00:00Z", float("nan")]]},
        {"status": "fine"},
        {"points": [["yesterday", 1.0]]},
        {"points": [["\udcff", 1.0]]},
        {"reason": "\udcff"},
        {"reason_code": "\udcff"},
        {"result": {"show": "number", "value": 1, "extra": "\udcff"}},
        {"result": {"show": "number", "value": 1, "extra": _nested(300)}},
        {"result": {"show": "number", "value": 1, "extra": _nested(600)}},
    ],
    ids=[
        "tried-at", "as-of", "result", "nan-point", "status", "point-time",
        "point-surrogate", "reason", "reason-code", "result-extra",
        "deep-300", "deep-600",
    ],
)
def test_a_damaged_entry_fails_alone(cache, tmp_path, damage):
    cache.good("a", _source(), _number(1), NOW)
    cache.good("b", _source(), _number(2), NOW)
    data = json.loads(_file(tmp_path).read_text(encoding="utf-8"))
    data["items"]["a"].update(damage)
    _file(tmp_path).write_text(json.dumps(data), encoding="utf-8")
    assert set(cache.load()) == {"b"}
    cache.good("b", _source(), _number(3), NOW)
    assert set(cache.load()) == {"b"}


def test_an_item_id_that_is_not_valid_text_is_left_out(cache, tmp_path):
    cache.good("a", _source(), _number(1), NOW)
    data = json.loads(_file(tmp_path).read_text(encoding="utf-8"))
    data["items"]["\udcff"] = data["items"]["a"]
    _file(tmp_path).write_text(json.dumps(data), encoding="utf-8")
    assert set(cache.load()) == {"a"}
    cache.good("b", _source(), _number(2), NOW)
    assert set(cache.load()) == {"a", "b"}


@pytest.mark.parametrize(
    "write",
    [
        lambda cache: cache.good("b", _source(), _number(2), NOW),
        lambda cache: _fail(cache, _source()),
        lambda cache: cache.drop_missing(set()),
    ],
    ids=["good", "bad", "drop-missing"],
)
def test_a_read_that_fails_stops_the_write(cache, tmp_path, monkeypatch, write):
    cache.good("a", _source(), _number(1), NOW)
    before = _file(tmp_path).read_bytes()
    real = Path.read_text

    def flaky(path, *args, **kwargs):
        if path == cache.path:
            raise OSError("try again")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky)
    assert cache.load() == {}
    with pytest.raises(OSError, match="try again"):
        write(cache)
    assert _file(tmp_path).read_bytes() == before


def test_a_code_that_is_not_valid_text_is_still_stored(cache):
    cache.bad("a", _source(), "failed", "exit \udcff", "it broke", NOW)
    assert cache.load()["a"].reason_code == "exit ?"


def test_concurrent_writers_lose_nothing(tmp_path):
    ids = [f"item-{i}" for i in range(8)]

    def write(item_id: str) -> None:
        cache = LiveCache(BoardStore(tmp_path), "vera-cto")
        for n in range(10):
            cache.good(item_id, _source(), _number(n), NOW + n * MINUTE)

    with ThreadPoolExecutor(len(ids)) as pool:
        list(pool.map(write, ids))
    entries = LiveCache(BoardStore(tmp_path), "vera-cto").load()
    assert {i: len(e.points) for i, e in entries.items()} == dict.fromkeys(ids, 10)


def test_a_reason_that_is_not_valid_text_is_still_stored(cache):
    cache.bad("a", _source(), "failed", "exit", "bad byte \udcff", NOW)
    assert cache.load()["a"].reason == "bad byte ?"


def test_cache_is_ignored_by_git(cache, tmp_path):
    cache.good("a", _source(), _number(1), NOW)
    ignore = tmp_path / "agent-memory/advisors/boards/.runtime/.gitignore"
    assert ignore.read_text(encoding="utf-8") == "*\n"


@pytest.mark.parametrize(("typed", "stored"), [
    ("20261226T100000Z", "2026-12-26T10:00:00Z"),
    ("2026-12-26T10", "2026-12-26T10:00:00Z"),
    ("2026-12-26T10:00:00+03", "2026-12-26T07:00:00Z"),
    ("2026-12-26T10:00:00,5Z", "2026-12-26T10:00:00Z"),
    ("2026-W52-6", "2026-12-26T00:00:00Z"),
])
def test_the_time_of_a_value_is_written_one_way(cache, typed, stored):
    result = parse_result(json.dumps({"show": "number", "value": 1, "as_of": typed}))

    entry = cache.good("a", _source(), result, NOW)

    assert (entry.as_of, entry.points) == (stored, [(stored, 1.0)])
    assert cache.load()["a"].as_of == stored


def test_a_value_read_again_is_one_point_of_the_history(cache):
    same = parse_result('{"show": "number", "value": 1, "as_of": "2026-12-20T00:00:00Z"}')
    cache.good("a", _source(), same, NOW)
    newer = parse_result('{"show": "number", "value": 2, "as_of": "2026-12-20T00:00:00Z"}')
    assert cache.good("a", _source(), newer, NOW + MINUTE).points == [("2026-12-20T00:00:00Z", 2.0)]

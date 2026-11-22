from __future__ import annotations

import os
from pathlib import Path

import pytest

from stock_valuation.cache import DiskCache


def test_round_trip_and_layout(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path)
    path = cache.write("companyfacts/CIK0000000001.json", {"cik": 1})
    assert path == tmp_path / "companyfacts" / "CIK0000000001.json"
    assert cache.read("companyfacts/CIK0000000001.json") == {"cik": 1}


def test_missing_key_reads_as_none(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path)
    assert cache.read("nope.json") is None
    assert not cache.has("nope.json")


def test_entry_expires_after_ttl(tmp_path: Path) -> None:
    now = [1_000_000.0]
    cache = DiskCache(tmp_path, ttl_seconds=3600, clock=lambda: now[0])
    path = cache.write("doc.json", {"a": 1})
    os.utime(path, (now[0], now[0]))

    now[0] += 3599
    assert cache.is_fresh("doc.json")
    assert cache.read("doc.json") == {"a": 1}

    now[0] += 2
    assert not cache.is_fresh("doc.json")
    assert cache.read("doc.json") is None
    assert cache.read("doc.json", allow_stale=True) == {"a": 1}


def test_corrupt_file_reads_as_none(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path)
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert cache.read("bad.json") is None


def test_write_replaces_and_leaves_no_temp_files(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path)
    cache.write("doc.json", {"v": 1})
    cache.write("doc.json", {"v": 2})
    assert cache.read("doc.json") == {"v": 2}
    assert [p.name for p in tmp_path.iterdir()] == ["doc.json"]


@pytest.mark.parametrize("key", ["../outside.json", "/etc/passwd", "a/../../b.json"])
def test_keys_cannot_escape_the_cache_directory(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError):
        DiskCache(tmp_path).path_for(key)

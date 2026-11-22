"""On-disk JSON cache for EDGAR responses.

Each resource is one JSON file under the cache directory, stored at a path that
mirrors the API resource (``companyfacts/CIK0000000000.json`` and so on). There is
no index or metadata file: freshness is the file modification time. That keeps the
cache easy to inspect, easy to delete, and lets a directory of hand-placed JSON
files work as an offline data source.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

DEFAULT_CACHE_DIR = Path(".edgar_cache")
DEFAULT_TTL_SECONDS = 24 * 60 * 60


class DiskCache:
    """Read and write JSON documents keyed by a relative path."""

    def __init__(
        self,
        directory: Path | str = DEFAULT_CACHE_DIR,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.directory = Path(directory)
        self.ttl_seconds = ttl_seconds
        self._clock = clock

    def path_for(self, key: str) -> Path:
        """Return the file path for ``key`` and refuse keys that escape the cache directory."""
        relative = Path(key)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"invalid cache key: {key!r}")
        return self.directory / relative

    def has(self, key: str) -> bool:
        return self.path_for(key).is_file()

    def is_fresh(self, key: str) -> bool:
        """True when the entry exists and is younger than the TTL."""
        path = self.path_for(key)
        if not path.is_file():
            return False
        age = self._clock() - path.stat().st_mtime
        return age < self.ttl_seconds

    def read(self, key: str, *, allow_stale: bool = False) -> Any | None:
        """Return the cached document, or ``None`` when it is absent or stale.

        A file that is not valid JSON (for example a partial write from a killed
        process) is treated as absent so the caller fetches it again.
        """
        if not self.has(key):
            return None
        if not allow_stale and not self.is_fresh(key):
            return None
        try:
            with self.path_for(key).open(encoding="utf-8") as handle:
                return json.load(handle)
        except (json.JSONDecodeError, OSError):
            return None

    def write(self, key: str, document: Any) -> Path:
        """Write ``document`` atomically and return the file path."""
        path = self.path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(document, handle)
            os.replace(tmp_name, path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        return path

# scrapernhl/utils.py
"""Rate limiting, caching, and HTTP utilities."""

import hashlib
import logging
import re
import time
from pathlib import Path
from threading import Lock
from typing import Any, cast

import msgpack
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .exceptions import InvalidGameError

LOG = logging.getLogger(__name__)

# Version stamp written alongside cached data.  Increment when the on-disk
# format changes so stale entries from older versions are ignored.
_CACHE_VERSION = 2


# ============================================================================
# Rate Limiting
# ============================================================================


class RateLimiter:
    """Sliding window rate limiter."""

    def __init__(self, calls: int = 2, period: float = 1.0):
        if calls < 1 or period <= 0:
            raise ValueError("calls and period must be positive")
        self.calls = calls
        self.period = period
        self.timestamps: list[float] = []
        self.lock = Lock()

    def wait(self):
        """Wait until a slot is available, without holding the lock while sleeping."""
        while True:
            with self.lock:
                now = time.monotonic()
                self.timestamps = [t for t in self.timestamps if now - t < self.period]
                if len(self.timestamps) < self.calls:
                    self.timestamps.append(now)
                    return
                sleep_time = self.period - (now - self.timestamps[0])
            time.sleep(sleep_time)


# ============================================================================
# Caching (Disk-based, msgpack binary format)
# ============================================================================

class Cache:
    """Disk-based cache with TTL.

    Uses msgpack for binary serialisation — significantly faster and more
    compact than JSON for large PBP payloads.  A version file is written to
    the cache directory so that old JSON caches from v1 are automatically
    cleared on first use after upgrading.
    """

    def __init__(self, cache_dir: Path | None = None):
        self.cache_dir = (
            cache_dir or Path.home() / '.scrapernhl' / 'cache'
        )
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._migrate_if_needed()

    # ------------------------------------------------------------------
    # Migration from v1 (JSON) to v2 (msgpack)
    # ------------------------------------------------------------------

    def _migrate_if_needed(self) -> None:
        version_file = self.cache_dir / '.cache_version'
        try:
            stored = int(version_file.read_text().strip())
        except Exception:
            stored = 1  # assume v1 if no version file

        if stored < _CACHE_VERSION:
            LOG.info(
                "Cache format upgraded from v%d to v%d — clearing stale "
                "entries from %s",
                stored, _CACHE_VERSION, self.cache_dir,
            )
            # Remove all old entries (both .json and .msgpack)
            for pattern in ("*.json", "*.msgpack"):
                for f in self.cache_dir.glob(pattern):
                    try:
                        f.unlink()
                    except Exception:
                        pass
            version_file.write_text(str(_CACHE_VERSION))

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_cache_file(self, key: str) -> Path:
        key_hash = hashlib.sha256(key.encode()).hexdigest()[:32]
        return self.cache_dir / f"{key_hash}.msgpack"

    def _get_legacy_cache_file(self, key: str) -> Path:
        """Return the legacy v1 JSON cache path for *key*."""
        key_hash = hashlib.md5(key.encode()).hexdigest()
        return self.cache_dir / f"{key_hash}.json"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get(self, key: str) -> Any | None:
        """Return the cached value for *key* if it exists and is not expired."""
        cache_file = self._get_cache_file(key)
        if not cache_file.exists():
            legacy_file = self._get_legacy_cache_file(key)
            if legacy_file.exists():
                try:
                    LOG.warning(
                        "Cache read failed for %s: legacy JSON cache format is no longer supported",
                        key,
                    )
                    legacy_file.unlink(missing_ok=True)
                except Exception as e:
                    LOG.warning("Cache read failed for %s: %s", key, e)
                return None
            return None
        try:
            raw = cache_file.read_bytes()
            entry = msgpack.unpackb(raw, raw=False)
            if time.time() - entry['timestamp'] > entry['ttl']:
                cache_file.unlink(missing_ok=True)
                return None
            return entry['data']
        except Exception as e:
            LOG.warning("Cache read failed for %s: %s", key, e)
            return None

    def set(self, key: str, value: Any, ttl: int) -> None:
        """Persist *value* under *key* with the given TTL (seconds)."""
        if ttl == 0:
            return
        cache_file = self._get_cache_file(key)
        entry = {'data': value, 'timestamp': time.time(), 'ttl': ttl}
        try:
            cache_file.write_bytes(msgpack.packb(entry, use_bin_type=True))
        except Exception as e:
            LOG.warning("Cache write failed for %s: %s", key, e)

    def clear(self) -> None:
        """Remove all cached entries."""
        for cache_file in self.cache_dir.glob("*.msgpack"):
            try:
                cache_file.unlink()
            except Exception:
                pass

    def prune(self) -> int:
        """Remove only expired entries.  Returns the number of files removed."""
        removed = 0
        for cache_file in self.cache_dir.glob("*.msgpack"):
            try:
                raw = cache_file.read_bytes()
                entry = msgpack.unpackb(raw, raw=False)
                if time.time() - entry['timestamp'] > entry['ttl']:
                    cache_file.unlink(missing_ok=True)
                    removed += 1
            except Exception:
                # Corrupted entry — remove it
                try:
                    cache_file.unlink(missing_ok=True)
                    removed += 1
                except Exception:
                    pass
        return removed


# ============================================================================
# HTTP
# ============================================================================

def get_session() -> requests.Session:
    """Create a new session with retry logic.

    Each HockeyScraper gets its own session so a corrupted connection pool
    in one instance cannot affect others.
    """
    session = requests.Session()
    retry = Retry(
        total=5,
        backoff_factor=0.3,
        status_forcelist=[429, 500, 502, 503, 504],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session


def clean_jsonp(text: str) -> str:
    """Remove JSONP wrappers from HockeyTech responses."""
    text = text.strip()
    text = re.sub(r'^angular\.callbacks\._\d+\(', '', text)
    text = re.sub(r'^[a-zA-Z_][a-zA-Z0-9_]*\(', '', text)
    if text.startswith('('):
        text = text[1:]
    text = re.sub(r'\);?\s*$', '', text)
    return text.strip()


def extract_nested(
    data: dict[str, Any] | list[Any],
    keys: list[str],
) -> list[Any]:
    """Extract data from nested structure."""
    if isinstance(data, list):
        return data

    result: Any = data
    for key in keys:
        if isinstance(result, dict):
            result = result.get(key, [])
        else:
            return []

    return result if isinstance(result, list) else []


# ============================================================================
# Validation
# ============================================================================

def validate_game_id(game_id: int | str) -> int:
    """Validate game ID format."""
    if isinstance(game_id, str) and game_id.isdigit():
        game_id = int(game_id)
    if not isinstance(game_id, int) or game_id <= 0:
        raise InvalidGameError(f"Invalid game_id: {game_id}")
    return game_id


def validate_season(season: int | str, league: str) -> int:
    """Validate season format.

    NHL seasons are 8-digit integers (e.g. 20242025).
    Non-NHL (HockeyTech) seasons are positive integers with no upper cap —
    the old hard limit of 1000 would reject valid IDs as leagues age.
    """
    if isinstance(season, str) and season.isdigit():
        season = int(season)
    if not isinstance(season, int):
        raise ValueError(f"Invalid {league.upper()} season: {season}")
    if league == 'nhl':
        if not (20000000 <= season <= 30000000):
            raise ValueError(f"Invalid NHL season: {season}")
    else:
        if season < 1 or 20000000 <= season <= 30000000:
            raise ValueError(
                f"Invalid {league.upper()} season: {season}"
            )
    return cast(int, season)

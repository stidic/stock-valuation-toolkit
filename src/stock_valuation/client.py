"""HTTP client for the SEC EDGAR JSON APIs.

Endpoints used:

* ``https://www.sec.gov/files/company_tickers.json``: ticker to CIK table.
* ``https://data.sec.gov/submissions/CIK##########.json``: entity metadata and
  filing history.
* ``https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json``: every XBRL
  fact the entity has reported, grouped by taxonomy, tag, and unit.

The SEC asks automated clients to identify themselves with a User-Agent header
and to stay under 10 requests per second. The client refuses to send a request
without a User-Agent, paces itself with :class:`RateLimiter`, and stores every
response in a :class:`DiskCache`.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import requests

from .cache import DiskCache
from .errors import (
    EdgarConnectionError,
    EdgarHTTPError,
    OfflineCacheMiss,
    TickerNotFound,
    UserAgentError,
)
from .ratelimit import RateLimiter

USER_AGENT_ENV_VAR = "EDGAR_USER_AGENT"

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

TICKERS_CACHE_KEY = "company_tickers.json"
SUBMISSIONS_CACHE_KEY = "submissions/CIK{cik:010d}.json"
COMPANY_FACTS_CACHE_KEY = "companyfacts/CIK{cik:010d}.json"

RETRY_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
MAX_RETRY_AFTER_SECONDS = 60.0


def resolve_user_agent(explicit: str | None = None) -> str | None:
    """Return the User-Agent from the explicit argument or the environment.

    The explicit value (for example a CLI flag) wins. Blank strings count as
    unset. Nothing is ever defaulted: the SEC wants each client to identify its
    own operator, so that string has to come from the person running the tool.
    """
    for candidate in (explicit, os.environ.get(USER_AGENT_ENV_VAR)):
        if candidate and candidate.strip():
            return candidate.strip()
    return None


@dataclass(frozen=True)
class Company:
    """One row of the SEC ticker table."""

    cik: int
    ticker: str
    title: str


class EdgarClient:
    """Fetch EDGAR JSON documents with caching, pacing, and bounded retries.

    Parameters
    ----------
    user_agent:
        Value for the User-Agent header. Falls back to ``EDGAR_USER_AGENT``.
        Only required when a request actually goes to the network.
    cache:
        Response cache. Defaults to ``.edgar_cache`` in the working directory.
    offline:
        When true the client never opens a connection. Documents are served from
        the cache regardless of age and a miss raises :class:`OfflineCacheMiss`.
    max_retries:
        Extra attempts after a 429 or 5xx response.
    """

    def __init__(
        self,
        user_agent: str | None = None,
        cache: DiskCache | None = None,
        rate_limiter: RateLimiter | None = None,
        session: requests.Session | None = None,
        offline: bool = False,
        timeout: float = 30.0,
        max_retries: int = 3,
        backoff_seconds: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.user_agent = resolve_user_agent(user_agent)
        self.cache = cache if cache is not None else DiskCache()
        self.rate_limiter = rate_limiter if rate_limiter is not None else RateLimiter()
        self.session = session if session is not None else requests.Session()
        self.offline = offline
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self._sleep = sleep

    # ------------------------------------------------------------------ public

    def ticker_table(self, *, refresh: bool = False) -> dict[str, Company]:
        """Return the SEC ticker table keyed by upper-case ticker."""
        raw = self._get_json(TICKERS_URL, TICKERS_CACHE_KEY, refresh=refresh)
        table: dict[str, Company] = {}
        for row in raw.values():
            ticker = str(row["ticker"]).upper()
            table[ticker] = Company(cik=int(row["cik_str"]), ticker=ticker, title=row["title"])
        return table

    def lookup(self, identifier: str | int) -> Company:
        """Resolve a ticker or a CIK to a :class:`Company`.

        An ``int`` or an all-digit string is treated as a CIK and is not checked
        against the ticker table, because many filers have no ticker.
        """
        if isinstance(identifier, int) or str(identifier).strip().isdigit():
            cik = int(identifier)
            return Company(cik=cik, ticker="", title="")
        ticker = normalize_ticker(str(identifier))
        table = self.ticker_table()
        for candidate in (ticker, ticker.replace(".", "-")):
            if candidate in table:
                return table[candidate]
        raise TickerNotFound(
            f"ticker {ticker!r} is not in the SEC ticker table; pass the CIK number instead"
        )

    def company_facts(self, cik: int, *, refresh: bool = False) -> dict[str, Any]:
        """Return the XBRL company facts document for ``cik``."""
        return self._get_json(
            COMPANY_FACTS_URL.format(cik=cik),
            COMPANY_FACTS_CACHE_KEY.format(cik=cik),
            refresh=refresh,
        )

    def submissions(self, cik: int, *, refresh: bool = False) -> dict[str, Any]:
        """Return the submissions (entity metadata and filing history) document."""
        return self._get_json(
            SUBMISSIONS_URL.format(cik=cik),
            SUBMISSIONS_CACHE_KEY.format(cik=cik),
            refresh=refresh,
        )

    # ----------------------------------------------------------------- private

    def _get_json(self, url: str, cache_key: str, *, refresh: bool) -> Any:
        if self.offline:
            document = self.cache.read(cache_key, allow_stale=True)
            if document is None:
                raise OfflineCacheMiss(
                    f"offline mode: {cache_key} is not in {self.cache.directory}"
                )
            return document

        if not refresh:
            document = self.cache.read(cache_key)
            if document is not None:
                return document

        document = self._fetch(url)
        self.cache.write(cache_key, document)
        return document

    def _fetch(self, url: str) -> Any:
        if not self.user_agent:
            raise UserAgentError(
                "The SEC requires a User-Agent that identifies you (name and contact "
                f"address). Set the {USER_AGENT_ENV_VAR} environment variable or pass "
                "--user-agent."
            )
        headers = {
            "User-Agent": self.user_agent,
            "Accept-Encoding": "gzip, deflate",
            "Accept": "application/json",
        }
        attempt = 0
        while True:
            self.rate_limiter.wait()
            try:
                response = self.session.get(url, headers=headers, timeout=self.timeout)
                status = response.status_code
                if status == 200:
                    return response.json()
            except requests.RequestException as exc:
                raise EdgarConnectionError(f"request to {url} failed: {exc}") from exc
            if status in RETRY_STATUS_CODES and attempt < self.max_retries:
                self._sleep(self._retry_delay(response, attempt))
                attempt += 1
                continue
            raise EdgarHTTPError(status, url, _explain_status(status, url))

    def _retry_delay(self, response: requests.Response, attempt: int) -> float:
        """Honor ``Retry-After`` when it is a number of seconds, else back off exponentially."""
        retry_after = response.headers.get("Retry-After", "")
        try:
            delay = float(retry_after)
        except ValueError:
            delay = self.backoff_seconds * (2**attempt)
        return max(0.0, min(delay, MAX_RETRY_AFTER_SECONDS))


def normalize_ticker(ticker: str) -> str:
    return ticker.strip().upper()


def _explain_status(status: int, url: str) -> str:
    if status == 403:
        return (
            f"EDGAR returned HTTP 403 for {url}. This usually means the User-Agent was "
            "rejected or the client was rate limited. Check that the User-Agent "
            "identifies you and wait before trying again."
        )
    if status == 404:
        return (
            f"EDGAR returned HTTP 404 for {url}. The filer may have no XBRL facts, or "
            "the CIK is wrong."
        )
    if status == 429:
        return f"EDGAR returned HTTP 429 (too many requests) for {url} after retries."
    return f"EDGAR returned HTTP {status} for {url}"

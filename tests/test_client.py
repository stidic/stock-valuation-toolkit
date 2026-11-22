"""Client behavior against mocked HTTP. No request leaves the machine."""

from __future__ import annotations

from pathlib import Path

import pytest
import requests
import responses

from stock_valuation.cache import DiskCache
from stock_valuation.client import (
    COMPANY_FACTS_URL,
    SUBMISSIONS_URL,
    TICKERS_URL,
    EdgarClient,
    resolve_user_agent,
)
from stock_valuation.errors import (
    EdgarConnectionError,
    EdgarHTTPError,
    OfflineCacheMiss,
    TickerNotFound,
    UserAgentError,
)
from stock_valuation.ratelimit import RateLimiter

from .conftest import FIXTURES, load_fixture

UA = "stock-valuation-toolkit test suite"
CIK = 1234
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000001234.json"


class CountingLimiter(RateLimiter):
    def __init__(self) -> None:
        super().__init__(10, sleep=lambda _: None)
        self.calls = 0

    def wait(self) -> float:
        self.calls += 1
        return 0.0


def make_client(tmp_path: Path, **kwargs) -> tuple[EdgarClient, CountingLimiter, list[float]]:
    limiter = CountingLimiter()
    sleeps: list[float] = []
    client = EdgarClient(
        user_agent=kwargs.pop("user_agent", UA),
        cache=kwargs.pop("cache", DiskCache(tmp_path)),
        rate_limiter=limiter,
        sleep=sleeps.append,
        **kwargs,
    )
    return client, limiter, sleeps


def test_url_templates_zero_pad_the_cik() -> None:
    assert COMPANY_FACTS_URL.format(cik=CIK) == FACTS_URL
    assert SUBMISSIONS_URL.format(cik=CIK) == "https://data.sec.gov/submissions/CIK0000001234.json"


@responses.activate
def test_request_carries_user_agent_and_encoding_headers(tmp_path: Path) -> None:
    responses.get(FACTS_URL, json={"cik": CIK})
    client, limiter, _ = make_client(tmp_path)

    assert client.company_facts(CIK) == {"cik": CIK}

    request = responses.calls[0].request
    assert request.headers["User-Agent"] == UA
    assert request.headers["Accept-Encoding"] == "gzip, deflate"
    assert limiter.calls == 1


@responses.activate
def test_second_call_is_served_from_the_cache(tmp_path: Path) -> None:
    responses.get(FACTS_URL, json={"cik": CIK})
    client, limiter, _ = make_client(tmp_path)

    client.company_facts(CIK)
    client.company_facts(CIK)

    assert len(responses.calls) == 1
    assert limiter.calls == 1
    assert (tmp_path / "companyfacts" / "CIK0000001234.json").is_file()


@responses.activate
def test_refresh_bypasses_the_cache(tmp_path: Path) -> None:
    responses.get(FACTS_URL, json={"version": 1})
    responses.get(FACTS_URL, json={"version": 2})
    client, _, _ = make_client(tmp_path)

    assert client.company_facts(CIK) == {"version": 1}
    assert client.company_facts(CIK, refresh=True) == {"version": 2}
    assert client.company_facts(CIK) == {"version": 2}


@responses.activate
def test_stale_entry_is_fetched_again(tmp_path: Path) -> None:
    responses.get(FACTS_URL, json={"version": 2})
    cache = DiskCache(tmp_path, ttl_seconds=0)
    cache.write("companyfacts/CIK0000001234.json", {"version": 1})
    client, _, _ = make_client(tmp_path, cache=cache)

    assert client.company_facts(CIK) == {"version": 2}


@responses.activate
def test_missing_user_agent_fails_before_any_request(tmp_path: Path) -> None:
    client, limiter, _ = make_client(tmp_path, user_agent=None)
    with pytest.raises(UserAgentError, match="EDGAR_USER_AGENT"):
        client.company_facts(CIK)
    assert len(responses.calls) == 0
    assert limiter.calls == 0


def test_user_agent_resolution_order(monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolve_user_agent(None) is None
    monkeypatch.setenv("EDGAR_USER_AGENT", "  from env  ")
    assert resolve_user_agent(None) == "from env"
    assert resolve_user_agent("   ") == "from env"
    assert resolve_user_agent("from flag") == "from flag"


@responses.activate
def test_offline_mode_never_touches_the_network(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path, ttl_seconds=0)
    cache.write("companyfacts/CIK0000001234.json", {"cached": True})
    client, limiter, _ = make_client(tmp_path, cache=cache, user_agent=None, offline=True)

    assert client.company_facts(CIK) == {"cached": True}
    with pytest.raises(OfflineCacheMiss):
        client.submissions(CIK)
    assert len(responses.calls) == 0
    assert limiter.calls == 0


@responses.activate
def test_429_is_retried_and_honors_retry_after(tmp_path: Path) -> None:
    responses.get(FACTS_URL, status=429, headers={"Retry-After": "7"})
    responses.get(FACTS_URL, status=503)
    responses.get(FACTS_URL, json={"ok": True})
    client, limiter, sleeps = make_client(tmp_path, backoff_seconds=1.0)

    assert client.company_facts(CIK) == {"ok": True}
    assert len(responses.calls) == 3
    assert limiter.calls == 3
    # Retry-After for the first attempt, exponential backoff (1.0 * 2**1) for the second.
    assert sleeps == [7.0, 2.0]


@responses.activate
def test_retries_are_bounded(tmp_path: Path) -> None:
    responses.get(FACTS_URL, status=503)
    client, _, sleeps = make_client(tmp_path, max_retries=2, backoff_seconds=0.5)

    with pytest.raises(EdgarHTTPError) as excinfo:
        client.company_facts(CIK)
    assert excinfo.value.status_code == 503
    assert len(responses.calls) == 3
    assert sleeps == [0.5, 1.0]
    assert not (tmp_path / "companyfacts").exists()


@responses.activate
@pytest.mark.parametrize(("status", "hint"), [(403, "User-Agent"), (404, "CIK")])
def test_client_errors_are_not_retried(tmp_path: Path, status: int, hint: str) -> None:
    responses.get(FACTS_URL, status=status)
    client, _, sleeps = make_client(tmp_path)

    with pytest.raises(EdgarHTTPError, match=hint) as excinfo:
        client.company_facts(CIK)
    assert excinfo.value.status_code == status
    assert len(responses.calls) == 1
    assert sleeps == []


@responses.activate
def test_connection_failures_and_bad_json_are_reported_cleanly(tmp_path: Path) -> None:
    responses.get(FACTS_URL, body=requests.ConnectionError("connection refused"))
    responses.get(FACTS_URL, body="<html>not json</html>", status=200)
    client, _, _ = make_client(tmp_path)

    with pytest.raises(EdgarConnectionError, match="connection refused"):
        client.company_facts(CIK)
    with pytest.raises(EdgarConnectionError):
        client.company_facts(CIK)
    assert not (tmp_path / "companyfacts").exists()


@responses.activate
def test_ticker_lookup(tmp_path: Path) -> None:
    responses.get(
        TICKERS_URL,
        json={
            "0": {"cik_str": 111, "ticker": "AAA", "title": "Alpha (synthetic)"},
            "1": {"cik_str": 222, "ticker": "BB-B", "title": "Beta Class B (synthetic)"},
        },
    )
    client, _, _ = make_client(tmp_path)

    assert client.lookup(" aaa ").cik == 111
    assert client.lookup("BB.B").cik == 222
    with pytest.raises(TickerNotFound):
        client.lookup("ZZZ")
    assert len(responses.calls) == 1


@responses.activate
def test_numeric_identifier_is_used_as_a_cik_without_a_lookup(tmp_path: Path) -> None:
    client, _, _ = make_client(tmp_path)
    assert client.lookup("0000001234").cik == CIK
    assert client.lookup(CIK).cik == CIK
    assert len(responses.calls) == 0


@responses.activate
def test_fixture_directory_works_as_an_offline_cache() -> None:
    client = EdgarClient(cache=DiskCache(FIXTURES), offline=True)
    company = client.lookup("sampleco")
    assert company.cik == 9999999991
    assert client.company_facts(company.cik) == load_fixture("companyfacts/CIK9999999991.json")
    assert client.submissions(company.cik)["tickers"] == ["SAMPLECO"]
    assert len(responses.calls) == 0

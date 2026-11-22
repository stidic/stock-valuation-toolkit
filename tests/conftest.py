"""Shared test fixtures. All company data used here is synthetic."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from stock_valuation.normalize import Statements, build_statements

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLES = Path(__file__).parent.parent / "examples"

SAMPLE_CIK = 9999999991
M = 1_000_000


def load_fixture(relative: str) -> Any:
    return json.loads((FIXTURES / relative).read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def sample_facts() -> dict[str, Any]:
    return load_fixture(f"companyfacts/CIK{SAMPLE_CIK:010d}.json")


@pytest.fixture(scope="session")
def sample_statements(sample_facts: dict[str, Any]) -> Statements:
    return build_statements(sample_facts)


@pytest.fixture(autouse=True)
def _no_ambient_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests must not depend on, or leak, the developer's own SEC User-Agent."""
    monkeypatch.delenv("EDGAR_USER_AGENT", raising=False)


def make_facts(
    durations: dict[str, float] | None = None,
    instants: dict[str, float] | None = None,
    *,
    year: int = 2025,
    shares: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Build a one-year company facts document from ``{tag: value}`` mappings."""
    filing = {
        "accn": "0009999999-26-000001",
        "fy": year,
        "fp": "FY",
        "form": "10-K",
        "filed": f"{year + 1}-02-20",
    }
    start, end = f"{year}-01-01", f"{year}-12-31"
    us_gaap: dict[str, Any] = {}
    for tag, value in (durations or {}).items():
        us_gaap[tag] = {"units": {"USD": [{"start": start, "end": end, "val": value, **filing}]}}
    for tag, value in (instants or {}).items():
        us_gaap[tag] = {"units": {"USD": [{"end": end, "val": value, **filing}]}}
    for tag, value in (shares or {}).items():
        us_gaap[tag] = {"units": {"shares": [{"end": end, "val": value, **filing}]}}
    return {
        "cik": 9999999999,
        "entityName": "Inline Test Co (synthetic)",
        "facts": {"us-gaap": us_gaap},
    }

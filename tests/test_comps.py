"""Comps math against the synthetic peers, worked by hand in USD millions.

Peer       Price  Shares  Mkt cap   Debt  Cash  NCI     EV   Rev  EBITDA    NI
PEERONE    30.00     150    4,500    400   250    0  4,650  2,000    370   210
PEERTWO    22.00      40      880    120    80    0    920    600     95    45
PEERTHREE  18.00      80    1,440    530    60   15  1,925  1,500    210   -20
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stock_valuation.comps import (
    PeerInput,
    balance_from_statements,
    company_metrics,
    load_peers_csv,
    parse_peer_flag,
    run_comps,
    summarize,
)
from stock_valuation.errors import AssumptionError
from stock_valuation.normalize import Statements, build_statements

from .conftest import EXAMPLES, M, load_fixture

PRICES = {"PEERONE": 30.0, "PEERTWO": 22.0, "PEERTHREE": 18.0}
CIKS = {"PEERONE": 9999999992, "PEERTWO": 9999999993, "PEERTHREE": 9999999994}


@pytest.fixture(scope="module")
def peers():
    return [
        company_metrics(
            ticker,
            build_statements(load_fixture(f"companyfacts/CIK{CIKS[ticker]:010d}.json")),
            price,
        )
        for ticker, price in PRICES.items()
    ]


def test_peer_enterprise_values(peers) -> None:
    one, two, three = peers
    assert (one.market_cap, one.enterprise_value) == (4500 * M, 4650 * M)
    assert (two.market_cap, two.enterprise_value) == (880 * M, 920 * M)
    assert (three.market_cap, three.enterprise_value) == (1440 * M, 1925 * M)


def test_peer_ebitda_uses_each_peers_own_tags(peers) -> None:
    one, two, three = peers
    assert one.ebitda == 370 * M  # 300 + Depreciation 50 + Amortization 20
    assert two.ebitda == 95 * M  # (GrossProfit 240 - OperatingExpenses 170) + 25
    assert three.ebitda == 210 * M


def test_multiples(peers) -> None:
    one, two, three = peers
    assert one.ev_revenue == pytest.approx(2.325)
    assert one.ev_ebitda == pytest.approx(4650 / 370)
    assert one.pe == pytest.approx(4500 / 210)
    assert two.ev_revenue == pytest.approx(920 / 600)
    assert two.pe == pytest.approx(880 / 45)
    assert three.ev_ebitda == pytest.approx(1925 / 210)
    assert three.pe is None  # net loss


def test_summary_statistics(peers) -> None:
    by_key = {s.key: s for s in summarize(peers)}
    ev_revenue = by_key["ev_revenue"]
    assert ev_revenue.count == 3
    assert ev_revenue.low == pytest.approx(1925 / 1500)
    assert ev_revenue.median == pytest.approx(920 / 600)
    assert ev_revenue.high == pytest.approx(2.325)
    assert ev_revenue.mean == pytest.approx((2.325 + 920 / 600 + 1925 / 1500) / 3)

    pe = by_key["pe"]
    assert pe.count == 2
    assert pe.median == pytest.approx((4500 / 210 + 880 / 45) / 2)


def test_implied_value_per_share(peers, sample_statements: Statements) -> None:
    balance = balance_from_statements(sample_statements)
    target = company_metrics("SAMPLECO", sample_statements, 22.0, balance)
    result = run_comps(target, balance, peers)
    implied = {i.key: i for i in result.implied}

    # Target: revenue 1,150; EBITDA 236; net income 140.62; debt 200; cash 200; 100 shares.
    assert target.enterprise_value == 2200 * M
    assert implied["ev_revenue"].high == pytest.approx(2.325 * 1150 / 100)
    assert implied["ev_revenue"].low == pytest.approx(1925 / 1500 * 1150 / 100)
    assert implied["ev_ebitda"].median == pytest.approx(920 / 95 * 236 / 100)
    assert implied["pe"].low == pytest.approx(880 / 45 * 140.62 / 100)
    assert implied["pe"].high == pytest.approx(4500 / 210 * 140.62 / 100)


def test_ev_multiples_bridge_through_net_debt(peers, sample_statements: Statements) -> None:
    from dataclasses import replace

    balance = replace(balance_from_statements(sample_statements), total_debt=500 * M)
    target = company_metrics("SAMPLECO", sample_statements, 22.0, balance)
    implied = {i.key: i for i in run_comps(target, balance, peers).implied}
    # EV of 2.325 * 1,150 = 2,673.75, less debt 500, plus cash 200, over 100 shares.
    assert implied["ev_revenue"].high == pytest.approx((2673.75 - 500 + 200) / 100)
    # P/E values equity directly, so debt does not enter.
    assert implied["pe"].high == pytest.approx(4500 / 210 * 140.62 / 100)


def test_share_override_and_validation(sample_statements: Statements) -> None:
    balance = balance_from_statements(sample_statements, shares_outstanding=50 * M)
    assert company_metrics("X", sample_statements, 10.0, balance).market_cap == 500 * M
    with pytest.raises(AssumptionError):
        company_metrics("X", sample_statements, 0.0)
    with pytest.raises(AssumptionError, match="at least one peer"):
        run_comps(company_metrics("X", sample_statements, 10.0), balance, [])


def test_load_peers_csv_example() -> None:
    assert load_peers_csv(EXAMPLES / "peers.csv") == [
        PeerInput("PEERONE", 30.0),
        PeerInput("PEERTWO", 22.0),
        PeerInput("PEERTHREE", 18.0),
    ]


def test_load_peers_csv_with_shares_and_bad_input(tmp_path: Path) -> None:
    good = tmp_path / "peers.csv"
    good.write_text("Ticker, Price, Shares\nabc, 10.5, 2000000\n\nxyz,3,\n", encoding="utf-8")
    assert load_peers_csv(good) == [PeerInput("ABC", 10.5, 2_000_000.0), PeerInput("XYZ", 3.0)]

    no_price = tmp_path / "no_price.csv"
    no_price.write_text("ticker\nabc\n", encoding="utf-8")
    with pytest.raises(AssumptionError, match="'ticker' and 'price'"):
        load_peers_csv(no_price)

    not_number = tmp_path / "nan.csv"
    not_number.write_text("ticker,price\nabc,ten\n", encoding="utf-8")
    with pytest.raises(AssumptionError, match="must be numbers"):
        load_peers_csv(not_number)


def test_parse_peer_flag() -> None:
    assert parse_peer_flag("abc=12.5") == PeerInput("ABC", 12.5)
    assert parse_peer_flag("ABC=12.5:1000") == PeerInput("ABC", 12.5, 1000.0)
    for bad in ("ABC", "=5", "ABC=x"):
        with pytest.raises(AssumptionError):
            parse_peer_flag(bad)

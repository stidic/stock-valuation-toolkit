"""Normalization: period selection, restatements, tag fallbacks, derived items."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from stock_valuation.errors import NormalizationError
from stock_valuation.normalize import (
    Statements,
    Value,
    _resolve_year,
    build_statements,
    fiscal_year_label,
)
from stock_valuation.tags import CONCEPTS, CONCEPTS_BY_NAME, LINE_ITEMS

from .conftest import M, make_facts

# ------------------------------------------------------------------ fixture company


def test_fiscal_years_and_period_dates(sample_statements: Statements) -> None:
    assert [y.fiscal_year for y in sample_statements.years] == [2021, 2022, 2023, 2024, 2025]
    latest = sample_statements.latest
    assert (latest.period_start, latest.period_end) == (date(2025, 1, 1), date(2025, 12, 31))
    assert sample_statements.entity_name == "Sample Co (synthetic test fixture)"


def test_revenue_history_is_stitched_across_a_tag_change(sample_statements: Statements) -> None:
    assert sample_statements.series("revenue") == [800 * M, 880 * M, 968 * M, 1050 * M, 1150 * M]
    sources = [year.source("revenue") for year in sample_statements.years]
    assert sources[0] == "us-gaap:SalesRevenueNet"
    assert set(sources[1:]) == {"us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"}


def test_quarterly_and_year_to_date_facts_are_ignored(sample_statements: Statements) -> None:
    # The fixture has 10-Q revenue of 270, 285, 295 and year-to-date 555 and 850 for 2025.
    assert sample_statements.latest.get("revenue") == 1150 * M
    assert sample_statements.latest.get("net_income") == pytest.approx(140.62 * M)
    # Cash is the 10-K year-end balance, not the 10-Q quarter-end balance.
    assert sample_statements.latest.source("cash_and_investments") == (
        "derived: cash + short_term_investments"
    )
    assert sample_statements.latest.get("cash_and_investments") == 200 * M


def test_restated_value_wins_by_default(sample_facts: dict[str, Any]) -> None:
    restated = build_statements(sample_facts)
    original = build_statements(sample_facts, restated=False)
    fy2023 = {y.fiscal_year: y for y in restated.years}[2023]
    fy2023_original = {y.fiscal_year: y for y in original.years}[2023]
    assert fy2023.get("operating_income") == 155 * M
    assert fy2023_original.get("operating_income") == 153 * M
    assert fy2023.get("ebitda") == (155 + 39) * M


def test_balance_sheet_is_absent_before_the_first_filing(sample_statements: Statements) -> None:
    # The earliest 10-K (fiscal 2023) carries income statement comparatives back
    # to 2021 but balance sheet comparatives only back to 2022.
    fy2021 = sample_statements.years[0]
    assert fy2021.get("revenue") == 800 * M
    assert fy2021.get("total_debt") is None
    assert fy2021.get("net_working_capital") is None
    assert sample_statements.years[1].get("total_debt") == 210 * M


def test_derived_items_for_the_latest_year(sample_statements: Statements) -> None:
    latest = sample_statements.latest
    assert latest.get("gross_profit") == 460 * M
    assert latest.get("ebitda") == (190 + 46) * M
    assert latest.get("short_term_debt") == 10 * M
    assert latest.get("long_term_debt") == 190 * M
    assert latest.get("total_debt") == 200 * M
    # (456 - 200) - (201 - 10) = 65
    assert latest.get("net_working_capital") == 65 * M
    assert latest.effective_tax_rate == pytest.approx(0.21)


def test_cover_page_shares_are_the_latest_filed(sample_statements: Statements) -> None:
    assert sample_statements.cover_shares == Value(
        100 * M, "dei:EntityCommonStockSharesOutstanding"
    )
    assert sample_statements.cover_shares_date == date(2026, 2, 13)
    assert sample_statements.latest_shares() is sample_statements.cover_shares
    assert sample_statements.warnings == ()


def test_max_years_keeps_the_most_recent(sample_facts: dict[str, Any]) -> None:
    statements = build_statements(sample_facts, max_years=2)
    assert [y.fiscal_year for y in statements.years] == [2024, 2025]


# ------------------------------------------------------------------ tag fallbacks


def latest(durations=None, instants=None, shares=None):
    base = {"Revenues": 1000.0}
    return build_statements(
        make_facts({**base, **(durations or {})}, instants, shares=shares)
    ).latest


@pytest.mark.parametrize("tag", CONCEPTS_BY_NAME["revenue"].tags)
def test_every_revenue_tag_is_accepted(tag: str) -> None:
    year = build_statements(make_facts({tag: 500.0})).latest
    assert year.get("revenue") == 500.0
    assert year.source("revenue") == f"us-gaap:{tag}"


def test_tag_priority_when_several_are_reported() -> None:
    year = latest({"RevenueFromContractWithCustomerExcludingAssessedTax": 900.0})
    assert year.get("revenue") == 1000.0
    assert year.source("revenue") == "us-gaap:Revenues"


def test_gross_profit_reported_or_derived() -> None:
    reported = latest({"CostOfRevenue": 600.0, "GrossProfit": 410.0})
    assert reported.get("gross_profit") == 410.0
    assert reported.source("gross_profit") == "us-gaap:GrossProfit"

    derived = latest({"CostOfGoodsAndServicesSold": 600.0})
    assert derived.get("gross_profit") == 400.0
    assert derived.source("gross_profit") == "derived: revenue - cost_of_revenue"


def test_operating_income_fallback_order() -> None:
    all_three = {
        "OperatingIncomeLoss": 150.0,
        "GrossProfit": 400.0,
        "OperatingExpenses": 260.0,
        "CostsAndExpenses": 870.0,
    }
    assert latest(all_three).get("operating_income") == 150.0

    del all_three["OperatingIncomeLoss"]
    second = latest(all_three)
    assert second.get("operating_income") == 140.0
    assert second.source("operating_income") == "derived: gross_profit - OperatingExpenses"

    third = latest({"CostsAndExpenses": 870.0})
    assert third.get("operating_income") == 130.0
    assert third.source("operating_income") == "derived: revenue - CostsAndExpenses"

    assert latest().get("operating_income") is None


def test_depreciation_and_amortization_fallback_order() -> None:
    combined = latest({"DepreciationDepletionAndAmortization": 50.0, "Depreciation": 30.0})
    assert combined.get("depreciation_amortization") == 50.0

    split = latest({"Depreciation": 30.0, "AmortizationOfIntangibleAssets": 12.0})
    assert split.get("depreciation_amortization") == 42.0
    assert split.source("depreciation_amortization") == (
        "derived: Depreciation + AmortizationOfIntangibleAssets"
    )

    alone = latest({"Depreciation": 30.0})
    assert alone.get("depreciation_amortization") == 30.0
    assert alone.source("depreciation_amortization") == "us-gaap:Depreciation"


def test_ebitda_needs_both_parts() -> None:
    assert latest({"OperatingIncomeLoss": 150.0}).get("ebitda") is None
    both = latest({"OperatingIncomeLoss": 150.0, "DepreciationAndAmortization": 40.0})
    assert both.get("ebitda") == 190.0


def test_cash_fallback_order() -> None:
    combined = latest(
        instants={
            "CashCashEquivalentsAndShortTermInvestments": 300.0,
            "CashAndCashEquivalentsAtCarryingValue": 100.0,
        }
    )
    assert combined.get("cash_and_investments") == 300.0

    summed = latest(
        instants={
            "CashAndCashEquivalentsAtCarryingValue": 100.0,
            "MarketableSecuritiesCurrent": 40.0,
        }
    )
    assert summed.get("cash_and_investments") == 140.0

    cash_only = latest(
        instants={"CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": 90.0}
    )
    assert cash_only.get("cash_and_investments") == 90.0
    assert cash_only.source("cash_and_investments") == (
        "us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"
    )


@pytest.mark.parametrize(
    ("instants", "short", "long", "total"),
    [
        ({"DebtLongtermAndShorttermCombinedAmount": 500.0}, None, None, 500.0),
        ({"DebtCurrent": 50.0, "LongTermDebtNoncurrent": 400.0}, 50.0, 400.0, 450.0),
        (
            {"LongTermDebtCurrent": 20.0, "CommercialPaper": 30.0, "LongTermDebtNoncurrent": 400.0},
            50.0,
            400.0,
            450.0,
        ),
        # LongTermDebt includes the current portion, which is split back out.
        ({"LongTermDebt": 420.0, "LongTermDebtCurrent": 20.0}, 20.0, 400.0, 420.0),
        ({"LongTermDebt": 420.0}, None, 420.0, 420.0),
        ({"ShortTermBorrowings": 30.0}, 30.0, None, 30.0),
        ({}, None, None, None),
    ],
)
def test_debt_resolution(instants, short, long, total) -> None:
    year = latest(instants=instants)
    assert year.get("short_term_debt") == short
    assert year.get("long_term_debt") == long
    assert year.get("total_debt") == total


def test_net_working_capital_prefers_current_totals() -> None:
    year = latest(
        instants={
            "AssetsCurrent": 500.0,
            "LiabilitiesCurrent": 300.0,
            "CashAndCashEquivalentsAtCarryingValue": 120.0,
            "DebtCurrent": 40.0,
            "AccountsReceivableNetCurrent": 200.0,
            "AccountsPayableCurrent": 150.0,
        }
    )
    # (500 - 120) - (300 - 40) = 120
    assert year.get("net_working_capital") == 120.0


def test_net_working_capital_three_account_fallback() -> None:
    with_inventory = latest(
        instants={
            "AccountsReceivableNetCurrent": 200.0,
            "InventoryNet": 80.0,
            "AccountsPayableCurrent": 150.0,
        }
    )
    assert with_inventory.get("net_working_capital") == 130.0
    assert with_inventory.source("net_working_capital") == (
        "derived: accounts_receivable + inventory - accounts_payable"
    )
    no_inventory = latest(
        instants={"AccountsReceivableNetCurrent": 200.0, "AccountsPayableCurrent": 150.0}
    )
    assert no_inventory.get("net_working_capital") == 50.0


def test_share_count_fallbacks() -> None:
    facts = make_facts({"Revenues": 1.0}, shares={"CommonStockSharesOutstanding": 77.0})
    statements = build_statements(facts)
    assert statements.cover_shares is None
    shares = statements.latest_shares()
    assert shares is not None and shares.amount == 77.0

    assert build_statements(make_facts({"Revenues": 1.0})).latest_shares() is None


def test_every_line_item_has_a_rule_that_can_produce_it() -> None:
    """With every concept reported, the resolver must emit every documented line item."""
    produced = _resolve_year(lambda name: Value(100.0, f"test:{name}"))
    assert set(produced) == {item.name for item in LINE_ITEMS}


def test_concept_names_and_tags_are_unique() -> None:
    names = [concept.name for concept in CONCEPTS]
    assert len(names) == len(set(names))
    tags = [(c.taxonomy, tag) for c in CONCEPTS for tag in c.tags]
    assert len(tags) == len(set(tags))


# ------------------------------------------------------------------ period handling


def _entry(start: str | None, end: str, val: float, form: str = "10-K", filed: str = "2026-02-20"):
    entry = {"end": end, "val": val, "accn": f"x-{filed}", "fy": 2025, "fp": "FY", "form": form}
    entry["filed"] = filed
    if start:
        entry["start"] = start
    return entry


def _facts(entries: list[dict[str, Any]], tag: str = "Revenues") -> dict[str, Any]:
    return {"cik": 1, "entityName": "T", "facts": {"us-gaap": {tag: {"units": {"USD": entries}}}}}


def test_only_annual_forms_and_year_long_periods_count() -> None:
    facts = _facts(
        [
            _entry("2025-01-01", "2025-12-31", 400.0),
            _entry("2025-10-01", "2025-12-31", 110.0),  # fourth quarter inside the 10-K
            _entry("2025-01-01", "2025-12-31", 999.0, form="8-K"),
            _entry("2025-07-01", "2025-12-31", 200.0, form="10-KT"),  # transition period
        ]
    )
    statements = build_statements(facts)
    assert len(statements.years) == 1
    assert statements.latest.get("revenue") == 400.0


def test_52_and_53_week_years_are_both_annual() -> None:
    facts = _facts(
        [
            _entry("2023-01-01", "2023-12-30", 100.0),  # 52 weeks, 363 days
            _entry("2023-12-31", "2025-01-03", 110.0),  # 53 weeks, 369 days
        ]
    )
    statements = build_statements(facts)
    assert [y.fiscal_year for y in statements.years] == [2023, 2024]
    assert statements.latest.period_end == date(2025, 1, 3)


@pytest.mark.parametrize(
    ("period_end", "label"),
    [
        (date(2025, 12, 31), 2025),
        (date(2025, 9, 27), 2025),
        (date(2025, 6, 30), 2025),
        (date(2025, 1, 31), 2025),
        (date(2025, 1, 3), 2024),
        (date(2022, 1, 1), 2021),
    ],
)
def test_fiscal_year_label(period_end: date, label: int) -> None:
    assert fiscal_year_label(period_end) == label


def test_fy_field_of_the_filing_is_not_used_for_period_assignment() -> None:
    # Both facts come from the fiscal 2025 10-K and carry fy=2025.
    facts = _facts(
        [_entry("2024-01-01", "2024-12-31", 300.0), _entry("2025-01-01", "2025-12-31", 400.0)]
    )
    statements = build_statements(facts)
    assert statements.series("revenue") == [300.0, 400.0]
    assert [y.fiscal_year for y in statements.years] == [2024, 2025]


def test_malformed_entries_are_skipped() -> None:
    good = _entry("2025-01-01", "2025-12-31", 400.0)
    facts = _facts([{"end": "not-a-date", "val": 1}, {"val": 5}, good])
    assert build_statements(facts).latest.get("revenue") == 400.0


def test_calendar_falls_back_to_net_income_when_revenue_is_missing() -> None:
    facts = _facts([_entry("2025-01-01", "2025-12-31", 55.0)], tag="NetIncomeLoss")
    year = build_statements(facts).latest
    assert year.get("net_income") == 55.0
    assert year.get("revenue") is None


def test_missing_inputs_produce_warnings() -> None:
    statements = build_statements(make_facts({"Revenues": 1000.0}))
    text = " ".join(statements.warnings)
    for item in ("operating_income", "depreciation_amortization", "capex", "debt", "cash"):
        assert item in text


@pytest.mark.parametrize("document", [{}, {"facts": {}}, {"facts": {"ifrs-full": {}}}])
def test_no_usable_facts_is_an_error(document: dict[str, Any]) -> None:
    with pytest.raises(NormalizationError, match="no annual US GAAP facts"):
        build_statements(document)

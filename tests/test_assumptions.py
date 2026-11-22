from __future__ import annotations

from pathlib import Path

import pytest

from stock_valuation.assumptions import (
    fade,
    load_assumptions_file,
    merge_overrides,
    resolve_assumptions,
    revenue_cagr,
    validate_raw,
)
from stock_valuation.errors import AssumptionError
from stock_valuation.normalize import Statements, build_statements

from .conftest import EXAMPLES, M, make_facts

MARKET = {
    "share_price": 22.0,
    "risk_free_rate": 0.04,
    "equity_risk_premium": 0.05,
    "beta": 1.1,
    "pre_tax_cost_of_debt": 0.055,
}
TERMINAL = {"growth": 0.025, "exit_multiple": 9.0}


def minimal() -> dict:
    return {"market": dict(MARKET), "terminal": dict(TERMINAL)}


def test_toml_and_yaml_examples_load_identically() -> None:
    from_toml = load_assumptions_file(EXAMPLES / "assumptions.toml")
    from_yaml = load_assumptions_file(EXAMPLES / "assumptions.yaml")
    assert from_toml == from_yaml
    assert from_toml["market"] == MARKET
    assert from_toml["operating"]["revenue_growth"] == [0.09, 0.08, 0.07, 0.06, 0.05]


def test_unsupported_file_type(tmp_path: Path) -> None:
    path = tmp_path / "assumptions.json"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(AssumptionError, match="unsupported"):
        load_assumptions_file(path)


@pytest.mark.parametrize(
    "document",
    [
        {"markets": {}},
        {"market": {"share_prise": 10}},
        {"market": 5},
        ["market"],
    ],
)
def test_unknown_tables_and_keys_are_rejected(document) -> None:
    with pytest.raises(AssumptionError):
        validate_raw(document)


def test_merge_overrides_skips_none_and_does_not_mutate() -> None:
    raw = minimal()
    merged = merge_overrides(
        raw, {"market.share_price": 30.0, "market.beta": None, "model.wacc": 0.09}
    )
    assert merged["market"]["share_price"] == 30.0
    assert merged["market"]["beta"] == 1.1
    assert merged["model"] == {"wacc": 0.09}
    assert raw["market"]["share_price"] == 22.0
    assert "model" not in raw


def test_operating_defaults_come_from_the_last_three_years(sample_statements: Statements) -> None:
    resolved = resolve_assumptions(minimal(), sample_statements)
    op = resolved.operating

    assert op.projection_years == 5
    assert op.ebit_margin[0] == pytest.approx((155 / 968 + 168 / 1050 + 190 / 1150) / 3)
    assert len(set(op.ebit_margin)) == 1
    assert op.tax_rate == pytest.approx(0.21)
    assert op.da_pct_revenue == pytest.approx((39 / 968 + 42 / 1050 + 46 / 1150) / 3)
    assert op.capex_pct_revenue == pytest.approx((48 / 968 + 52 / 1050 + 58 / 1150) / 3)
    assert op.nwc_pct_revenue == pytest.approx((52 / 968 + 58 / 1050 + 65 / 1150) / 3)

    cagr = (1150 / 968) ** 0.5 - 1
    assert op.revenue_growth[0] == pytest.approx(cagr)
    assert op.revenue_growth == pytest.approx(fade(cagr, 0.025, 5))

    assert resolved.sources["operating.ebit_margin"] == (
        "operating income / revenue, average FY2023 to FY2025"
    )
    assert resolved.sources["terminal.growth"] == "assumptions input"


def test_balance_defaults_come_from_the_latest_year(sample_statements: Statements) -> None:
    balance = resolve_assumptions(minimal(), sample_statements).balance
    assert balance.total_debt == 200 * M
    assert balance.cash_and_investments == 200 * M
    assert balance.shares_outstanding == 100 * M
    assert balance.noncontrolling_interest == 0.0
    assert balance.preferred_equity == 0.0


def test_user_values_override_derived_ones(sample_statements: Statements) -> None:
    raw = minimal()
    raw["operating"] = {"ebit_margin": 0.18, "tax_rate": 0.25, "revenue_growth": [0.05, 0.04]}
    raw["balance"] = {"shares_outstanding": 120 * M, "total_debt": 0}
    raw["model"] = {"mid_year": True}
    resolved = resolve_assumptions(raw, sample_statements)

    assert resolved.operating.projection_years == 2
    assert resolved.operating.revenue_growth == (0.05, 0.04)
    assert resolved.operating.ebit_margin == (0.18, 0.18)
    assert resolved.operating.tax_rate == 0.25
    assert resolved.balance.shares_outstanding == 120 * M
    assert resolved.balance.total_debt == 0.0
    assert resolved.mid_year is True
    assert resolved.sources["operating.ebit_margin"] == "assumptions input"
    assert resolved.sources["balance.shares_outstanding"] == "assumptions input"


def test_series_length_must_match_projection_years(sample_statements: Statements) -> None:
    raw = minimal()
    raw["operating"] = {"projection_years": 3, "revenue_growth": [0.05, 0.04]}
    with pytest.raises(AssumptionError, match="2 values but the projection has 3 years"):
        resolve_assumptions(raw, sample_statements)


@pytest.mark.parametrize("missing", ["share_price", "beta"])
def test_market_inputs_are_never_defaulted(sample_statements: Statements, missing: str) -> None:
    raw = minimal()
    del raw["market"][missing]
    with pytest.raises(AssumptionError, match=f"market.{missing}"):
        resolve_assumptions(raw, sample_statements)


@pytest.mark.parametrize("missing", ["growth", "exit_multiple"])
def test_terminal_inputs_are_never_defaulted(sample_statements: Statements, missing: str) -> None:
    raw = minimal()
    del raw["terminal"][missing]
    with pytest.raises(AssumptionError, match=f"terminal.{missing}"):
        resolve_assumptions(raw, sample_statements)


def test_direct_wacc_makes_capm_inputs_optional(sample_statements: Statements) -> None:
    raw = {"market": {"share_price": 22.0}, "terminal": dict(TERMINAL), "model": {"wacc": 0.09}}
    resolved = resolve_assumptions(raw, sample_statements)
    assert resolved.wacc_override == 0.09
    assert resolved.market.beta is None


def test_non_numeric_values_are_rejected(sample_statements: Statements) -> None:
    raw = minimal()
    raw["market"]["beta"] = "1.1"
    with pytest.raises(AssumptionError, match=r"market\.beta must be a number"):
        resolve_assumptions(raw, sample_statements)


def test_ratio_that_cannot_be_derived_must_be_supplied() -> None:
    statements = build_statements(make_facts({"Revenues": 1000.0}))
    raw = minimal()
    raw["operating"] = {"revenue_growth": 0.05}
    with pytest.raises(AssumptionError, match=r"operating\.ebit_margin could not be derived"):
        resolve_assumptions(raw, statements)


def test_revenue_cagr_and_fade(sample_statements: Statements) -> None:
    assert revenue_cagr(sample_statements.years) == pytest.approx((1150 / 800) ** 0.25 - 1)
    assert revenue_cagr(sample_statements.last(1)) is None
    assert fade(0.10, 0.02, 4) == pytest.approx((0.10, 0.08, 0.06, 0.04))

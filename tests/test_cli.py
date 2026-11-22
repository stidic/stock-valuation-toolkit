"""End-to-end CLI runs against the synthetic fixtures, fully offline."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

import pytest
import responses

from stock_valuation.cli import main

from .conftest import EXAMPLES, FIXTURES

OFFLINE = ["--offline", "--cache-dir", str(FIXTURES)]
ASSUMPTIONS = ["--assumptions", str(EXAMPLES / "assumptions.toml")]
PEERS = ["--peers", str(EXAMPLES / "peers.csv")]


@pytest.fixture(autouse=True)
def _block_network():
    """Any HTTP request during a CLI test is a failure."""
    with responses.RequestsMock() as mock:
        yield mock


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main([*OFFLINE, *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_fetch(capsys) -> None:
    code, out, _ = run(capsys, "fetch", "SAMPLECO")
    assert code == 0
    assert "Sample Co (synthetic test fixture)" in out
    assert "9999999991" in out
    assert "5 (FY2021 to FY2025)" in out
    assert "10-K filed 2026-02-20" in out


def test_statements_table(capsys) -> None:
    code, out, _ = run(capsys, "statements", "sampleco", "--years", "3", "--sources")
    assert code == 0
    assert "FY2023" in out and "FY2022" not in out
    assert re.search(r"Revenue\s+968\.0\s+1,050\.0\s+1,150\.0", out)
    assert "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" in out


def test_statements_csv_and_json(capsys) -> None:
    _, out, _ = run(capsys, "statements", "SAMPLECO", "--format", "csv")
    rows = {row["line_item"]: row for row in csv.DictReader(io.StringIO(out))}
    assert float(rows["revenue"]["2025-12-31"]) == 1_150_000_000
    assert rows["total_debt"]["2021-12-31"] == ""

    _, out, _ = run(capsys, "statements", "SAMPLECO", "--format", "json", "--years", "1")
    document = json.loads(out)
    assert document["years"][0]["values"]["total_debt"] == {
        "amount": 200_000_000.0,
        "source": "derived: short_term_debt + long_term_debt",
    }


def test_statements_as_reported(capsys) -> None:
    _, restated, _ = run(capsys, "statements", "SAMPLECO", "--format", "csv")
    _, original, _ = run(capsys, "statements", "SAMPLECO", "--format", "csv", "--as-reported")
    assert "operating_income,USD,120000000.0,136000000.0,155000000.0" in restated
    assert "operating_income,USD,120000000.0,136000000.0,153000000.0" in original


def test_company_can_be_given_as_cik(capsys) -> None:
    code, out, _ = run(capsys, "statements", "9999999991")
    assert code == 0 and "Sample Co" in out


def test_tags(capsys) -> None:
    code, out, _ = run(capsys, "tags")
    assert code == 0
    assert "us-gaap:Revenues" in out and "net_working_capital" in out


def test_dcf(capsys) -> None:
    code, out, _ = run(capsys, "dcf", "SAMPLECO", *ASSUMPTIONS)
    assert code == 0
    assert re.search(r"WACC\s+9\.07%", out)
    assert re.search(r"Revenue\s+1,253\.5\s+1,353\.8", out)
    assert re.search(r"Value per share\s+25\.14\s+25\.31", out)


def test_flags_override_the_assumptions_file(capsys) -> None:
    _, base, _ = run(capsys, "dcf", "SAMPLECO", *ASSUMPTIONS)
    _, changed, _ = run(
        capsys, "dcf", "SAMPLECO", *ASSUMPTIONS, "--wacc", "0.10", "--exit-multiple", "10"
    )
    assert "WACC (set directly)" in changed and "10.00%" in changed
    assert "Cost of equity (CAPM)" in base and "Cost of equity (CAPM)" not in changed
    assert "10.0x" in changed


def test_dcf_without_a_file_needs_only_flags(capsys) -> None:
    code, out, _ = run(
        capsys,
        "dcf",
        "SAMPLECO",
        "--price",
        "22",
        "--wacc",
        "0.09",
        "--terminal-growth",
        "0.02",
        "--exit-multiple",
        "9",
    )
    assert code == 0
    assert "revenue CAGR FY2023 to FY2025, faded linearly toward terminal growth" in out


def test_sensitivity(capsys) -> None:
    code, out, _ = run(capsys, "sensitivity", "SAMPLECO", *ASSUMPTIONS)
    assert code == 0
    assert "WACC \\ Terminal growth" in out and "WACC \\ Exit EV/EBITDA" in out
    assert "25.14" in out and "25.31" in out


def test_comps_from_csv_and_flags(capsys) -> None:
    code, from_csv, _ = run(capsys, "comps", "SAMPLECO", "--price", "22", *PEERS)
    assert code == 0
    assert re.search(r"PEERONE\s+FY2025\s+30\.00\s+4,500\.0\s+4,650\.0", from_csv)
    assert re.search(r"EV / EBITDA\s+3\s+9\.17x\s+9\.68x", from_csv)

    _, from_flags, _ = run(
        capsys,
        "comps",
        "SAMPLECO",
        "--price",
        "22",
        "--peer",
        "PEERONE=30",
        "--peer",
        "PEERTWO=22",
        "--peer",
        "PEERTHREE=18",
    )
    assert from_flags == from_csv


def test_report_html(capsys, tmp_path: Path) -> None:
    output = tmp_path / "out" / "report.html"
    code, out, err = run(capsys, "report", "SAMPLECO", *ASSUMPTIONS, *PEERS, "-o", str(output))
    assert code == 0 and out == "" and "wrote" in err

    text = output.read_text(encoding="utf-8")
    assert text.startswith("<!DOCTYPE html>")
    assert "Sample Co (synthetic test fixture)" in text
    for heading in (
        "Summary",
        "Historical financials",
        "Assumptions",
        "Discounted cash flow",
        "Sensitivity",
        "Comparable companies",
        "Data sources",
        "Method",
        "Disclaimer",
    ):
        assert f"<h2>{heading}</h2>" in text
    assert '<td class="base">25.14</td>' in text
    assert "not investment advice" in text
    # Self-contained: no scripts, no external stylesheets, fonts, or images.
    assert "<script" not in text and "<link" not in text and "<img" not in text
    assert "@import" not in text and "url(" not in text
    external = set(re.findall(r'(?:src|href)="([^"]+)"', text))
    assert all(url.startswith("https://www.sec.gov/Archives/") for url in external)


def test_report_markdown_to_stdout(capsys) -> None:
    code, out, _ = run(capsys, "report", "SAMPLECO", *ASSUMPTIONS, "--format", "md")
    assert code == 0
    assert out.startswith("# Valuation report: Sample Co (synthetic test fixture)")
    assert "| Gordon growth | 2,513.9 | 2,513.9 | 25.14 | 14.3% |" in out
    assert "| **25.14** |" in out
    assert "## Comparable companies" not in out


def test_report_format_follows_the_file_extension(capsys, tmp_path: Path) -> None:
    output = tmp_path / "report.md"
    run(capsys, "report", "SAMPLECO", *ASSUMPTIONS, *PEERS, "-o", str(output))
    text = output.read_text(encoding="utf-8")
    assert text.startswith("# Valuation report") and "## Comparable companies" in text


def test_common_options_work_after_the_subcommand(capsys) -> None:
    code = main(["statements", "SAMPLECO", "--offline", "--cache-dir", str(FIXTURES)])
    assert code == 0 and "Sample Co" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["dcf", "SAMPLECO"], "terminal.growth is required"),
        (["dcf", "NOSUCHCO", "--price", "5"], "not in the SEC ticker table"),
        (["comps", "SAMPLECO", "--price", "22"], "comps needs peers"),
        (["comps", "SAMPLECO", "--peer", "PEERONE=30"], "share price"),
        (["statements", "424242"], "offline mode"),
    ],
)
def test_errors_exit_with_code_2_and_a_message(capsys, argv, message) -> None:
    code, _, err = run(capsys, *argv)
    assert code == 2
    assert err.startswith("error: ") and message in err


def test_online_mode_without_user_agent_stops_before_any_request(capsys, tmp_path: Path) -> None:
    code = main(["--cache-dir", str(tmp_path), "fetch", "SAMPLECO"])
    assert code == 2
    assert "EDGAR_USER_AGENT" in capsys.readouterr().err

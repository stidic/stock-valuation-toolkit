"""Command line interface: ``stock-val``."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from . import formatting as fmt
from .assumptions import RawAssumptions, load_assumptions_file, merge_overrides
from .cache import DEFAULT_CACHE_DIR, DEFAULT_TTL_SECONDS, DiskCache
from .client import USER_AGENT_ENV_VAR, Company, EdgarClient
from .comps import (
    PeerInput,
    balance_from_statements,
    company_metrics,
    load_peers_csv,
    parse_peer_flag,
    run_comps,
)
from .errors import AssumptionError, EdgarValuationError
from .filings import CompanyProfile, format_fiscal_year_end, parse_profile
from .normalize import Statements, build_statements
from .report import build_report, render
from .tables import (
    Table,
    assumptions_table,
    bridge_table,
    comps_tables,
    projection_table,
    sensitivity_table,
    sources_table,
    statements_table,
    summary_table,
    wacc_table,
)
from .tags import CONCEPTS, LINE_ITEMS
from .valuation import Valuation, peer_metrics, value_company

SUPPRESS = argparse.SUPPRESS


# ----------------------------------------------------------------------------
# Argument parsing
# ----------------------------------------------------------------------------


def _common_options() -> argparse.ArgumentParser:
    """Options accepted both before and after the subcommand."""
    parser = argparse.ArgumentParser(add_help=False)
    group = parser.add_argument_group("EDGAR access")
    group.add_argument(
        "--user-agent",
        default=SUPPRESS,
        help=f"User-Agent sent to the SEC (default: ${USER_AGENT_ENV_VAR})",
    )
    group.add_argument(
        "--cache-dir",
        default=SUPPRESS,
        help=f"response cache directory (default: {DEFAULT_CACHE_DIR})",
    )
    group.add_argument(
        "--cache-ttl-hours",
        type=float,
        default=SUPPRESS,
        help=f"hours before a cached response is fetched again "
        f"(default: {DEFAULT_TTL_SECONDS / 3600:g})",
    )
    group.add_argument(
        "--offline",
        action="store_true",
        default=SUPPRESS,
        help="never use the network; read only from the cache directory",
    )
    group.add_argument(
        "--refresh",
        action="store_true",
        default=SUPPRESS,
        help="ignore cached responses and fetch again",
    )
    return parser


def _valuation_options() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    group = parser.add_argument_group("valuation inputs (override the assumptions file)")
    group.add_argument("--assumptions", metavar="FILE", help="TOML or YAML assumptions file")
    group.add_argument("--price", type=float, help="current share price")
    group.add_argument("--risk-free", type=float, help="risk-free rate, e.g. 0.04")
    group.add_argument("--erp", type=float, help="equity risk premium, e.g. 0.05")
    group.add_argument("--beta", type=float, help="equity beta")
    group.add_argument("--cost-of-debt", type=float, help="pre-tax cost of debt, e.g. 0.055")
    group.add_argument("--wacc", type=float, help="set WACC directly and skip the CAPM build")
    group.add_argument("--terminal-growth", type=float, help="terminal growth rate, e.g. 0.025")
    group.add_argument("--exit-multiple", type=float, help="terminal EV/EBITDA multiple")
    group.add_argument("--tax-rate", type=float, help="tax rate applied to EBIT")
    group.add_argument("--shares", type=float, help="shares outstanding (raw count)")
    group.add_argument(
        "--mid-year", action="store_true", default=None, help="use the mid-year convention"
    )
    return parser


def _peer_options() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    group = parser.add_argument_group("peers")
    group.add_argument("--peers", metavar="CSV", help="peer list with ticker,price[,shares]")
    group.add_argument(
        "--peer",
        action="append",
        default=[],
        metavar="TICKER=PRICE",
        help="one peer and its share price; repeatable",
    )
    return parser


def build_parser() -> argparse.ArgumentParser:
    common = _common_options()
    valuation = _valuation_options()
    peers = _peer_options()

    parser = argparse.ArgumentParser(
        prog="stock-val",
        description="Equity valuation from SEC EDGAR XBRL data.",
        parents=[common],
    )
    parser.add_argument("--version", action="version", version=f"stock-val {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    fetch = commands.add_parser(
        "fetch", parents=[common], help="download and cache a company's EDGAR data"
    )
    fetch.add_argument("company", help="ticker or CIK")
    fetch.set_defaults(handler=cmd_fetch)

    statements = commands.add_parser(
        "statements", parents=[common], help="print normalized annual statements"
    )
    statements.add_argument("company", help="ticker or CIK")
    statements.add_argument("--years", type=int, default=5, help="fiscal years to show")
    statements.add_argument("--format", choices=("table", "csv", "json"), default="table")
    statements.add_argument(
        "--sources", action="store_true", help="also show the tag behind each line item"
    )
    statements.add_argument(
        "--as-reported",
        action="store_true",
        help="use each period's first reported value instead of the latest restatement",
    )
    statements.set_defaults(handler=cmd_statements)

    tags = commands.add_parser("tags", help="print the XBRL tag mapping")
    tags.set_defaults(handler=cmd_tags)

    dcf = commands.add_parser(
        "dcf", parents=[common, valuation], help="run the discounted cash flow model"
    )
    dcf.add_argument("company", help="ticker or CIK")
    dcf.set_defaults(handler=cmd_dcf)

    sensitivity = commands.add_parser(
        "sensitivity", parents=[common, valuation], help="print the DCF sensitivity tables"
    )
    sensitivity.add_argument("company", help="ticker or CIK")
    sensitivity.set_defaults(handler=cmd_sensitivity)

    comps = commands.add_parser(
        "comps", parents=[common, valuation, peers], help="trading multiples against a peer list"
    )
    comps.add_argument("company", help="ticker or CIK")
    comps.set_defaults(handler=cmd_comps)

    report = commands.add_parser(
        "report", parents=[common, valuation, peers], help="write an HTML or Markdown report"
    )
    report.add_argument("company", help="ticker or CIK")
    report.add_argument(
        "--format",
        choices=("html", "md"),
        help="default: from the output file extension, else html",
    )
    report.add_argument("-o", "--output", metavar="FILE", help="output path (default: stdout)")
    report.set_defaults(handler=cmd_report)

    return parser


# ----------------------------------------------------------------------------
# Shared helpers
# ----------------------------------------------------------------------------


def make_client(args: argparse.Namespace) -> EdgarClient:
    ttl_hours = getattr(args, "cache_ttl_hours", DEFAULT_TTL_SECONDS / 3600)
    cache = DiskCache(getattr(args, "cache_dir", DEFAULT_CACHE_DIR), ttl_seconds=ttl_hours * 3600)
    return EdgarClient(
        user_agent=getattr(args, "user_agent", None),
        cache=cache,
        offline=getattr(args, "offline", False),
    )


def _label(company: Company, identifier: str) -> str:
    return company.ticker or identifier.strip().upper()


def load_statements(
    client: EdgarClient, identifier: str, args: argparse.Namespace, *, restated: bool = True
) -> tuple[Company, Statements]:
    company = client.lookup(identifier)
    refresh = getattr(args, "refresh", False)
    facts = client.company_facts(company.cik, refresh=refresh)
    return company, build_statements(facts, restated=restated)


def load_profile(client: EdgarClient, cik: int, args: argparse.Namespace) -> CompanyProfile:
    return parse_profile(client.submissions(cik, refresh=getattr(args, "refresh", False)))


def raw_assumptions(args: argparse.Namespace) -> RawAssumptions:
    raw = load_assumptions_file(args.assumptions) if args.assumptions else {}
    return merge_overrides(
        raw,
        {
            "market.share_price": args.price,
            "market.risk_free_rate": args.risk_free,
            "market.equity_risk_premium": args.erp,
            "market.beta": args.beta,
            "market.pre_tax_cost_of_debt": args.cost_of_debt,
            "model.wacc": args.wacc,
            "model.mid_year": args.mid_year,
            "terminal.growth": args.terminal_growth,
            "terminal.exit_multiple": args.exit_multiple,
            "operating.tax_rate": args.tax_rate,
            "balance.shares_outstanding": args.shares,
        },
    )


def peer_inputs(args: argparse.Namespace) -> list[PeerInput]:
    peers = load_peers_csv(args.peers) if args.peers else []
    peers.extend(parse_peer_flag(text) for text in args.peer)
    return peers


def run_valuation(
    args: argparse.Namespace, *, with_peers: bool = False, with_profile: bool = False
) -> Valuation:
    client = make_client(args)
    company, statements = load_statements(client, args.company, args)
    peers = peer_metrics(client, peer_inputs(args)) if with_peers else []
    profile = load_profile(client, company.cik, args) if with_profile else None
    return value_company(
        _label(company, args.company),
        statements,
        raw_assumptions(args),
        peers=peers,
        profile=profile,
    )


def _print_tables(*tables: Table) -> None:
    print("\n\n".join(table.to_text() for table in tables))


def _print_warnings(statements: Statements) -> None:
    for warning in statements.warnings:
        print(f"warning: {warning}", file=sys.stderr)


# ----------------------------------------------------------------------------
# Commands
# ----------------------------------------------------------------------------


def cmd_fetch(args: argparse.Namespace) -> int:
    client = make_client(args)
    company = client.lookup(args.company)
    refresh = getattr(args, "refresh", False)
    facts = client.company_facts(company.cik, refresh=refresh)
    profile = load_profile(client, company.cik, args)
    statements = build_statements(facts)

    us_gaap_tags = len((facts.get("facts") or {}).get("us-gaap", {}))
    rows = [
        ("Company", profile.name or statements.entity_name),
        ("CIK", f"{company.cik:010d}"),
        ("Tickers", ", ".join(profile.tickers) or "none listed"),
        ("Exchanges", ", ".join(profile.exchanges) or "none listed"),
        ("Industry (SIC)", f"{profile.sic} {profile.sic_description}".strip() or fmt.MISSING),
        ("Fiscal year end", format_fiscal_year_end(profile.fiscal_year_end) or fmt.MISSING),
        ("US GAAP tags reported", str(us_gaap_tags)),
        (
            "Annual periods found",
            f"{len(statements.years)} "
            f"(FY{statements.years[0].fiscal_year} to FY{statements.latest.fiscal_year})",
        ),
    ]
    filing = profile.latest_annual_filing
    if filing is not None:
        rows.append(("Latest annual filing", f"{filing.form} filed {filing.filing_date}"))
        rows.append(("Filing URL", filing.url))
    rows.append(("Cache directory", str(client.cache.directory)))
    width = max(len(label) for label, _ in rows)
    for label, value in rows:
        print(f"{label.ljust(width)}  {value}")
    _print_warnings(statements)
    return 0


def cmd_statements(args: argparse.Namespace) -> int:
    client = make_client(args)
    _, statements = load_statements(client, args.company, args, restated=not args.as_reported)
    shown = statements.last(args.years)

    if args.format == "json":
        document = {
            "cik": statements.cik,
            "entity_name": statements.entity_name,
            "years": [
                {
                    "fiscal_year": year.fiscal_year,
                    "period_start": year.period_start.isoformat(),
                    "period_end": year.period_end.isoformat(),
                    "values": {
                        name: {"amount": value.amount, "source": value.source}
                        for name, value in year.values.items()
                    },
                }
                for year in shown
            ],
        }
        json.dump(document, sys.stdout, indent=2)
        print()
    elif args.format == "csv":
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(["line_item", "unit", *(year.period_end.isoformat() for year in shown)])
        for item in LINE_ITEMS:
            amounts = [year.get(item.name) for year in shown]
            writer.writerow(
                [item.name, item.unit, *("" if a is None else repr(a) for a in amounts)]
            )
    else:
        print(statements.entity_name)
        tables = [statements_table(statements, args.years)]
        if args.sources:
            tables.append(sources_table(statements))
        _print_tables(*tables)
    _print_warnings(statements)
    return 0


def cmd_tags(args: argparse.Namespace) -> int:
    concepts = Table(
        "Concepts and accepted tags, in priority order",
        ("Concept", "Period", "Tags"),
        tuple(
            (
                concept.name,
                concept.period,
                ", ".join(f"{concept.taxonomy}:{tag}" for tag in concept.tags),
            )
            for concept in CONCEPTS
        ),
    )
    print(concepts.to_text())
    print()
    print("Line items and resolution rules")
    for item in LINE_ITEMS:
        print(f"{item.name}\n    {item.rule}")
    return 0


def cmd_dcf(args: argparse.Namespace) -> int:
    valuation = run_valuation(args)
    print(valuation.statements.entity_name)
    _print_tables(
        assumptions_table(valuation),
        wacc_table(valuation.wacc, valuation.wacc_detail),
        projection_table(valuation.dcf),
        bridge_table(valuation.dcf),
        summary_table(valuation),
    )
    _print_warnings(valuation.statements)
    return 0


def cmd_sensitivity(args: argparse.Namespace) -> int:
    valuation = run_valuation(args)
    terminal = valuation.assumptions.terminal
    print(valuation.statements.entity_name)
    _print_tables(
        sensitivity_table(valuation.growth_table, valuation.wacc, terminal.growth),
        sensitivity_table(valuation.multiple_table, valuation.wacc, terminal.exit_multiple),
    )
    return 0


def cmd_comps(args: argparse.Namespace) -> int:
    inputs = peer_inputs(args)
    if not inputs:
        raise AssumptionError("comps needs peers: use --peers FILE or --peer TICKER=PRICE")
    raw = raw_assumptions(args)
    price = raw.get("market", {}).get("share_price")
    if price is None:
        raise AssumptionError("comps needs the target's share price: use --price")

    client = make_client(args)
    company, statements = load_statements(client, args.company, args)
    shares = raw.get("balance", {}).get("shares_outstanding")
    balance = balance_from_statements(statements, shares)
    target = company_metrics(_label(company, args.company), statements, float(price), balance)
    result = run_comps(target, balance, peer_metrics(client, inputs))

    print(statements.entity_name)
    _print_tables(*comps_tables(result))
    _print_warnings(statements)
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    valuation = run_valuation(args, with_peers=True, with_profile=True)
    output_format = args.format
    if output_format is None:
        suffix = Path(args.output).suffix.lower() if args.output else ""
        output_format = "md" if suffix in {".md", ".markdown"} else "html"
    text = render(build_report(valuation), output_format)
    if args.output:
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path}", file=sys.stderr)
    else:
        sys.stdout.write(text)
    _print_warnings(valuation.statements)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "cache_ttl_hours", 1.0) < 0:
        parser.error("--cache-ttl-hours cannot be negative")
    try:
        return int(args.handler(args))
    except EdgarValuationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())

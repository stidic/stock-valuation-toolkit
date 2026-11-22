"""Render a valuation as a self-contained Markdown or HTML report.

The report is built once as a list of sections and then rendered. The HTML
output has inline CSS and an inline SVG chart, loads nothing from the network,
and runs no script.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import date

from . import formatting as fmt
from .filings import format_fiscal_year_end
from .tables import (
    Table,
    ValueRange,
    assumptions_table,
    bridge_table,
    comps_tables,
    projection_table,
    ranges_table,
    sensitivity_table,
    sources_table,
    statements_table,
    summary_table,
    value_ranges,
    wacc_table,
)
from .valuation import Valuation

DISCLAIMER = (
    "This report is generated from public filings and user-supplied assumptions. "
    "It is not investment advice."
)

METHOD_NOTES = """\
UFCF = EBIT x (1 - tax rate) + D&A - capex - change in net working capital
Cost of equity = risk-free rate + beta x equity risk premium
WACC = E/(D+E) x cost of equity + D/(D+E) x pre-tax cost of debt x (1 - tax rate)
Terminal value (Gordon growth) = UFCF_N x (1 + g) / (WACC - g)
Terminal value (exit multiple) = EBITDA_N x exit multiple
Enterprise value = PV of projected UFCF + PV of terminal value
Equity value = enterprise value - debt + cash and short-term investments
               - noncontrolling interest - preferred equity"""


@dataclass(frozen=True)
class Section:
    title: str
    paragraphs: tuple[str, ...] = ()
    tables: tuple[Table, ...] = ()
    preformatted: str = ""
    ranges: tuple[ValueRange, ...] = ()


@dataclass(frozen=True)
class Report:
    title: str
    meta: tuple[tuple[str, str], ...]
    sections: tuple[Section, ...]
    share_price: float


def build_report(valuation: Valuation, report_date: date | None = None) -> Report:
    statements = valuation.statements
    latest = statements.latest
    profile = valuation.profile
    report_date = report_date or date.today()

    meta: list[tuple[str, str]] = [
        ("Company", statements.entity_name),
        ("Ticker", valuation.ticker),
        ("CIK", f"{statements.cik:010d}"),
    ]
    if profile is not None:
        if profile.sic_description:
            meta.append(("Industry (SIC)", f"{profile.sic} {profile.sic_description}".strip()))
        if profile.fiscal_year_end:
            meta.append(("Fiscal year end", format_fiscal_year_end(profile.fiscal_year_end)))
        filing = profile.latest_annual_filing
        if filing is not None:
            meta.append(
                ("Latest annual filing", f"{filing.form} filed {filing.filing_date}: {filing.url}")
            )
    meta.extend(
        [
            (
                "Base year",
                f"FY{latest.fiscal_year} (period ending {latest.period_end.isoformat()})",
            ),
            ("Report date", report_date.isoformat()),
        ]
    )

    ranges = value_ranges(valuation)
    base_wacc = valuation.wacc
    terminal = valuation.assumptions.terminal

    sections = [
        Section(
            "Summary",
            paragraphs=(
                f"Discounted cash flow value per share is "
                f"{fmt.per_share(valuation.dcf.gordon.value_per_share)} with a Gordon growth "
                f"terminal value and {fmt.per_share(valuation.dcf.exit.value_per_share)} with an "
                f"exit multiple terminal value, against an input share price of "
                f"{fmt.per_share(valuation.share_price)}. WACC is {fmt.percent(base_wacc, 2)}.",
            ),
            tables=(summary_table(valuation), ranges_table(ranges, valuation.share_price)),
            ranges=ranges,
        ),
        Section("Historical financials", tables=(statements_table(statements),)),
        Section(
            "Assumptions",
            paragraphs=(
                "Values marked as assumptions input were supplied by the user. The rest "
                "were derived from the filings as described in the source column.",
            ),
            tables=(
                assumptions_table(valuation),
                wacc_table(valuation.wacc, valuation.wacc_detail),
            ),
        ),
        Section(
            "Discounted cash flow",
            paragraphs=(
                f"The valuation date is the end of FY{latest.fiscal_year}. "
                "Cash flows are discounted "
                + ("at mid-year." if valuation.assumptions.mid_year else "at year end."),
            ),
            tables=(projection_table(valuation.dcf), bridge_table(valuation.dcf)),
        ),
        Section(
            "Sensitivity",
            paragraphs=("Each cell is value per share. The base case is in bold.",),
            tables=(
                sensitivity_table(valuation.growth_table, base_wacc, terminal.growth),
                sensitivity_table(valuation.multiple_table, base_wacc, terminal.exit_multiple),
            ),
        ),
    ]

    if valuation.comps is not None:
        sections.append(
            Section(
                "Comparable companies",
                paragraphs=(
                    "Peer financials are the latest fiscal year from EDGAR. Share prices "
                    "are user inputs.",
                ),
                tables=comps_tables(valuation.comps),
            )
        )

    notes = list(statements.warnings)
    sections.extend(
        [
            Section(
                "Data sources",
                paragraphs=(
                    "Financial data comes from the SEC EDGAR XBRL company facts API. "
                    "The table shows which tag or derivation supplied each line item.",
                    *notes,
                ),
                tables=(sources_table(statements),),
            ),
            Section("Method", preformatted=METHOD_NOTES),
            Section("Disclaimer", paragraphs=(DISCLAIMER,)),
        ]
    )

    title = f"Valuation report: {statements.entity_name or valuation.ticker}"
    return Report(
        title=title, meta=tuple(meta), sections=tuple(sections), share_price=valuation.share_price
    )


# ----------------------------------------------------------------------------
# Markdown
# ----------------------------------------------------------------------------


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|")


def _markdown_table(table: Table) -> str:
    lines = [f"**{table.title}**", ""]
    lines.append("| " + " | ".join(_md_cell(h) for h in table.headers) + " |")
    lines.append("| " + " | ".join(["---"] + ["---:"] * (len(table.headers) - 1)) + " |")
    for r, row in enumerate(table.rows):
        cells = [
            f"**{_md_cell(cell)}**" if table.highlight == (r, c) else _md_cell(cell)
            for c, cell in enumerate(row)
        ]
        lines.append("| " + " | ".join(cells) + " |")
    if table.note:
        lines.extend(["", f"_{table.note}_"])
    return "\n".join(lines)


def render_markdown(report: Report) -> str:
    parts = [f"# {report.title}", ""]
    parts.extend(f"- {label}: {value}" for label, value in report.meta)
    for section in report.sections:
        parts.extend(["", f"## {section.title}"])
        for paragraph in section.paragraphs:
            parts.extend(["", paragraph])
        for table in section.tables:
            parts.extend(["", _markdown_table(table)])
        if section.preformatted:
            parts.extend(["", "```", section.preformatted, "```"])
    return "\n".join(parts) + "\n"


# ----------------------------------------------------------------------------
# HTML
# ----------------------------------------------------------------------------

CSS = """
:root { --ink: #111; --rule: #111; --muted: #555; --paper: #fff; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 48px 32px 96px; background: var(--paper); color: var(--ink);
  font: 400 15px/1.5 "Inter Tight", Inter, "Helvetica Neue", Arial, sans-serif;
}
main { max-width: 1040px; margin: 0; }
h1 { font-size: 44px; line-height: 1.05; font-weight: 800; letter-spacing: -0.02em;
     margin: 0 0 24px; }
h2 { font-size: 24px; font-weight: 800; margin: 56px 0 12px; padding-top: 12px;
     border-top: 1px solid var(--rule); }
h3 { font: 500 12px/1.4 "JetBrains Mono", ui-monospace, Menlo, Consolas, monospace;
     text-transform: uppercase; letter-spacing: 0.06em; margin: 28px 0 8px; }
p { margin: 0 0 12px; max-width: 72ch; }
dl.meta { display: grid; grid-template-columns: max-content 1fr; gap: 4px 24px; margin: 0;
          padding: 12px 0; border-top: 1px solid var(--rule);
          border-bottom: 1px solid var(--rule); }
dl.meta dt, table, pre, .note, svg text {
  font-family: "JetBrains Mono", ui-monospace, Menlo, Consolas, monospace;
}
dl.meta dt { font-size: 12px; text-transform: uppercase; letter-spacing: 0.06em;
             color: var(--muted); padding-top: 2px; }
dl.meta dd { margin: 0; overflow-wrap: anywhere; }
.scroll { overflow-x: auto; }
table { border-collapse: collapse; font-size: 13px; width: 100%; }
th, td { padding: 6px 12px 6px 0; text-align: right; white-space: nowrap;
         border-bottom: 1px solid #ddd; }
th { border-bottom: 1px solid var(--rule); font-weight: 500; }
th:first-child, td:first-child { text-align: left; }
th.wrap, td.wrap { white-space: normal; text-align: left; }
td.base { font-weight: 700; outline: 1px solid var(--rule); outline-offset: -1px;
          padding-right: 6px; }
.note { font-size: 12px; color: var(--muted); margin: 8px 0 0; }
pre { font-size: 13px; padding: 16px; border: 1px solid var(--rule); overflow-x: auto;
      margin: 0; }
svg { display: block; margin: 16px 0 0; max-width: 100%; height: auto; }
a { color: inherit; }
@media print { body { padding: 0; } h2 { break-after: avoid; } }
"""


def _html_table(table: Table) -> str:
    e = html.escape
    wrap = table.text_columns - {0}
    out = [f"<h3>{e(table.title)}</h3>", '<div class="scroll"><table>', "<thead><tr>"]
    out.extend(
        f'<th class="wrap">{e(header)}</th>' if i in wrap else f"<th>{e(header)}</th>"
        for i, header in enumerate(table.headers)
    )
    out.append("</tr></thead><tbody>")
    for r, row in enumerate(table.rows):
        out.append("<tr>")
        for c, cell in enumerate(row):
            classes = []
            if c in wrap:
                classes.append("wrap")
            if table.highlight == (r, c):
                classes.append("base")
            attr = f' class="{" ".join(classes)}"' if classes else ""
            out.append(f"<td{attr}>{e(cell)}</td>")
        out.append("</tr>")
    out.append("</tbody></table></div>")
    if table.note:
        out.append(f'<p class="note">{e(table.note)}</p>')
    return "\n".join(out)


def _range_chart(ranges: tuple[ValueRange, ...], share_price: float) -> str:
    """Horizontal range bars per method with a vertical line at the input price."""
    if not ranges:
        return ""
    e = html.escape
    label_width, plot_width, row_height, top = 330, 560, 34, 34
    width = label_width + plot_width + 90
    height = top + row_height * len(ranges) + 30
    lows = [r.low for r in ranges] + [share_price]
    highs = [r.high for r in ranges] + [share_price]
    lo, hi = min(lows), max(highs)
    pad = (hi - lo) * 0.08 or max(abs(hi), 1.0) * 0.1
    lo, hi = lo - pad, hi + pad

    def x(value: float) -> float:
        return label_width + (value - lo) / (hi - lo) * plot_width

    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" '
        f'aria-label="Value per share by method">',
    ]
    for index, item in enumerate(ranges):
        y = top + row_height * index
        x_low, x_high = x(item.low), x(item.high)
        parts.append(f'<text x="0" y="{y + 16}" font-size="12" fill="#111">{e(item.label)}</text>')
        parts.append(
            f'<rect x="{x_low:.1f}" y="{y + 4}" width="{max(x_high - x_low, 1):.1f}" '
            f'height="16" fill="#fff" stroke="#111" stroke-width="1"/>'
        )
        parts.append(
            f'<line x1="{x(item.mid):.1f}" y1="{y + 4}" x2="{x(item.mid):.1f}" y2="{y + 20}" '
            f'stroke="#111" stroke-width="3"/>'
        )
        parts.append(
            f'<text x="{x_high + 8:.1f}" y="{y + 16}" font-size="11" fill="#555">'
            f"{e(fmt.per_share(item.low))} to {e(fmt.per_share(item.high))}</text>"
        )
    x_price = x(share_price)
    bottom = top + row_height * len(ranges)
    parts.append(
        f'<line x1="{x_price:.1f}" y1="{top - 8}" x2="{x_price:.1f}" y2="{bottom}" '
        f'stroke="#111" stroke-width="1" stroke-dasharray="4 3"/>'
    )
    parts.append(
        f'<text x="{x_price:.1f}" y="{top - 14}" font-size="11" text-anchor="middle" '
        f'fill="#111">input price {e(fmt.per_share(share_price))}</text>'
    )
    parts.append(
        f'<text x="{label_width}" y="{bottom + 20}" font-size="11" fill="#555">'
        "Box: low to high. Thick line: base case or peer median.</text>"
    )
    parts.append("</svg>")
    return "\n".join(parts)


def _linkify(text: str) -> str:
    """Escape ``text`` and turn a trailing https URL into a link."""
    marker = "https://"
    if marker not in text:
        return html.escape(text)
    head, _, tail = text.partition(marker)
    url = html.escape(marker + tail, quote=True)
    return f'{html.escape(head)}<a href="{url}">{url}</a>'


def render_html(report: Report) -> str:
    e = html.escape
    body = [f"<h1>{e(report.title)}</h1>", '<dl class="meta">']
    body.extend(f"<dt>{e(label)}</dt><dd>{_linkify(value)}</dd>" for label, value in report.meta)
    body.append("</dl>")
    for section in report.sections:
        body.append(f"<section><h2>{e(section.title)}</h2>")
        body.extend(f"<p>{e(paragraph)}</p>" for paragraph in section.paragraphs)
        if section.ranges:
            body.append(_range_chart(section.ranges, report.share_price))
        body.extend(_html_table(table) for table in section.tables)
        if section.preformatted:
            body.append(f"<pre>{e(section.preformatted)}</pre>")
        body.append("</section>")
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{e(report.title)}</title>\n<style>{CSS}</style>\n</head>\n"
        "<body>\n<main>\n" + "\n".join(body) + "\n</main>\n</body>\n</html>\n"
    )


def render(report: Report, output_format: str) -> str:
    if output_format == "html":
        return render_html(report)
    if output_format in {"md", "markdown"}:
        return render_markdown(report)
    raise ValueError(f"unknown report format: {output_format}")

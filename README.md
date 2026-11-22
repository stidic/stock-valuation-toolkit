# stock-valuation-toolkit

A free, open source Python tool that values a public company's stock from its SEC filings. It downloads the company's reported financials from EDGAR, the SEC's public filings database, and takes them all the way to a written valuation report:

- a downloader for the SEC's XBRL company facts API, the submissions API, and the ticker to CIK table, with on-disk caching and request pacing
- a normalization layer that maps XBRL tags to clean annual statements, with explicit and documented tag fallbacks
- an unlevered DCF with a CAPM-based WACC and two terminal value methods
- sensitivity tables (WACC against terminal growth, WACC against exit multiple)
- trading comps against a peer list (EV/Revenue, EV/EBITDA, P/E) with an implied value range
- an `stock-val` CLI that prints each step and writes a self-contained HTML or Markdown report

Financial data comes from EDGAR. Share prices, the risk-free rate, the equity risk premium, beta, cost of debt, terminal growth, and the exit multiple are inputs you supply. The tool does not fetch or assume market data.

## Install

Requires Python 3.11 or newer.

```
git clone https://github.com/stidic/stock-valuation-toolkit.git
cd stock-valuation-toolkit
python -m venv .venv && source .venv/bin/activate
pip install -e .
```

Optional extras: `pip install -e ".[yaml]"` to read YAML assumptions files, `pip install -e ".[dev]"` for the test and lint tools.

The only runtime dependency is `requests`.

## SEC User-Agent

The SEC requires automated clients to declare a User-Agent that identifies who is making the requests, and limits clients to 10 requests per second. See [Accessing EDGAR Data](https://www.sec.gov/os/accessing-edgar-data).

Set it once in your shell:

```
export EDGAR_USER_AGENT="Your Name your-contact-address"
```

or pass `--user-agent "..."` on any command. There is no built-in default. If neither is set, any command that needs the network stops with an error before sending a request.

The client paces itself at 8 requests per second, retries HTTP 429 and 5xx responses up to three times (honoring `Retry-After`), and caches every response as a JSON file under `.edgar_cache/` for 24 hours. Useful flags, accepted before or after the subcommand:

| Flag | Effect |
| --- | --- |
| `--cache-dir DIR` | where responses are stored (default `.edgar_cache`) |
| `--cache-ttl-hours N` | how long a cached response is reused (default 24) |
| `--refresh` | ignore the cache and fetch again |
| `--offline` | never use the network; read only from the cache directory |

## Try it offline

The repository ships fixture files for a fictional company, "Sample Co" (ticker `SAMPLECO`), and three fictional peers. They have the same JSON shape as real EDGAR responses but every number in them is made up. Because the fixture directory uses the same layout as the cache, it can stand in for EDGAR:

```
stock-val --offline --cache-dir tests/fixtures report SAMPLECO \
    --assumptions examples/assumptions.toml \
    --peers examples/peers.csv \
    --output sampleco.html
```

All example output below comes from these synthetic fixtures and the placeholder assumptions in `examples/`. None of it describes a real company or real market conditions.

## Usage

Every command takes a ticker or a CIK number. The commands below are shown without the two offline flags. To reproduce the output, add `--offline --cache-dir tests/fixtures`. To run against EDGAR, set `EDGAR_USER_AGENT` and use a real ticker.

### fetch

Downloads and caches the company facts and submissions documents, then prints what was found.

```
$ stock-val fetch SAMPLECO
Company                Sample Co (synthetic test fixture)
CIK                    9999999991
Tickers                SAMPLECO
Exchanges              none listed
Industry (SIC)         9995 Non-Operating Establishments (synthetic fixture)
Fiscal year end        12-31
US GAAP tags reported  22
Annual periods found   5 (FY2021 to FY2025)
Latest annual filing   10-K filed 2026-02-20
Filing URL             https://www.sec.gov/Archives/edgar/data/9999999991/999999999126000010/sampleco-20251231.htm
Cache directory        tests/fixtures
```

The fixture company's filing URL is built the same way as a real one but does not resolve, because the company does not exist.

### statements

Prints normalized annual statements. `--years N` sets how many fiscal years to show, `--format csv|json` gives machine-readable output in raw dollars, `--sources` adds the tag behind each line item, and `--as-reported` uses each period's originally filed value instead of the latest restatement.

```
$ stock-val statements SAMPLECO --years 3
Sample Co (synthetic test fixture)
Historical annual statements
Line item                                    FY2023      FY2024      FY2025
---------------------------------------  ----------  ----------  ----------
Period end                               2023-12-31  2024-12-31  2025-12-31
Revenue                                       968.0     1,050.0     1,150.0
Cost of revenue                               580.0       630.0       690.0
Gross profit                                  388.0       420.0       460.0
Operating income (EBIT)                       155.0       168.0       190.0
Depreciation and amortization                  39.0        42.0        46.0
EBITDA                                        194.0       210.0       236.0
Interest expense                               11.0        12.0        12.0
Pretax income                                 144.0       156.0       178.0
Income tax expense                             30.2        32.8        37.4
Net income                                    113.8       123.2       140.6
Weighted average diluted shares               100.0       100.0       100.0
Capital expenditures                           48.0        52.0        58.0
Cash and short-term investments               150.0       175.0       200.0
Accounts receivable                           121.0       131.0       144.0
Inventory                                      73.0        79.0        86.0
Total current assets                          368.0       410.0       456.0
Accounts payable                               85.0        92.0       101.0
Total current liabilities                     176.0       187.0       201.0
Operating net working capital                  52.0        58.0        65.0
Short-term debt                                10.0        10.0        10.0
Long-term debt                                190.0       190.0       190.0
Total debt                                    200.0       200.0       200.0
Shares outstanding (balance sheet date)       100.0       100.0       100.0
Effective tax rate                            21.0%       21.0%       21.0%
USD millions, except per-share amounts. Shares in millions.
```

### dcf

Runs the DCF. Assumptions come from a TOML or YAML file, from flags, or both (flags win).

```
$ stock-val dcf SAMPLECO --assumptions examples/assumptions.toml
...
Unlevered free cash flow projection
Line item                 FY2026E  FY2027E  FY2028E  FY2029E  FY2030E
------------------------  -------  -------  -------  -------  -------
Revenue                   1,253.5  1,353.8  1,448.5  1,535.5  1,612.2
Revenue growth               9.0%     8.0%     7.0%     6.0%     5.0%
EBIT                        202.8    219.0    234.3    248.4    260.8
Taxes on EBIT              (42.6)   (46.0)   (49.2)   (52.2)   (54.8)
NOPAT                       160.2    173.0    185.1    196.2    206.1
D&A                          50.3     54.3     58.1     61.6     64.6
Capex                      (62.5)   (67.5)   (72.2)   (76.5)   (80.4)
Change in NWC               (5.7)    (5.5)    (5.2)    (4.8)    (4.2)
Unlevered free cash flow    142.3    154.3    165.8    176.5    186.1
EBITDA                      253.1    273.3    292.4    310.0    325.5
Discount factor            0.9168   0.8406   0.7707   0.7066   0.6478
PV of UFCF                  130.4    129.7    127.8    124.7    120.6

Terminal value and equity bridge
Item                                            Gordon growth         Exit multiple
-------------------------------------  ----------------------  --------------------
Terminal value                                        2,903.1               2,929.2
PV of terminal value                                  1,880.8               1,897.7
PV of projected UFCF                                    633.2                 633.2
Enterprise value                                      2,513.9               2,530.8
Less: total debt                                      (200.0)               (200.0)
Plus: cash and short-term investments                   200.0                 200.0
Less: noncontrolling interest                             0.0                   0.0
Less: preferred equity                                    0.0                   0.0
Equity value                                          2,513.9               2,530.8
Shares outstanding                                      100.0                 100.0
Value per share                                         25.14                 25.31
Terminal value share of EV                              74.8%                 75.0%
Cross-check                            implies 8.9x EV/EBITDA  implies 2.56% growth
```

The full output also lists every assumption with its source and the WACC build. The flags are:

```
--assumptions FILE     TOML or YAML assumptions file
--price                current share price
--risk-free            risk-free rate, e.g. 0.04
--erp                  equity risk premium, e.g. 0.05
--beta                 equity beta
--cost-of-debt         pre-tax cost of debt, e.g. 0.055
--wacc                 set WACC directly and skip the CAPM build
--terminal-growth      terminal growth rate, e.g. 0.025
--exit-multiple        terminal EV/EBITDA multiple
--tax-rate             tax rate applied to EBIT
--shares               shares outstanding (raw count)
--mid-year             use the mid-year convention
```

### sensitivity

```
$ stock-val sensitivity SAMPLECO --assumptions examples/assumptions.toml
Sample Co (synthetic test fixture)
Value per share, Gordon growth: WACC vs terminal growth
WACC \ Terminal growth  1.50%  2.00%  2.50%  3.00%  3.50%
----------------------  -----  -----  -----  -----  -----
8.07%                   26.01  27.72  29.74  32.15  35.10
8.57%                   24.13  25.57  27.25  29.23  31.60
9.07%                   22.50  23.72  25.14  26.79  28.73
9.57%                   21.07  22.12  23.33  24.72  26.34
10.07%                  19.80  20.72  21.76  22.94  24.31

Value per share, exit multiple: WACC vs exit EV/EBITDA
WACC \ Exit EV/EBITDA   7.0x   8.0x   9.0x  10.0x  11.0x
---------------------  -----  -----  -----  -----  -----
8.07%                  21.96  24.17  26.38  28.59  30.79
8.57%                  21.52  23.68  25.84  27.99  30.15
9.07%                  21.09  23.20  25.31  27.42  29.53
9.57%                  20.67  22.73  24.79  26.86  28.92
10.07%                 20.26  22.28  24.29  26.31  28.32
```

Grids are centered on the base case with steps of 0.5 points of WACC, 0.5 points of terminal growth, and 1.0x of exit multiple. A cell is `n/a` where WACC is at or below terminal growth.

### comps

Peers and their share prices come from a CSV file (`ticker,price` with an optional `shares` column) or from repeated `--peer TICKER=PRICE` flags. The target's price comes from `--price` or the assumptions file.

```
$ stock-val comps SAMPLECO --price 22 --peers examples/peers.csv
Sample Co (synthetic test fixture)
Peer trading multiples
Ticker     Fiscal year  Price  Market cap       EV  Revenue  EBITDA  Net income  EV/Revenue  EV/EBITDA    P/E
---------  -----------  -----  ----------  -------  -------  ------  ----------  ----------  ---------  -----
PEERONE         FY2025  30.00     4,500.0  4,650.0  2,000.0   370.0       210.0       2.33x      12.6x  21.4x
PEERTWO         FY2025  22.00       880.0    920.0    600.0    95.0        45.0       1.53x       9.7x  19.6x
PEERTHREE       FY2025  18.00     1,440.0  1,925.0  1,500.0   210.0      (20.0)       1.28x       9.2x    n/a
SAMPLECO        FY2025  22.00     2,200.0  2,200.0  1,150.0   236.0       140.6       1.91x       9.3x  15.6x
Last row is the target at its input price. USD millions, except per-share amounts. Shares in millions.

Peer multiple summary
Multiple      Peers     Low  Median    Mean    High
------------  -----  ------  ------  ------  ------
EV / Revenue      3   1.28x   1.53x   1.71x   2.33x
EV / EBITDA       3   9.17x   9.68x  10.47x  12.57x
P / E             2  19.56x  20.49x  20.49x  21.43x

Implied value per share from peer multiples
Multiple      Target metric    Low  Median   High
------------  -------------  -----  ------  -----
EV / Revenue        1,150.0  14.76   17.63  26.74
EV / EBITDA           236.0  21.63   22.85  29.66
P / E                 140.6  27.50   28.82  30.13
Low and high apply the peer minimum and maximum multiple.
```

### report

Writes one file with the summary, a value range chart, historical statements, assumptions and their sources, the WACC build, the projection, both terminal values, both sensitivity tables, comps (when peers are given), and the tag behind every line item. The format follows the output extension (`.html` or `.md`) or `--format`. Without `--output` the report goes to stdout.

```
stock-val report SAMPLECO --assumptions examples/assumptions.toml --peers examples/peers.csv -o sampleco.html
```

The HTML file has inline CSS and an inline SVG chart. It loads nothing from the network and contains no script.

### tags

`stock-val tags` prints the full tag mapping and the resolution rule for every line item.

## Assumptions file

```toml
[market]
share_price = 22.00
risk_free_rate = 0.04
equity_risk_premium = 0.05
beta = 1.10
pre_tax_cost_of_debt = 0.055

[terminal]
growth = 0.025
exit_multiple = 9.0

[operating]                      # optional
projection_years = 5
revenue_growth = [0.09, 0.08, 0.07, 0.06, 0.05]
# ebit_margin, tax_rate, da_pct_revenue, capex_pct_revenue, nwc_pct_revenue

[model]                          # optional
mid_year = false
# wacc = 0.09

# [balance]                      # optional overrides, in raw units
# shares_outstanding, total_debt, cash_and_investments,
# noncontrolling_interest, preferred_equity
```

The numbers above are placeholders for the synthetic fixture, not recommendations.

- `[market]` and `[terminal]` are required and are never defaulted. If `model.wacc` is set, only `share_price` is needed from `[market]`.
- `[operating]` values that are left out are derived from the last three fiscal years: EBIT margin, D&A, capex, and net working capital as average percentages of revenue; the tax rate as the average effective rate; revenue growth as the three-year CAGR, stepped down linearly toward terminal growth.
- A single number applies to every projection year. A list gives one value per year.
- `[balance]` values that are left out come from the latest fiscal year. Shares default to the cover page count of the most recent filing.
- Unknown tables or keys are an error, so a typo is not silently ignored.

Every resolved assumption is printed with its source ("assumptions input", or the calculation and years it was derived from).

## Methodology

### Free cash flow

For each projection year `t = 1..N`, starting from the latest fiscal year's revenue:

```
Revenue_t = Revenue_(t-1) x (1 + g_t)
EBIT_t    = Revenue_t x EBIT margin_t
NOPAT_t   = EBIT_t x (1 - tax rate)
D&A_t     = Revenue_t x D&A %
Capex_t   = Revenue_t x capex %
dNWC_t    = NWC % x (Revenue_t - Revenue_(t-1))
UFCF_t    = NOPAT_t + D&A_t - Capex_t - dNWC_t
```

Taxes on EBIT are floored at zero in a loss year. No loss carryforward is modeled.

### Discount rate

```
Cost of equity         Ke   = Rf + beta x ERP
After-tax cost of debt      = Kd x (1 - tax rate)
WACC                        = E/(D+E) x Ke + D/(D+E) x Kd x (1 - tax rate)
```

`E` is share price times shares outstanding. `D` is total debt from the balance sheet, used as a stand-in for the market value of debt.

### Discounting and terminal value

```
PV(UFCF_t)           = UFCF_t / (1 + WACC)^t
TV, Gordon growth    = UFCF_N x (1 + g) / (WACC - g)
TV, exit multiple    = EBITDA_N x multiple
Enterprise value     = sum of PV(UFCF_t) + TV / (1 + WACC)^N
```

With `mid_year = true`, cash flows are discounted at `t - 0.5`. The Gordon growth terminal value is then discounted from `N - 0.5` (it capitalizes cash flows that also arrive mid-year) and the exit multiple terminal value from `N`.

Each method reports a cross-check against the other: the EV/EBITDA multiple implied by the Gordon growth value, and the perpetual growth rate implied by the exit multiple value, `g = (TV x WACC - UFCF_N) / (TV + UFCF_N)`.

### Equity bridge

```
Equity value    = Enterprise value - total debt + cash and short-term investments
                  - noncontrolling interest - preferred equity
Value per share = Equity value / shares outstanding
```

### Comps

```
Market cap       = price x shares outstanding
Enterprise value = market cap + total debt - cash and short-term investments
                   + noncontrolling interest + preferred equity
EV/Revenue       = EV / revenue
EV/EBITDA        = EV / (operating income + D&A)
P/E              = market cap / net income
```

All metrics are for the latest fiscal year. A multiple is dropped for a peer when its denominator is zero or negative. The implied range applies the peer minimum, median, and maximum of each multiple to the target's own metric, then walks from enterprise value to value per share through the same bridge (P/E goes straight to equity).

## XBRL tag mapping

The company facts API returns every fact a filer has tagged, keyed by taxonomy and tag. Turning that into statements takes two steps.

### Picking annual values

- Only facts from annual forms are used: 10-K, 20-F, 40-F, and their amendments.
- Flow items (income statement, cash flow) must cover 340 to 380 days. That admits 52 and 53 week years and rejects quarters, year-to-date periods, and transition periods.
- Periods are identified by their `start` and `end` dates. The `fy` and `fp` fields in the API describe the filing a fact appeared in, not the period it covers, so prior-year comparatives carry the later filing's `fy`. Those fields are ignored.
- A period usually appears in several filings. The most recently filed value is used, so restatements replace original figures. `statements --as-reported` keeps the first filed value instead.
- The set of fiscal years is the set of annual period end dates found for revenue (falling back to net income, then operating income). Balance sheet items are matched to those dates exactly.
- A fiscal year is labeled by the calendar year its period ends in. Periods ending in the first seven days of January are labeled with the prior year, which keeps 52/53 week calendars from producing two years with the same label. The period end date is always shown next to the label.

### Mapping tags to line items

Each concept has a list of accepted tags in priority order. The list is resolved separately for each fiscal year, so a history that spans a tag change is stitched together. The lists live in `src/stock_valuation/tags.py` and the derivation rules in `normalize.py`. All tags are `us-gaap` unless noted.

| Line item | Resolution order |
| --- | --- |
| Revenue | `Revenues`, `RevenueFromContractWithCustomerExcludingAssessedTax`, `RevenueFromContractWithCustomerIncludingAssessedTax`, `SalesRevenueNet`, `SalesRevenueGoodsNet`, `SalesRevenueServicesNet` |
| Cost of revenue | `CostOfRevenue`, `CostOfGoodsAndServicesSold`, `CostOfGoodsSold`, `CostOfServices` |
| Gross profit | `GrossProfit`; else revenue less cost of revenue |
| Operating income | `OperatingIncomeLoss`; else gross profit less `OperatingExpenses`; else revenue less `CostsAndExpenses` |
| D&A | `DepreciationDepletionAndAmortization`, `DepreciationAmortizationAndAccretionNet`, `DepreciationAndAmortization`; else `Depreciation` + `AmortizationOfIntangibleAssets`; else `Depreciation` |
| EBITDA | operating income + D&A |
| Interest expense | `InterestExpense`, `InterestExpenseNonoperating`, `InterestExpenseDebt`, `InterestAndDebtExpense` |
| Pretax income | `IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest`, `IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments` |
| Income tax expense | `IncomeTaxExpenseBenefit` |
| Net income | `NetIncomeLoss`, `ProfitLoss`, `NetIncomeLossAvailableToCommonStockholdersBasic` |
| Diluted shares | `WeightedAverageNumberOfDilutedSharesOutstanding`, `WeightedAverageNumberOfSharesOutstandingBasic` |
| Capex | `PaymentsToAcquirePropertyPlantAndEquipment`, `PaymentsToAcquireProductiveAssets`, `PaymentsToAcquireOtherPropertyPlantAndEquipment` |
| Cash and short-term investments | `CashCashEquivalentsAndShortTermInvestments`; else cash (`CashAndCashEquivalentsAtCarryingValue`, `CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents`, `Cash`) plus short-term investments (`ShortTermInvestments`, `MarketableSecuritiesCurrent`, `AvailableForSaleSecuritiesDebtSecuritiesCurrent`); else cash alone |
| Accounts receivable | `AccountsReceivableNetCurrent`, `ReceivablesNetCurrent` |
| Inventory | `InventoryNet` |
| Accounts payable | `AccountsPayableCurrent`, `AccountsPayableTradeCurrent`, `AccountsPayableAndAccruedLiabilitiesCurrent` |
| Current assets, current liabilities | `AssetsCurrent`, `LiabilitiesCurrent` |
| Net working capital | (current assets less cash and short-term investments) less (current liabilities less short-term debt); else receivables + inventory less payables |
| Short-term debt | `DebtCurrent`; else current maturities (`LongTermDebtCurrent`, `LongTermDebtAndCapitalLeaseObligationsCurrent`) plus short-term borrowings (`ShortTermBorrowings`, `CommercialPaper`), whichever exist |
| Long-term debt | `LongTermDebtNoncurrent`, `LongTermDebtAndCapitalLeaseObligations`, `LongTermNotesPayable`; else `LongTermDebt` less current maturities |
| Total debt | `DebtLongtermAndShorttermCombinedAmount`; else short-term debt + long-term debt |
| Noncontrolling interest | `MinorityInterest` |
| Preferred equity | `PreferredStockValue` |
| Shares outstanding | `dei:EntityCommonStockSharesOutstanding` from the most recent filing's cover page; else `CommonStockSharesOutstanding`; else weighted average diluted shares |

Every value carries its source, either the tag it came from or the arithmetic used to derive it. `statements --sources` and the report's data sources table show it, so a wrong mapping is visible rather than hidden.

### Known gaps

- Banks, insurers, and REITs. Their statements do not have operating income, capex, or working capital in the sense used here, and a free cash flow DCF is the wrong model for them anyway.
- IFRS filers and non-USD reporters. Only `us-gaap` facts in USD are read. Most foreign private issuers filing 20-F under IFRS will produce a "no annual US GAAP facts" error.
- Company-specific extension tags. The company facts API only carries standard taxonomy tags. A filer that reports a key line with its own custom tag will show that item as missing.
- Dimensional facts. Values that are only reported by segment or by share class are not in the API as entity totals. Companies with more than one share class often have a missing or partial cover page share count; set `balance.shares_outstanding` yourself.
- Revenue when a filer reports both `Revenues` and a contract revenue tag for the same year. `Revenues` wins. That is correct when it is the total, but a few filers use it for a component.
- Operating income fallbacks. `CostsAndExpenses` can include interest or other non-operating costs at some filers, so the third fallback is an approximation. The source column shows when it was used.
- Debt. Operating lease liabilities are excluded. Finance leases are included only when the filer's debt tag bundles them. Filers that tag debt only with instrument-specific tags (for example `SeniorNotes` or `ConvertibleNotesPayable`) will show debt as missing. When both `ShortTermBorrowings` and `CommercialPaper` are reported, only the first is counted, to avoid double counting.
- Cash. Long-term marketable securities are not counted, which understates liquidity for companies that hold large long-dated portfolios. When the only cash tag includes restricted cash, restricted cash is included.
- Capex is purchases of property and equipment only. Capitalized software and acquisitions are not included.
- Fiscal year changes. A transition period shorter than 340 days is dropped, leaving a gap.

When a required line item is missing the CLI prints a warning, and the matching assumption has to be supplied by hand.

## Limitations

- The model is deliberately simple: constant ratios to revenue, one tax rate, no separate treatment of stock-based compensation, leases, or loss carryforwards.
- The valuation date is the last fiscal year end. There is no stub period and no adjustment for cash flows since that date.
- Comps use the latest fiscal year, not trailing twelve months, and peers with different fiscal year ends are not calendarized.
- Share counts are basic counts from filings. Options, RSUs, and convertibles are not added through the treasury stock method.
- Book debt stands in for market debt in both WACC weights and the equity bridge.
- Operating defaults derived from three years of history are a starting point. A cyclical peak or trough in those years flows straight into the projection unless you override it.
- Market inputs are whatever you type in. The tool does not check them against any source.
- XBRL data contains filer errors. Check surprising numbers against the filing itself; `fetch` prints the URL of the latest annual filing.

This project is for education and research. It is not investment advice.

## Development

```
pip install -e ".[dev]"
pytest
ruff check .
ruff format --check .
```

The test suite runs offline. DCF, WACC, terminal value, sensitivity, and comps results are checked against cases worked by hand in the test files. The SEC downloader is tested against mocked HTTP responses, and the CLI is run end to end on the synthetic fixtures. The tests never call the live SEC API.

The fixtures in `tests/fixtures/` are generated by `tests/fixtures/build_fixtures.py`. To change them, edit the script and run it; a test fails if the checked-in JSON and the script disagree.

### Layout

```
src/stock_valuation/
    client.py        EDGAR HTTP client, ticker lookup
    cache.py         on-disk JSON cache
    ratelimit.py     request pacing
    filings.py       entity metadata and filing links from the submissions document
    tags.py          XBRL tag mapping (data only)
    normalize.py     company facts to annual statements
    assumptions.py   assumptions file loading, validation, defaults from history
    wacc.py          CAPM and WACC
    dcf.py           projection, terminal values, equity bridge
    sensitivity.py   two-way tables
    comps.py         peer multiples and implied range
    valuation.py     ties the steps together
    tables.py        display tables shared by the CLI and the report
    report.py        Markdown and HTML rendering
    cli.py           the stock-val command
tests/               pytest suite and synthetic fixtures
examples/            example assumptions (TOML, YAML) and peer list
```

## License

MIT. See [LICENSE](LICENSE).

# ofxstatement-fidelity

A plugin for [ofxstatement](https://github.com/kedder/ofxstatement) that processes **Fidelity Investments** CSV files ("Activity & Orders") and converts them to OFX format. This allows you to import your Fidelity investment history into personal accounting software like **GnuCash**, **HomeBank**, or **MoneyWiz**.

## Features

- **Robust Parsing:** Handles standard Fidelity CSV exports, including US-style number formatting (e.g., `"1,234.56"`), Excel BOMs, and various date formats.
- **Stable IDs:** Uses a versioned SHA-256 fingerprint of the account, currency, and normalized transaction content. IDs survive row reordering, overlapping exports, and numeric formatting changes. Running cash balances are excluded.
- **Cash sanity checks:** Compares reported running balances with converted cash flows, allowing configurable rounding tolerance and reporting ambiguous intervals separately.
- **Smart Mapping:** Supports a wide range of transaction types:
  - **Buys/Sells:** Stocks, ETFs, Mutual Funds, and recognized Treasury bills/notes with the updated patched core.
  - **Income:** Dividends (Cash or Reinvested), Interest.
  - **Transfers:** EFT, Direct Deposit, Direct Debit.
  - **Fees:** Combined commission/fee columns and foreign-tax cash transactions.

Trade commissions and fees are combined into OFX `FEES` on both core versions. For ordinary stock trades the CSV net amount is preserved as `TOTAL`; costs are not subtracted a second time. Treasury accrued interest is separated as described below. Separate commission reporting is not available through this compatibility mapping.

Standalone `FEE CHARGED` entries (including ADR fees) and `ADVISORY FEE`
entries in cash or margin accounts are exported as cash transactions (`INVBANKTRAN` with `TRNTYPE=FEE` on a
supporting core, or `DEBIT` with production 0.9.3's narrower validation). The
CSV amount is preserved once; the row does not buy or sell security units or
add a second trade fee. `ADJUST FEE CHARGED` retains its cash-credit mapping.

`MARGIN INTEREST` entries are cash-interest transactions (`INVBANKTRAN` with
`TRNTYPE=INT`) on both core versions. The signed CSV amount is preserved, and
`Run Date` remains the posting date; an `as of` date stays in the memo.

`CHECK RECEIVED` entries, including `as of` variants, preserve their signed
amount: positive receipts use `CREDIT`, and negative cash outflows use `DEBIT`.
The posting date remains `Run Date`. A negative entry is retained as a separate
transaction; the converter does not infer which earlier deposit to correct or
why it was reversed.

Retirement-account `STATE TAX W/H`, `FED TAX W/H`, and
`NORMAL DISTR PARTIAL` entries are separate cash debits (`INVBANKTRAN/DEBIT`)
on both core versions. Each row retains its signed CSV amount, posting date,
and original action memo. Withholding is not added to the distribution again;
no gross withdrawal, destination account, or RMD classification is inferred.

For ordinary stock buys/sells with a blank Symbol, a CUSIP-form identifier in
the action's final `(identifier) (Cash)` or `(identifier) (Margin)` suffix is used
as the original security's OFX `CUSIP` identifier. These rows require the
patched core's explicit identifier-type support; production 0.9.3 receives a
clear compatibility error. A CUSIP alone does not make the security a debt
instrument. Existing nonblank symbols keep their ticker-based identity.

An `EXCHANGED FOR CUSIP ...` description refers to a replacement security and
is never used to relabel an earlier purchase or sale. The trade's quantity,
price, net cash amount, memo, and source-based ID remain unchanged. If GnuCash
asks you to select an account or commodity for the recovered CUSIP, match the
**original holding**, not the replacement involved in the later merger.
The converter does not merge ticker and CUSIP identities across unrelated rows.

Non-Treasury `INTEREST ...` entries, including corporate-note coupons, use
signed cash interest (`INVBANKTRAN/INT`). The CSV amount is preserved once and
`Run Date` is the posting date; an `as of` date remains in the memo. Zero
quantity and blank price are valid for these cash payments.

Each such row warns by CSV line number and carries the searchable transaction
memo **`FIDELITY_REVIEW INTEREST`**: “Cash interest imported; review interest
income account for this security.” The memo retains the source security
reference, action, description, commission, fees, and accrued-interest fields.
Select the appropriate interest income account during GnuCash import and review
the transaction's description/memo afterward. This is the actual cash payment,
not an additional zero-value reminder. Long source descriptions may be truncated
by libofx, so the instruction and security reference come first.

The converter does not invent the par value required by OFX
[debt security metadata](https://financialdataexchange.org/wp-content/uploads/2025/12/OFX-Banking-Specification-v2.3.pdf)
or mislabel the bond as a stock. No share movement or bond-security linkage is
generated for this fallback. Recognized Treasury interest keeps its existing
`INCOME/INTEREST` conversion, and `INTEREST EARNED` and `MARGIN INTEREST` retain
their existing mappings. This cash-interest mapping is accepted by both the
patched core and production 0.9.3.

Both the full brokerage header and this shorter account format are supported:

```csv
Run Date,Action,Symbol,Description,Type,Price ($),Quantity,Fees ($),Amount ($),Settlement Date
```

`Commission`, `Accrued Interest`, and `Cash Balance` columns may be omitted.
Fields are matched by name, including reordered columns and headers with or
without the ` ($)` suffix. Omitted fields normalize to blank; supplied fees and
net cash amounts are retained. Equivalent omitted/blank numeric fields keep
the same stable transaction IDs. Missing cash balances are reported as
unverified, including in strict balance-check mode.

Missing required columns, duplicate or unknown column names, and records whose
width differs from the header still cause errors. Treasury-note purchases,
sales, and redemptions require an `Accrued Interest` column so that principal
and accrued interest are not silently conflated. Use the full export format
for those trades; a present but blank accrued-interest cell retains its
existing meaning of no reported accrued interest.

Fidelity Crypto actions in the form `0.12345678 BTC deposited` with
`Type=Deposit` produce a zero-value reminder marked
**`FIDELITY_REVIEW CRYPTO_DEPOSIT`**, with a warning identifying the CSV line.
This also accepts the shorter 10-column header and blank Price, Quantity, and
Amount cells. The positive crypto quantity comes from the action; a supplied
Symbol or Quantity column must agree with it.

**Enter the actual crypto deposit manually in GnuCash.** The imported
transaction memo says “source/basis unspecified; cash/crypto holdings unchanged”
and preserves the exact quantity, including eight decimal places, symbol,
original action, description, and source price/fee fields. No source, purchase
cost, zero basis, income, or cash movement is inferred. Any CSV Amount is retained
as reference information rather than booked as cash. Balance checks mark these
reminder intervals as unverified.

This uses the same review-note workaround as mergers because GnuCash 5.14
rejects standard share-only OFX transfers lacking a monetary amount. It requires
the patched core's zero-value bank-entry support and cash-only writer fixes;
production 0.9.3 receives an explicit compatibility error. Only the confirmed
quantity/symbol/deposited action format is added here; other crypto-specific
action formats have not been added.

Standard single-field Fidelity disclaimer lines are ignored. Once the
disclaimer beginning “The data and information in this spreadsheet is provided
to you solely…” is encountered after a valid header, a single-field dotted
numeric reference such as `1234567.1.0` is also recognized as footer metadata.
This supports the Fidelity Crypto footer, including its quoted disclosure
lines and download timestamp. Parsing continues through the file: malformed
CSV, incorrect multi-field record widths, and date-like single-field lines
remain errors, and later transaction rows are processed. A new header or data
record resets the footer context.

### NetBenefits employer retirement plans

The plugin also detects this five-column format (column order may vary):

```csv
Date,Investment,Transaction Type,Shares/Unit,Amount ($)
```

A [fully synthetic NetBenefits example](tests/fixtures/netbenefits/History_for_Account_SYNTHETIC_NETBENEFITS.csv)
covers all four confirmed types, including both exchange legs and eight-decimal
units. Every fund name, date, quantity, amount, and account identifier is
invented; only the header, action labels, and confirmed sign/zero conventions
come from the format discussed here.

This requires **both updated forks**, with the core through `7dbbfd4`. Earlier
cores, including production 0.9.3, receive an explicit compatibility error.
Existing brokerage and crypto schemas retain their existing behavior.

Use a stable account identifier for the plan. The usual
`History_for_Account_<identifier>.csv` filename works; otherwise configure a
separate section with a stable label (an account number is not necessary):

```ini
[employer403b]
plugin = fidelity
account = employer403b
```

Then run `ofxstatement convert -t employer403b transactions.csv plan.ofx`.
Process one plan per file; mixed schemas and additional NetBenefits sections
are rejected. Known `Plan name:` and `Date Range` preambles are accepted without
using an employer name or date range as the account identity.

The confirmed mappings use shares and amounts with matching signs:

| Transaction Type | Result |
| --- | --- |
| Contributions, positive shares and amount | Fund purchase plus an equal contribution cash credit; net cash zero. |
| ADMINISTRATIVE FEES, negative shares and amount | Fund-unit redemption plus a separate cash fee debit; net cash zero. |
| Dividend, positive shares and amount | Dividend income plus a fund purchase of the reported units; net cash zero. |
| Exchanges, positive or negative shares and amount | Fund purchase or sale in the supplied direction. No missing balancing leg is invented. |
| Realized Gain/Loss, zero shares | Zero-value `FIDELITY_REVIEW NETBENEFITS_GAIN_LOSS` reminder; source amount retained as reference only. |

Dividend rows with positive units are treated as reinvested dividends:
`INCOME/DIV` records the income and `BUYOTHER` records the purchase using the
same amount and fund identifier. The dividend is not classified as a
contribution. The [synthetic dividend example](tests/fixtures/netbenefits/History_for_Account_SYNTHETIC_NETBENEFITS_DIVIDENDS.csv)
covers multiple payments and fractional units; its names, dates, shares, and
amounts are invented. Zero-unit or negative dividend rows require separately
confirmed conventions and currently stop conversion.

Contributions generate a `FIDELITY_REVIEW CONTRIBUTION_SOURCE` memo and warning:
select the actual funding account when importing into GnuCash. The CSV does not
identify employee versus employer amounts, so that split is not invented.
For zero-unit gain/loss reminders, review the plan statement and make any needed
adjustment manually; no cash income, units, or price update is inferred.
Exchange legs are checked by date. Legs that do not offset within the configured
tolerance receive `FIDELITY_REVIEW NETBENEFITS_EXCHANGE` memos and a warning;
verify export completeness and any residual cash.

Plan fund names are retained for GnuCash selection. Stable account-scoped
`OTHER` identifiers are generated from those names; public tickers and asset
classes are not guessed. Match them to the appropriate existing fund commodities
and accounts during import. Generated OFX preserves fractional units up to
18 decimal places. GnuCash rounds units to the selected commodity's Smallest
Fraction, so set that fraction to support the CSV's precision when matching or
creating funds (for example, 1/100000000 for eight decimal places).
The effective unit price is derived from amount/units and uses the core's
existing price formatting; dollar totals retain source cent precision.
Unsupported precision and unconfirmed sign/unit combinations stop conversion.

Transaction IDs derive from the normalized source record and each generated
leg's role, so they survive reordering, overlapping exports, and equivalent
numeric formatting. Renaming a fund or changing the configured account changes
its identity. Contributions, reinvested dividends, and fees each generate
**two OFX entries**. Exchange and gain/loss rows generate one. The conversion log reports both source
and output counts. No cash-balance verification is claimed because this format
contains no running cash balance.

## Installation

The plugin requires Python 3.10 or newer. Builds use the pinned, hash-verified setuptools release in `requirements/build.txt`.

### For Users
For production `ofxstatement` 0.9.3, use an isolated environment and the reviewed runtime lock:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements/build.txt -r requirements/production.txt
python -m pip install --no-build-isolation --no-deps .

```

### For Developers

To use this plugin with the patched sibling core repository, install the core first and preserve that choice when installing the plugin:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ../ofxstatement
python -m pip install --require-hashes -r requirements/build.txt
python -m pip install --no-build-isolation --no-deps -e .
python -m pip install pytest black mypy build

```

The patched core requires Python 3.11 or newer. Do not apply `requirements/production.txt` to that environment: its explicit 0.9.3 pin would replace the patched core. The plugin metadata accepts compatible 0.9.x core releases; the exact runtime lock is an explicit production installation choice. Build-time and development tools are separate from runtime dependencies.

Review versions, release hashes, and advisory results when updating `requirements/production.txt`; hashes identify approved artifacts and do not establish that a package is trustworthy. CI uses the production lock, immutable action revisions, and read-only repository permissions.

CI builds a wheel and tests its installer metadata on Python 3.10–3.14. To include these distribution tests locally, build a wheel and set `FIDELITY_DIST` to its output directory when running pytest. The tests use pip's offline wheel selection to verify rejection of Python 3.9 and acceptance of Python 3.10 without installing anything.

### Native importer checks

The patched-core CI job also checks all nine reviewed synthetic CSV fixtures
with libofx's `ofxdump`, the parser library used by GnuCash. These integration
tests require the patched core through `7dbbfd4`: correct element order,
security transactions before cash movements, omission of incomplete investment
balances, named OTHER investments, and optional fractional-unit precision. They check parser errors, transaction counts, unchanged
IDs, and resolved security metadata. Production 0.9.3 retains its existing
writer behavior; it does not contain these core fixes.

To run the native checks locally with the patched core and libofx installed:

```bash
FIDELITY_OFXDUMP=ofxdump python -m pytest tests/test_libofx.py
```

These checks do not exercise GnuCash's account selection or duplicate matcher.
If GnuCash displays fewer entries than expected, use the conversion log's
`invest-lines` count; the balance check's verified intervals count is different.
After updating the core, regenerate the OFX from the original CSV. Test it in
a temporary, unsaved GnuCash book to distinguish format problems from existing
account mappings and duplicate history. Record the GnuCash version and the
number of displayed entries. Keep transaction IDs unchanged while diagnosing
imports into an existing book.

For a local structural summary of an OFX generated by this converter:

```bash
python tools/inspect_ofx.py /path/to/history.ofx
```

By default this uses only the Python standard library and prints transaction/security
counts, missing or duplicate ID counts, unresolved security references,
security entries appearing after cash entries, and transaction counts per
month in date order. The month-count list omits the dates themselves. It never
prints file paths, account numbers, transaction IDs, security IDs, amounts,
dates or descriptions. It accepts the converter's fully closed XML body;
general bank OFX files with unclosed SGML tags are outside its scope. This is
a structural diagnostic, not a full OFX validator or a GnuCash import test.

To compare the XML counts with the native parser's counts, install libofx's
`ofxdump` (on macOS, `brew install libofx`), then run:

```bash
python tools/inspect_ofx.py /path/to/history.ofx --ofxdump ofxdump
```

The additional `libofx` object reports callback counts, recognized transaction
types, missing amount/account/ID fields, duplicate IDs, unresolved securities,
and parser error/warning counts. The helper captures the native output and
never prints its financial contents or raw error text. A native parsing error
is reported in `libofx.exit_code`; the helper still prints the JSON report.
If the native parser cannot start or exceeds 30 seconds, the helper prints a
generic error instead. This parser installation is separate from any copy
bundled with GnuCash, so successful native parsing does not establish that
GnuCash's account mapping or matching stages accept every transaction.

If native parsing sees every transaction but GnuCash still omits entries,
capture one import with GnuCash's own debug logging. Fully quit GnuCash first.
On a standard macOS installation, start it from Terminal as follows (adjust the
application path if it is installed elsewhere):

```bash
gnc_trace_dir="$(mktemp -d "${TMPDIR:-/tmp}/gnucash-import.XXXXXX")"
/Applications/Gnucash.app/Contents/MacOS/Gnucash \
  --nofile --log gnc.import=debug --logto stderr \
  > "$gnc_trace_dir/import.log" 2>&1
```

Create a temporary, unsaved book, import the affected OFX once, complete the
account/security selection dialogs, then quit GnuCash without saving that
book. In the same Terminal, summarize the trace:

```bash
python tools/inspect_gnucash_log.py "$gnc_trace_dir/import.log"
```

The temporary directory is private to your user. The raw trace can contain
financial information: keep it local and share only the helper's JSON counts.
The helper recognizes the GnuCash 5.14 importer messages for transactions sent
to its matcher, duplicate rejection, amount/account/security rejection, and
transactions deferred to another matching batch. Counts represent logged
events across the capture, not necessarily distinct transactions. Unknown
messages are never printed; all-zero results can mean the logging domain or
format was not recognized. See [GnuCash's logging documentation](https://wiki.gnucash.org/wiki/Logging)
for the command-line options and application path.

## Configuration

After installation, configure `ofxstatement` to use this plugin. Add the following section to your configuration file (usually located at `~/.config/ofxstatement/config.ini`):

```ini
[fidelity]
plugin = fidelity
currency = USD
account = fidelity
id_strategy = stable
balance_check = warn
balance_tolerance = 0.01

```

### Migrating existing imports

Stable IDs replace the old `YYYYMMDD-N` IDs. Reimporting dates previously imported with the old IDs can create duplicates in your accounting software. Back up your ledger and use a clean date boundary when switching. To retain the previous IDs for an existing ledger, set `id_strategy = legacy` in its configuration section; legacy IDs remain dependent on the contents and order of each export.

Without bank-issued transaction identifiers, truly identical same-day transactions cannot be distinguished across partial exports. The converter preserves their multiplicity using occurrence suffixes, but importing a subset of otherwise identical transactions can still be ambiguous. Changes to transaction content or settlement dates also change the fingerprint.

### Cash balance sanity checks

`balance_check = warn` is the default: reliable differences larger than `balance_tolerance` produce a warning and conversion continues. Use `balance_check = strict` to stop conversion on those mismatches, or `balance_check = off` to disable reconciliation. This plugin setting is independent of the core's `convert --strict` option. The tolerance is an absolute amount in the configured currency, defaulting to `0.01`; zero requires an exact match. Only finite, nonnegative tolerances are accepted. Ordinary numeric-field validation remains active in every mode.

For each verifiable interval, the check compares the change in reported `Cash Balance` against the intervening converted cash flows. It uses Decimal arithmetic and the writer's two-decimal cash precision. Treasury purchases use `TOTAL - ACCRDINT`, sales/redemptions use `TOTAL + ACCRDINT`, and ordinary transactions use their net amount without subtracting fees twice. Signed negative balances and transitions into or out of a debit are preserved. The check is diagnostic: exported transactions, amounts, balances, and IDs stay unchanged.

The first reported balance is an anchor; without an opening balance, its transaction cannot be corroborated. Blank/`--`/`n/a`/`unavailable` balance cells can be bridged when all intervening cash flows are known. `Processing`, `Pending`, and `Unsettled` balance markers break the check until another numeric anchor is available; their transaction rows are retained. Security-transfer values are not assumed to be cash movements.

Both oldest-first and newest-first date order are recognized. Fidelity's newest-first convention is used for same-day ties. Mismatches involving uncertain same-day order, reversed settlement order, or margin funding are reported as **unverified**, rather than reliable cash mismatches. Unordered dates are also unverified. A matching signed margin balance can be checked normally, but a separate margin debit/credit cannot be reconstructed from core cash alone ([Fidelity balance definitions](https://www.fidelity.com/products/stocksbonds/content/margin-details.shtml)). Missing or filtered activity can also explain warnings.

The log summary distinguishes verified intervals, tolerated rounding differences, mismatches, and unverified intervals with reasons. Strict mode rejects reliable mismatches; it does not promise complete coverage of unverified activity. Discrepancies identify CSV line numbers without printing transaction descriptions, amounts, or balances. Parser callers can inspect the same nonfinancial diagnostics through `parser.balance_report` (`None` when disabled). Reported cash is not inferred to be spendable cash or exported as a new OFX balance.

## Usage

### 1. Download CSV from Fidelity

1. Log in to [Fidelity.com](https://www.fidelity.com).
2. Navigate to **Accounts & Trade** > **Portfolio**.
3. Select the specific account you want to export.
4. Click on the **Activity & Orders** tab.
5. Select the **Time Period** (e.g., "Past 90 days" or "Custom").
6. Click the **Download** link (usually at the top right of the transaction list).
7. Save the file (e.g., `History_for_Account_123456789.csv`).

### 2. Convert to OFX

Run the `ofxstatement` tool:

```bash
ofxstatement convert -t fidelity History_for_Account_123456789.csv history.ofx

```

### 3. Import

Import the resulting `history.ofx` file into GnuCash or your preferred finance software.

## Known Limitations

### Stock distributions, transfers, and splits

Stock distributions and ACAT security transfers use `TRANSFER` with an explicit
`IN`/`OUT` direction. This requires the patched core's `TFERACTION` support;
production 0.9.3 receives an explicit error. Direction-field support alone does
not establish that the accounting application's importer accepts the result.

**GnuCash 5.14 limitation:** a standard share-only OFX `TRANSFER` has no
`TOTAL` field. A native libofx probe parses its units and security correctly
but reports no monetary amount. GnuCash 5.14's
[transaction callback](https://github.com/Gnucash/gnucash/blob/5.14/gnucash/import-export/ofx/gnc-ofx-import.cpp)
rejects transactions without a valid amount before they reach the matcher.
Check imported counts; use GnuCash's native workflow for unsupported exchanges.

Fidelity does not provide a reliable ratio for every stock split. Unsupported
split actions produce a parse error and require manual handling; the converter
does not invent a split ratio or silently omit them. GnuCash documents its
[native split and merger workflow](https://wiki.gnucash.org/docs/C/gnucash-guide/invest-splitsnmergers1.html).

### Merger exchanges

Recognized `MERGER MER FROM` and `MERGER MER PAYOUT` rows now produce one
**zero-value manual-review reminder per CSV row**, plus a warning identifying
its CSV line number. The converter stays entirely CSV→OFX and does not read a
GnuCash book or database.

Each reminder carries an OFX transaction memo beginning with the searchable
marker **`FIDELITY_REVIEW MERGER`**, followed by:

> Enter exchange manually; verify basis/lots; cash/shares unchanged.

GnuCash 5.14 uses the OFX memo as the transaction description when no separate
name is provided, and also copies it into the imported split memo. After
importing, search transaction descriptions for `FIDELITY_REVIEW MERGER` to find
the reminders. They appear in the investment account's cash register; no
security account is selected or created for a reminder.

The memo includes the original action, description, quantity, symbol, CSV
Amount (explicitly labeled “reference only”), commission, and fees. Keep the
CSV available: libofx can truncate long memos, so the review marker, instruction,
quantity, and reference amount precede the longer original descriptions.
With the default stable-ID strategy, reminder IDs derive from the source rows,
so changing their memo wording does not itself change those IDs.

**The share exchange still needs to be entered manually in GnuCash.** These
reminders change neither cash nor share quantities and do not set basis, lot
dates, income, or expenses. Nonzero exchange values and their differences are
not treated as cash or inferred fees. Cash-balance checks mark merger intervals
as unverified rather than corroborating them from the placeholder zero.
Do not use the CSV exchange valuations as carrying basis without verifying the
corporate action and your existing holdings. Use the
[native split and merger workflow](https://wiki.gnucash.org/docs/C/gnucash-guide/invest-splitsnmergers1.html)
as appropriate; after handling the event, mark the reminder's description
`FIDELITY_REVIEW_DONE MERGER` to distinguish completed reviews while retaining
its import ID.

Merger reminders require the patched core through commit `a696a7f` (including
`eabb2ca`): zero-value bank entries must pass validation, and cash-only investment
files must omit empty security lists. Update **both forks** before reconverting.
Production 0.9.3 and older patched cores receive an explicit compatibility error
when zero-value notes are unsupported; other supported conversions retain
their existing compatibility. Unrecognized merger action formats still stop
conversion.

### Upstream compatibility

Recognized `UNITED STATES TREAS BILLS` and `UNITED STATES TREAS ... NTS NOTE` transactions require the updated patched [core fork](https://github.com/robegan21/ofxstatement/tree/fix/local-conversion-safety-tdd), including its debt-detail fields (`accrued_interest`, `debt_sell_reason`, and `date_settle`). Update both checkouts. Earlier patched cores and production 0.9.3 receive a clear compatibility error for these rows; ordinary conversions continue to work with 0.9.3. Treasury formats with other descriptions and unrecognized Treasury actions remain unsupported.

The maintainer confirmed against an original, unmodified export that quantity is face-value dollars. Purchase prices are quoted per $100 of face value, while `REDEMPTION PAYOUT` rows quote $1 per face-value dollar: the gross payout is `abs(quantity) × CSV price`, with no division by 100. OFX debt transactions use face-value units and percentage-of-par prices for both purchases and redemptions ([OFX section 13.3.1](https://financialdataexchange.org/wp-content/uploads/2025/12/OFX-Banking-Specification-v2.3.pdf#page=456)). Consequently a CSV redemption price of `1` is represented as OFX `UNITPRICE=100`, preserving the full cash payout. The plugin emits `DEBTINFO`, explicit `CUSIP` identifiers, `COUPON` notes or `ZERO` bills, and a $100 par denomination for these Treasury securities (see [TreasuryDirect](https://www.treasurydirect.gov/help-center/faqs/marketable-faqs/)). It never infers a debt security from identifier length alone.

Purchases become `BUYDEBT`; sales and redemptions become `SELLDEBT`, with `SELL` or `MATURITY` reasons respectively. Purchases have positive face-value units and sales/redemptions negative units. Coupon payments become `INCOME/INTEREST`, retaining the CSV posting date and original memo, including any `as of` text. Supplied trade settlement dates are written to `DTSETTLE`.

OFX requires accrued interest outside `INVBUY`/`INVSELL` and excludes it from `TOTAL`. Purchase `TOTAL` is CSV amount plus accrued interest; sale `TOTAL` is CSV amount minus accrued interest. `ACCRDINT` preserves the interest separately, so the original net cash movement is unchanged. Combined commissions/fees remain in `FEES`. To avoid rounding errors in Fidelity's displayed price, `UNITPRICE` is calculated from face value and principal cash after excluding charges and accrued interest, following the approach in [Treasury-bill PR #2](https://github.com/mooredan/ofxstatement-fidelity/pull/2). The cash amount is never recomputed from the rounded CSV quote.

The synthetic-data helper still rejects Treasury rows; its generic randomization cannot preserve debt terms safely. Use the fully synthetic fixtures below for reports instead of uploading original statements.

### Synthetic Treasury examples

The [bill fixture](tests/fixtures/treasury/History_for_Account_SYNTHETIC_BILLS.csv) contains seven purchases and four redemptions, including multiple purchase lots for the same security. The [note fixture](tests/fixtures/treasury/History_for_Account_SYNTHETIC_NOTES.csv) contains two purchases with accrued interest, two redemptions, and six coupon payments, covering both `INTEREST` and `INTEREST as of YYYY-MM-DD` wording.

Only the headers, action families, optional-field layout, and event patterns were taken from a locally inspected template. Every security identifier, series label, nonzero coupon rate, maturity, transaction date, quantity, price, cash amount, account type, and balance was invented. The fictional identifiers have a `000000` prefix and every security description includes `SYNTHETIC`. The original template is not tracked or required by the tests.

These fixtures use the confirmed **transaction-specific CSV price conventions**, with entirely invented transaction values: purchase cash is `-(quantity × price / 100 + accrued interest)`; redemption rows have CSV price `1` and gross cash `abs(quantity) × price`; coupon rows have zero quantity and invented semiannual cash payments. Commissions and fees are blank. Each file starts from a fictional $100,000 cash balance, and its reversed chronological rows reconcile exactly: bills end at $100,185 and notes at $100,259. All positions close. No inference about the original transactions' values or profitability should be drawn from these examples.

Dedicated tests verify fixture structure, cash arithmetic, and complete position lifecycles. With the updated core they also convert both files and verify that OFX transaction counts, security types, and total cash flows match the CSVs. With production 0.9.3 they verify the explicit updated-core requirement.

This fork adapts the transaction additions from [PR #1](https://github.com/mooredan/ofxstatement-fidelity/pull/1), [PR #3](https://github.com/mooredan/ofxstatement-fidelity/pull/3), and [PR #4](https://github.com/mooredan/ofxstatement-fidelity/pull/4), plus header/account/date and cash-action formats from the [zhou13](https://github.com/zhou13/ofxstatement-fidelity) and [tmwoodruff](https://github.com/tmwoodruff/ofxstatement-fidelity) forks. The transfer support follows [core PR #378](https://github.com/kedder/ofxstatement/pull/378), already present in the patched core. Capital gains with a security symbol retain their `CGSHORT`/`CGLONG` income classification; exports without a symbol retain a cash-credit mapping.

Unknown transaction types fail with a line number and a generic message. Source transaction text is not included in error messages. Optional `Account`/`Account Number` columns are accepted, and multiple source account numbers in one file are rejected. Explicit `account`/`currency` settings override derived metadata; otherwise the account number column takes priority over the filename.

## Development & Contributing

### Running Tests

This project uses `pytest` and a `Makefile` for convenience. The test suite includes an iterative runner that checks all CSV files found in the `tests/` directory.

```bash
make test

```

### Packaging

To build a distributable wheel:

```bash
python -m pip install --require-hashes -r requirements/build.txt
python -m build --no-isolation

```

### Reporting Bugs & Missing Transactions

Parse errors identify known failing fields by name (for example, "Invalid
numeric field: Price", "Missing required field: Quantity", or "Zero Amount is
unsupported by the installed core"). Values and raw core exceptions are not
included. Unknown validation failures retain the generic message. These
diagnostics do not relax validation or change accepted transaction amounts.
When reporting an error, include its source line number and message; keep
blank, placeholder, zero/nonzero, and sign distinctions intact in any synthetic
example, including the balance and settlement columns.

If you encounter a transaction type that causes a crash or is not parsed correctly:

1. **Generate synthetic data:** Do **not** upload raw financial statements to GitHub. The included tool replaces text, symbols, dates, account identifiers, and numeric magnitudes with synthetic values. It retains recognized action categories and numeric presence/sign/zero so the example remains useful:
```bash
python3 tools/obfuscate.py ~/Downloads/History_for_Account_REAL.csv

```


This creates a new `History_for_Account_TEST*.csv` beside the input, with owner-only permissions on POSIX. It never overwrites an existing file. Unsupported schemas, malformed numbers, and unknown action categories cause an error before output is created; create a synthetic example manually for unsupported actions. The generator uses only Python's standard library and does not transmit data.
2. **Verify:** Inspect the generated example for privacy and confirm that it still reproduces the problem. Synthetic dates and values may change the behavior you are investigating.
3. **Submit:** Open an issue and attach only the verified synthetic example.

All checked-in CSV fixtures are synthetic, including `History_for_Account_2TB000009.csv`, whose provenance was confirmed by the fork maintainer. The `TEST` prefix alone is not evidence that a CSV is safe to publish.

## References

* [OFX Specification (v2.3)](https://financialdataexchange.org/common/Uploaded%20files/OFX%20files/OFX%20Banking%20Specification%20v2.3.pdf)
* [ofxstatement Documentation](https://github.com/kedder/ofxstatement)

```


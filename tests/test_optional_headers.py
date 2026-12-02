"""Short Fidelity exports must retain amounts, fees, dates, and identities."""

import os
import subprocess
from datetime import datetime
from decimal import Decimal
from xml.etree import ElementTree

import pytest
from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter

from ofxstatement_fidelity.plugin import FidelityCSVParser

COLUMNS = FidelityCSVParser.columns
SHORT = [
    name
    for name in COLUMNS
    if name not in {"Commission", "Accrued Interest", "Cash Balance"}
]


def select(row, columns):
    return [row[COLUMNS.index(name)] for name in columns]


@pytest.mark.parametrize(
    "omitted",
    [
        {"Commission", "Accrued Interest", "Cash Balance"},
        {"Commission"},
        {"Accrued Interest"},
        {"Cash Balance"},
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_omitted_columns_keep_trade_values_and_stable_ids(
    csv_file, transaction, omitted, reverse
):
    row = transaction.copy()
    row[7:12] = ["", "1.25", "", "-101.25", "1000"]
    full = FidelityCSVParser(csv_file([row])).parse()
    columns = [name for name in COLUMNS if name not in omitted]
    if reverse:
        columns.reverse()
    header = [
        name + " ($)" if name in {"Price", "Fees", "Amount"} else name
        for name in columns
    ]
    parser = FidelityCSVParser(
        csv_file([select(row, columns)], header), balance_check="strict"
    )
    statement = parser.parse()
    line = statement.invest_lines[0]
    assert line.units == Decimal("4")
    assert line.unit_price == Decimal("25")
    assert line.fees == Decimal("1.25")
    assert line.amount == Decimal("-101.25")
    assert line.date_user == datetime(2026, 1, 5)
    assert line.id == full.invest_lines[0].id
    assert not parser.balance_report.mismatches
    if "Cash Balance" in omitted:
        assert parser.balance_report.checked == 0
        assert {issue.reason for issue in parser.balance_report.unverified} == {
            "missing_balance"
        }
    xml = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    assert Decimal(root.findtext(".//INVBUY/FEES")) == Decimal("1.25")
    assert root.findtext(".//INVBUY/TOTAL") == "-101.25"
    assert statement.end_balance == full.end_balance


@pytest.mark.parametrize(
    "defect", ["Amount", "Quantity", "Settlement Date", "duplicate", "unknown"]
)
def test_short_header_still_rejects_missing_required_and_ambiguous_columns(
    csv_file, transaction, defect
):
    header = SHORT.copy()
    row = select(transaction, header)
    if defect == "duplicate":
        header.append("Fees ($)")
        row.append("")
    elif defect == "unknown":
        header.append("PRIVATE_UNKNOWN")
        row.append("")
    else:
        index = header.index(defect)
        del header[index]
        del row[index]
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row], header)).parse()
    assert error.value.message == "Invalid or ambiguous CSV header"
    assert "PRIVATE" not in error.value.message


@pytest.mark.parametrize("extra", [False, True])
def test_short_header_still_requires_exact_record_width(csv_file, transaction, extra):
    row = select(transaction, SHORT)
    row = row + [""] if extra else row[:-1]
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row], SHORT)).parse()
    assert error.value.lineno == 2
    assert error.value.message == "Transaction column count differs from header"


def test_short_header_supports_source_account_columns(csv_file, transaction):
    header = ["Account Number"] + SHORT + ["Account"]
    row = ["SYNTHETIC_ACCOUNT"] + select(transaction, SHORT) + ["Synthetic account"]
    statement = FidelityCSVParser(csv_file([row], header)).parse()
    assert statement.account_id == "SYNTHETIC_ACCOUNT"


def test_note_trade_requires_accrued_interest_column(csv_file, transaction):
    row = transaction.copy()
    description = "UNITED STATES TREAS SER SYNTHETIC-A 5.00000% 12/31/2045 NTS NOTE"
    row[1:4] = ["YOU BOUGHT " + description + " (Cash)", "000000042", description]
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([select(row, SHORT)], SHORT)).parse()
    assert error.value.message == (
        "Treasury note trades require the Accrued Interest column"
    )
    assert error.value.lineno == 2


def test_native_parser_reads_short_format_without_shifted_fields(
    csv_file, transaction, tmp_path
):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP for native libofx integration")
    buy = transaction.copy()
    buy[7:12] = ["", "1.25", "", "-101.25", ""]
    dividend = buy.copy()
    dividend[1] = "DIVIDEND RECEIVED SYNTHETIC (Cash)"
    dividend[5:11] = ["", "0", "", "", "", "2.50"]
    rows = [select(row, SHORT) for row in (dividend, buy)]
    statement = FidelityCSVParser(csv_file(rows, SHORT), balance_check="strict").parse()
    output = tmp_path / "synthetic-short-schema.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    result = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0
    assert "LibOFX ERROR" not in result.stderr
    callbacks = result.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 2
    buy_callback = next(block for block in callbacks if "BUYSTOCK" in block)
    assert "Total money amount: -101.25" in buy_callback
    assert all(line.id in result.stdout for line in statement.invest_lines)
    assert all("Name of the security:" in block for block in callbacks)

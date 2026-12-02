"""Keep retirement withholding and cash distributions as separate cash entries."""

import os
import subprocess
from datetime import datetime
from decimal import Decimal
from xml.etree import ElementTree

import pytest
from ofxstatement.ofx import OfxWriter

from ofxstatement_fidelity.plugin import FidelityCSVParser, IdGenerator

ACTIONS = [
    "STATE TAX W/H ZZ STAT WTH (Cash)",
    "FED TAX W/H FEDERAL TAX WITHHELD (Cash)",
    "NORMAL DISTR PARTIAL VS SYNTHETIC CASH (Cash)",
]


def retirement_rows(transaction):
    rows = []
    for action, amount, balance in zip(
        ACTIONS, ["-7.50", "-12.50", "-80.00"], ["100.00", "107.50", "120.00"]
    ):
        row = transaction.copy()
        row[:5] = ["08/03/2040", action, "", "No Description", "Cash"]
        row[5:13] = ["", "0", "", "", "", amount, balance, ""]
        rows.append(row)
    opening = rows[0].copy()
    opening[0], opening[1] = "08/02/2040", "DIRECT DEPOSIT SYNTHETIC"
    opening[10], opening[11] = "200.00", "200.00"
    return rows, opening


@pytest.mark.parametrize("index", [0, 1, 2], ids=["state", "federal", "distribution"])
def test_retirement_cash_row_preserves_amount_and_original_memo(
    csv_file, transaction, index
):
    rows, _ = retirement_rows(transaction)
    row = rows[index]
    parser = FidelityCSVParser(csv_file([row]))
    statement = parser.parse()
    assert len(statement.invest_lines) == 1
    line = statement.invest_lines[0]
    assert (line.trntype, line.trntype_detailed) == ("INVBANKTRAN", "DEBIT")
    assert line.amount == Decimal(row[10])
    assert line.memo == row[1]
    assert line.date == datetime(2040, 8, 3)
    assert line.security_id is None
    assert line.units is None
    assert line.unit_price is None
    assert not line.fees
    assert line.id == IdGenerator().create_stable_id(parser.transaction_identity(row))
    xml = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    bank = root.find(".//INVBANKTRAN/STMTTRN")
    assert bank.findtext("TRNTYPE") == "DEBIT"
    assert bank.findtext("TRNAMT") == row[10]
    assert bank.findtext("MEMO") == row[1]
    assert bank.findtext("DTPOSTED") == "20400803"
    assert bank.findtext("FITID") == line.id
    for tag in ("TRANSFER", "SECID", "UNITS", "INCOME", "INVEXPENSE", "FEES"):
        assert root.find(".//" + tag) is None


def test_withholding_is_not_added_to_distribution_twice(csv_file, transaction):
    rows, opening = retirement_rows(transaction)
    parser = FidelityCSVParser(csv_file(rows + [opening]), balance_check="strict")
    statement = parser.parse()
    assert len(statement.invest_lines) == 4
    outflows = [line for line in statement.invest_lines if line.memo in ACTIONS]
    assert len(outflows) == 3
    assert sum((line.amount for line in outflows), Decimal(0)) == Decimal("-100")
    assert parser.balance_report.checked == 3
    assert not parser.balance_report.mismatches


def test_native_parser_keeps_all_retirement_cash_entries(
    csv_file, transaction, tmp_path
):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP for native libofx integration")
    rows, _ = retirement_rows(transaction)
    statement = FidelityCSVParser(csv_file(rows), balance_check="off").parse()
    output = tmp_path / "synthetic-retirement-cash.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    result = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0
    assert "LibOFX ERROR" not in result.stderr
    callbacks = result.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 3
    for row in rows:
        callback = next(block for block in callbacks if row[1] in block)
        assert "Transaction type: DEBIT:" in callback
        assert "Investment transaction type: INVBANKTRAN" in callback
        assert f"Total money amount: {Decimal(row[10]).normalize():f}" in callback
        assert "Unique ID of the security being traded:" not in callback
    assert all(line.id in result.stdout for line in statement.invest_lines)

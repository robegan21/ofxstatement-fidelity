"""Import non-Treasury security interest without inventing bond metadata."""

import logging
import os
import subprocess
from datetime import datetime
from decimal import Decimal
from xml.etree import ElementTree

import pytest
from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter

from ofxstatement_fidelity.plugin import FidelityCSVParser, IdGenerator

MARKER = "FIDELITY_REVIEW INTEREST"


def coupon_row(transaction, amount="31.25", account_type="Cash"):
    row = transaction.copy()
    description = "SYNTHETIC INDUSTRIES MTN BE NOTE 5.00000% 11/15/2045 CALL MAKE WHOLE"
    row[:5] = [
        "11/16/2040",
        f"INTEREST as of 2040-11-15 {description} ({account_type})",
        "000000042",
        description,
        account_type,
    ]
    row[5:13] = ["", "0", "", "", "", amount, "", ""]
    return row


@pytest.mark.parametrize("amount", ["31.25", "-31.25"])
@pytest.mark.parametrize("account_type", ["Cash", "Margin"])
def test_coupon_keeps_cash_with_searchable_security_review(
    csv_file, transaction, caplog, amount, account_type
):
    row = coupon_row(transaction, amount, account_type)
    opening = transaction.copy()
    opening[:5] = [
        "11/15/2040",
        "DIRECT DEPOSIT SYNTHETIC",
        "",
        "No Description",
        account_type,
    ]
    opening[5:13] = ["", "0", "", "", "", "100", "100", ""]
    row[11] = str(Decimal("100") + Decimal(amount))
    parser = FidelityCSVParser(csv_file([row, opening]), balance_check="strict")
    with caplog.at_level(logging.WARNING):
        statement = parser.parse()
    line = statement.invest_lines[1]
    assert (line.trntype, line.trntype_detailed) == ("INVBANKTRAN", "INT")
    assert line.amount == Decimal(amount)
    assert line.date == datetime(2040, 11, 16)
    assert line.security_id is None
    assert line.units is None
    assert line.unit_price is None
    assert not line.fees
    assert line.memo.startswith(MARKER)
    assert "review interest income account" in line.memo
    assert f"Security={row[2]}" in line.memo
    assert row[1] in line.memo and row[3] in line.memo
    assert line.id == IdGenerator().create_stable_id(parser.transaction_identity(row))
    assert parser.balance_report.checked == 1
    assert not parser.balance_report.mismatches
    warnings = [record.getMessage() for record in caplog.records]
    assert len(warnings) == 1
    assert MARKER in warnings[0] and "CSV line 2" in warnings[0]
    assert "000000042" not in caplog.text
    assert "5.00000" not in caplog.text
    assert "INDUSTRIES" not in caplog.text
    xml = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    bank = next(
        bank
        for bank in root.findall(".//INVBANKTRAN/STMTTRN")
        if bank.findtext("MEMO", "").startswith(MARKER)
    )
    assert bank.findtext("TRNTYPE") == "INT"
    assert bank.findtext("TRNAMT") == amount
    assert bank.findtext("DTPOSTED") == "20401116"
    assert bank.findtext("MEMO") == line.memo
    for tag in ("INCOME", "SECID", "STOCKINFO", "DEBTINFO", "UNITS", "FEES"):
        assert root.find(".//" + tag) is None


def test_coupon_still_requires_cash_amount(csv_file, transaction):
    row = coupon_row(transaction, amount="")
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row])).parse()
    assert error.value.message == "Missing required field: Amount"


def test_interest_earned_retains_existing_classification(csv_file, transaction):
    row = coupon_row(transaction)
    row[1] = "INTEREST EARNED SYNTHETIC (Cash)"
    line = FidelityCSVParser(csv_file([row])).parse().invest_lines[0]
    assert (line.trntype, line.trntype_detailed) == ("INVBANKTRAN", "CREDIT")
    assert line.memo == row[1]


def test_native_parser_reads_coupon_as_cash_interest(csv_file, transaction, tmp_path):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP for native libofx integration")
    row = coupon_row(transaction)
    statement = FidelityCSVParser(csv_file([row]), balance_check="off").parse()
    output = tmp_path / "synthetic-corporate-interest.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    parsed = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert parsed.returncode == 0
    assert "LibOFX ERROR" not in parsed.stderr
    callbacks = parsed.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 1
    assert "Investment transaction type: INVBANKTRAN" in callbacks[0]
    assert "Transaction type: INT:" in callbacks[0]
    assert "Total money amount: 31.25" in callbacks[0]
    assert MARKER in callbacks[0]
    assert "Security=000000042" in callbacks[0]
    assert "review interest income account" in callbacks[0]
    assert statement.invest_lines[0].id in callbacks[0]

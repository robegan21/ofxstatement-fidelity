"""Check receipts and reversals preserve the signed source cash movement."""

import os
import subprocess
from datetime import datetime
from decimal import Decimal
from xml.etree import ElementTree

import pytest
from ofxstatement.ofx import OfxWriter

from ofxstatement_fidelity.plugin import FidelityCSVParser


@pytest.mark.parametrize(
    "action",
    [
        "CHECK RECEIVED (Cash)",
        "CHECK RECEIVED as of 2026-01-01 (Cash)",
        "CHECK RECEIVED",
    ],
)
@pytest.mark.parametrize(
    "amount,balance,detail",
    [("12.50", "112.50", "CREDIT"), ("-12.50", "87.50", "DEBIT")],
)
def test_check_receipts_and_reversals_follow_cash_sign_and_posting_date(
    csv_file, transaction, action, amount, balance, detail
):
    row = transaction.copy()
    row[:5] = ["01/02/2026", action, "", "No Description", "Cash"]
    row[5:13] = ["", "0", "", "", "", amount, balance, ""]
    opening = row.copy()
    opening[0], opening[1] = "01/01/2026", "DIRECT DEPOSIT SYNTHETIC"
    opening[10], opening[11] = "100", "100"
    parser = FidelityCSVParser(csv_file([row, opening]), balance_check="strict")
    statement = parser.parse()
    assert len(statement.invest_lines) == 2
    line = next(line for line in statement.invest_lines if line.memo == action)
    assert (line.trntype, line.trntype_detailed) == ("INVBANKTRAN", detail)
    assert line.amount == Decimal(amount)
    assert line.date == datetime(2026, 1, 2)
    assert line.security_id is None
    assert line.units is None
    assert not line.fees
    assert parser.balance_report.checked == 1
    assert parser.balance_report.mismatches == []

    xml = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    bank = next(
        node
        for node in root.findall(".//INVBANKTRAN/STMTTRN")
        if node.findtext("MEMO") == action
    )
    assert bank.findtext("TRNTYPE") == detail
    assert bank.findtext("TRNAMT") == amount
    assert bank.findtext("DTPOSTED") == "20260102"
    assert bank.findtext("FITID") == line.id
    # No reference is available to safely edit/delete an earlier deposit.
    assert root.find(".//CORRECTFITID") is None
    assert root.find(".//CORRECTACTION") is None
    assert root.find(".//SECID") is None


@pytest.mark.parametrize("amount,detail", [("12.50", "CREDIT"), ("-12.50", "DEBIT")])
def test_native_parser_reads_signed_as_of_checks(
    csv_file, transaction, tmp_path, amount, detail
):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP to enable native libofx integration tests")
    row = transaction.copy()
    row[1:5] = ["CHECK RECEIVED as of 2026-01-01 (Cash)", "", "No Description", "Cash"]
    row[5:13] = ["", "0", "", "", "", amount, "", ""]
    transaction[11] = ""
    statement = FidelityCSVParser(csv_file([row, transaction])).parse()
    output = tmp_path / "synthetic-check.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    parsed = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert parsed.returncode == 0, parsed.stderr
    assert "LibOFX ERROR" not in parsed.stderr
    callbacks = parsed.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 2
    check = next(
        callback
        for callback in callbacks
        if "Investment transaction type: INVBANKTRAN" in callback
    )
    assert f"Transaction type: {detail}:" in check
    assert f"Total money amount: {amount}" in check
    assert "Unique ID of the security being traded:" not in check

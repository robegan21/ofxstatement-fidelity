"""Margin interest is signed cash interest without an underlying security."""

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
    ["MARGIN INTEREST as of 2026-01-05 (Margin)", "MARGIN INTEREST (Margin)"],
)
def test_margin_interest_keeps_posting_date_and_signed_cash(
    csv_file, transaction, action
):
    row = transaction.copy()
    row[:5] = ["01/06/2026", action, "", "No Description", "Margin"]
    row[5:13] = ["", "0", "", "", "", "-3.17", "-103.17", ""]
    opening = row.copy()
    opening[0], opening[1] = "01/05/2026", "DIRECT DEBIT SYNTHETIC"
    opening[10], opening[11] = "-100", "-100"
    parser = FidelityCSVParser(csv_file([row, opening]), balance_check="strict")
    statement = parser.parse()
    assert len(statement.invest_lines) == 2
    line = next(line for line in statement.invest_lines if line.memo == action)
    assert (line.trntype, line.trntype_detailed) == ("INVBANKTRAN", "INT")
    assert line.date == datetime(2026, 1, 6)
    assert line.amount == Decimal("-3.17")
    assert line.security_id is None
    assert line.units is None
    assert line.unit_price is None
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
    assert bank.findtext("TRNTYPE") == "INT"
    assert bank.findtext("TRNAMT") == "-3.17"
    assert bank.findtext("DTPOSTED") == "20260106"
    assert bank.findtext("FITID") == line.id
    assert root.find(".//INCOME") is None
    assert root.find(".//SECID") is None
    assert root.find(".//FEES") is None


def test_native_parser_reads_margin_interest_as_cash_interest(
    csv_file, transaction, tmp_path
):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP to enable native libofx integration tests")
    row = transaction.copy()
    row[1:5] = [
        "MARGIN INTEREST as of 2026-01-01 (Margin)",
        "",
        "No Description",
        "Margin",
    ]
    row[5:13] = ["", "0", "", "", "", "-3.17", "", ""]
    transaction[11] = ""
    statement = FidelityCSVParser(csv_file([row, transaction])).parse()
    output = tmp_path / "synthetic-interest.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    parsed = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert parsed.returncode == 0, parsed.stderr
    assert "LibOFX ERROR" not in parsed.stderr
    callbacks = parsed.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 2
    interest = next(
        callback for callback in callbacks if "Transaction type: INT:" in callback
    )
    assert "Total money amount: -3.17" in interest
    assert "Investment transaction type: INVBANKTRAN" in interest
    assert "Unique ID of the security being traded:" not in interest

"""Standalone ADR fee debits are cash movements, not security trades."""

from decimal import Decimal
from xml.etree import ElementTree

import pytest
from ofxstatement.ofx import OfxWriter

from ofxstatement_fidelity.plugin import FidelityCSVParser


@pytest.mark.parametrize("account_type", ["Cash", "Margin"])
@pytest.mark.parametrize(
    "action,amount,closing,ofx_type",
    [
        ("FEE CHARGED", "-7.25", "92.75", "FEE"),
        ("ADJUST FEE CHARGED", "7.25", "107.25", "CREDIT"),
    ],
)
def test_standalone_adr_fee_preserves_cash_without_security_units(
    csv_file, transaction, account_type, action, amount, closing, ofx_type
):
    row = transaction.copy()
    row[1] = f"{action} SYNTHETIC ADR (SYNTH) ({account_type})"
    row[2:5] = ["SYNTH", "Synthetic ADR security", account_type]
    row[5:13] = ["", "0", "", "", "", amount, closing, ""]
    opening = row.copy()
    opening[0], opening[1] = "01/01/2026", "DIRECT DEPOSIT SYNTHETIC"
    opening[2], opening[10], opening[11] = "", "100", "100"
    parser = FidelityCSVParser(csv_file([row, opening]), balance_check="strict")
    statement = parser.parse()
    assert len(statement.invest_lines) == 2
    line = next(line for line in statement.invest_lines if line.memo == row[1])
    assert (line.trntype, line.trntype_detailed) == ("INVBANKTRAN", ofx_type)
    assert line.amount == Decimal(amount)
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
        if node.findtext("MEMO") == row[1]
    )
    assert bank.findtext("TRNTYPE") == ofx_type
    assert bank.findtext("TRNAMT") == amount
    assert bank.findtext("FITID") == line.id
    assert root.find(".//BUYSTOCK") is None
    assert root.find(".//SELLSTOCK") is None
    assert root.find(".//INVEXPENSE") is None
    assert root.find(".//FEES") is None


def test_native_parser_reads_adr_fee_as_cash_fee(csv_file, transaction, tmp_path):
    import os
    import subprocess

    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP to enable native libofx integration tests")
    row = transaction.copy()
    row[1] = "FEE CHARGED SYNTHETIC ADR (SYNTH) (Margin)"
    row[4] = "Margin"
    row[5:13] = ["", "0", "", "", "", "-7.25", "", ""]
    transaction[11] = ""
    statement = FidelityCSVParser(csv_file([row, transaction])).parse()
    output = tmp_path / "synthetic-fee.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    parsed = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert parsed.returncode == 0, parsed.stderr
    assert "LibOFX ERROR" not in parsed.stderr
    callbacks = parsed.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 2
    fee = next(
        callback for callback in callbacks if "Transaction type: FEE:" in callback
    )
    assert "Total money amount: -7.25" in fee
    # libofx synthesizes currency units for bank entries; they are not shares.
    assert "Investment transaction type: INVBANKTRAN" in fee
    assert "Unique ID of the security being traded:" not in fee

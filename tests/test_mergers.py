"""Merger reminders preserve review context without guessing cash or basis."""

import logging
import os
import subprocess
from decimal import Decimal
from importlib.metadata import version
from xml.etree import ElementTree

import pytest
from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter
from ofxstatement.statement import InvestStatementLine

from ofxstatement_fidelity.plugin import FidelityCSVParser, IdGenerator

PATCHED = pytest.mark.skipif(
    version("ofxstatement") == "0.9.3", reason="Zero-value notes require patched core"
)
MARKER = "FIDELITY_REVIEW MERGER"


def merger_row(transaction, direction):
    row = transaction.copy()
    row[0] = "09/17/2040"
    if direction == "FROM":
        row[1:4] = [
            "MERGER MER FROM 000000018#REOR SYNTHETIC0001 NEW SYNTHETIC (NEWSYN) (Cash)",
            "NEWSYN",
            "Synthetic replacement security",
        ]
        quantity, amount = "6", "310"
    else:
        row[1:4] = [
            "MERGER MER PAYOUT #REOR SYNTHETIC0000 OLD SYNTHETIC (000000018) (Cash)",
            "",
            "Synthetic original security EXCHANGED FOR CUSIP 000000026",
        ]
        quantity, amount = "-12", "-300"
    row[4:13] = ["Cash", "", quantity, "1", "2", "", amount, "100", ""]
    return row


@PATCHED
def test_merger_rows_become_searchable_zero_value_reminders(
    csv_file, transaction, caplog
):
    rows = [merger_row(transaction, direction) for direction in ("FROM", "PAYOUT")]
    opening = transaction.copy()
    opening[0:4] = ["09/16/2040", "DIRECT DEPOSIT SYNTHETIC", "", "No Description"]
    opening[5:13] = ["", "0", "", "", "", "100", "100", ""]
    parser = FidelityCSVParser(csv_file(rows + [opening]), balance_check="strict")
    with caplog.at_level(logging.WARNING):
        statement = parser.parse()
    assert len(statement.invest_lines) == 3
    notes = [line for line in statement.invest_lines if MARKER in line.memo]
    assert len(notes) == 2
    for row, line in zip(reversed(rows), notes):
        assert (line.trntype, line.trntype_detailed) == ("INVBANKTRAN", "OTHER")
        assert line.amount == Decimal(0)
        assert line.security_id is None
        assert line.units is None
        assert line.unit_price is None
        assert line.fees is None
        assert line.memo.startswith(MARKER)
        assert "manually" in line.memo and "basis/lots" in line.memo
        assert "cash/shares unchanged" in line.memo
        assert f"Quantity={row[6]}" in line.memo
        assert f"CSV Amount={row[10]} (reference only)" in line.memo
        assert row[1] in line.memo and row[3] in line.memo
        assert "Commission=1" in line.memo and "Fees=2" in line.memo
        assert parser.cash_change(line) is None
        assert line.id == IdGenerator().create_stable_id(
            parser.transaction_identity(row)
        )
    # Reminder values must not be mistaken for corroborated cash movements.
    assert parser.balance_report.checked == 0
    assert not parser.balance_report.mismatches
    assert "noncash_transfer" in {
        issue.reason for issue in parser.balance_report.unverified
    }
    warnings = [record.getMessage() for record in caplog.records]
    assert len(warnings) == 2
    assert all(MARKER in warning and "CSV line" in warning for warning in warnings)
    assert all("manually" in warning for warning in warnings)
    assert "SYNTHETIC000" not in caplog.text
    assert "NEWSYN" not in caplog.text
    assert "310" not in caplog.text

    xml = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    banks = [
        bank
        for bank in root.findall(".//INVBANKTRAN/STMTTRN")
        if MARKER in bank.findtext("MEMO", "")
    ]
    assert len(banks) == 2
    assert all(bank.findtext("TRNAMT") == "0.00" for bank in banks)
    assert {bank.findtext("MEMO") for bank in banks} == {line.memo for line in notes}
    for tag in ("BUYSTOCK", "SELLSTOCK", "TRANSFER", "INCOME", "FEES", "SECID"):
        assert root.find(".//" + tag) is None


@PATCHED
def test_merger_reminders_keep_ids_when_balance_or_file_order_changes(
    csv_file, transaction
):
    rows = [merger_row(transaction, direction) for direction in ("FROM", "PAYOUT")]
    first = FidelityCSVParser(csv_file(rows), balance_check="off").parse()
    for row in rows:
        row[11] = "200"
    second = FidelityCSVParser(
        csv_file(list(reversed(rows))), balance_check="off"
    ).parse()
    assert {line.id for line in first.invest_lines} == {
        line.id for line in second.invest_lines
    }


def test_merger_reminders_require_zero_amount_support(
    csv_file, transaction, monkeypatch
):
    original = InvestStatementLine.assert_valid_invbanktran

    def reject_zero(line):
        assert line.amount
        return original(line)

    monkeypatch.setattr(InvestStatementLine, "assert_valid_invbanktran", reject_zero)
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([merger_row(transaction, "FROM")])).parse()
    assert error.value.lineno == 2
    assert error.value.message == (
        "Merger review notes require the updated patched ofxstatement core "
        "with zero-value bank entry support"
    )


@pytest.mark.parametrize("action", ["MERGER OTHER SYNTHETIC", "MERGER MER FROMAGE"])
def test_unknown_merger_formats_still_stop(csv_file, transaction, action):
    transaction[1] = action
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([transaction])).parse()
    assert error.value.message == "Unsupported transaction action"


@PATCHED
def test_native_parser_preserves_zero_amount_notes(csv_file, transaction, tmp_path):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP for native libofx integration")
    rows = [merger_row(transaction, direction) for direction in ("FROM", "PAYOUT")]
    statement = FidelityCSVParser(csv_file(rows), balance_check="off").parse()
    output = tmp_path / "synthetic-merger-notes.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    result = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0
    assert "LibOFX ERROR" not in result.stderr
    callbacks = result.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 2
    for callback in callbacks:
        assert "Total money amount: 0" in callback
        assert "Investment transaction type: INVBANKTRAN" in callback
        assert MARKER in callback
        assert "manually" in callback and "basis/lots" in callback
        assert "cash/shares unchanged" in callback
        assert "Quantity=" in callback
        assert "Unique ID of the security being traded:" not in callback
    assert all(line.id in result.stdout for line in statement.invest_lines)


@pytest.mark.skipif(version("ofxstatement") != "0.9.3", reason="Production core only")
def test_production_core_gives_explicit_merger_compatibility_error(
    csv_file, transaction
):
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([merger_row(transaction, "PAYOUT")])).parse()
    assert "zero-value bank entry support" in error.value.message
    assert error.value.lineno == 2

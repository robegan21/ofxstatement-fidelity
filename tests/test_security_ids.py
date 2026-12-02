"""Recover the original stock CUSIP from an action when Symbol is blank."""

import os
import subprocess
from decimal import Decimal
from xml.etree import ElementTree

import pytest
from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter
from ofxstatement.statement import InvestStatementLine

from ofxstatement_fidelity.plugin import FidelityCSVParser, IdGenerator

HAS_CUSIP = all(
    hasattr(InvestStatementLine, field)
    for field in ("security_id_type", "security_type")
)


def stock_row(transaction, action="YOU BOUGHT", account_type="Cash", cusip="000000018"):
    row = transaction.copy()
    row[1:5] = [
        f"{action} OLD SYNTHETIC ADR ... ({cusip}) ({account_type})",
        "",
        "OLD SYNTHETIC ADR EXCHANGED FOR CUSIP 000000026",
        account_type,
    ]
    selling = action == "YOU SOLD"
    row[5:13] = [
        "40",
        "-2.5" if selling else "2.5",
        "",
        "",
        "",
        "100" if selling else "-100",
        "",
        "",
    ]
    return row


@pytest.mark.parametrize("action", ["YOU BOUGHT", "YOU SOLD"])
@pytest.mark.parametrize("account_type", ["Cash", "Margin"])
@pytest.mark.parametrize("cusip", ["000000018", "A00000018"])
def test_blank_symbol_uses_action_cusip_for_original_stock(
    csv_file, transaction, action, account_type, cusip
):
    row = stock_row(transaction, action, account_type, cusip)
    parser = FidelityCSVParser(csv_file([row]))
    if not HAS_CUSIP:
        with pytest.raises(ParseError) as error:
            parser.parse()
        assert error.value.lineno == 2
        assert error.value.message == (
            "Action CUSIP conversion requires the updated patched ofxstatement core"
        )
        return
    statement = parser.parse()
    line = statement.invest_lines[0]
    assert line.security_id == cusip
    assert line.security_id_type == "CUSIP"
    assert line.security_type == "STOCK"
    assert line.trntype == ("SELLSTOCK" if action == "YOU SOLD" else "BUYSTOCK")
    assert line.units == Decimal(row[6])
    assert line.unit_price == Decimal(row[5])
    assert line.amount == Decimal(row[10])
    assert line.memo == row[1]
    assert line.id == IdGenerator().create_stable_id(parser.transaction_identity(row))
    root_text = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(root_text[root_text.index("<OFX>") :])
    references = root.findall(".//SECID")
    assert len(references) == 2
    assert all(node.findtext("UNIQUEID") == cusip for node in references)
    assert all(node.findtext("UNIQUEIDTYPE") == "CUSIP" for node in references)
    assert root.find(".//STOCKINFO") is not None
    assert root.find(".//DEBTINFO") is None
    assert root.find(".//TICKER") is None


@pytest.mark.parametrize(
    "action",
    [
        "YOU BOUGHT SYNTHETIC (Cash)",
        "YOU BOUGHT SYNTHETIC (SYNTH) (Cash)",
        "YOU BOUGHT SYNTHETIC (00000018) (Cash)",
        "YOU BOUGHT SYNTHETIC (0000000189) (Cash)",
        "YOU BOUGHT SYNTHETIC (A0000001Z) (Cash)",
        "YOU BOUGHT SYNTHETIC (000000018) EXTRA (Cash)",
        "YOU BOUGHT SYNTHETIC (000000018) (Cash) EXTRA",
    ],
)
def test_missing_symbol_does_not_use_replacement_cusip_or_loose_matches(
    csv_file, transaction, action
):
    row = stock_row(transaction)
    row[1] = action
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row])).parse()
    assert error.value.message == "Missing required field: Symbol"


def test_explicit_symbol_retains_existing_ticker_identity(csv_file, transaction):
    row = stock_row(transaction)
    row[2] = "OLDSYN"
    line = FidelityCSVParser(csv_file([row])).parse().invest_lines[0]
    assert line.security_id == "OLDSYN"
    if HAS_CUSIP:
        assert line.security_id_type == "TICKER"


def test_native_parser_resolves_action_cusip_stock_trades(
    csv_file, transaction, tmp_path
):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable or not HAS_CUSIP:
        pytest.skip("Requires native libofx and patched core CUSIP support")
    rows = [stock_row(transaction, action) for action in ("YOU BOUGHT", "YOU SOLD")]
    statement = FidelityCSVParser(csv_file(rows), balance_check="off").parse()
    output = tmp_path / "synthetic-action-cusip.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    result = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0
    assert "LibOFX ERROR" not in result.stderr
    callbacks = result.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 2
    for callback in callbacks:
        assert "Unique ID of the security being traded: 000000018" in callback
        assert "ofx_proc_security():" in callback
        assert "Name of the security:" in callback
        assert "000000026" not in callback
    assert all(line.id in result.stdout for line in statement.invest_lines)

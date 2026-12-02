"""Crypto deposits need review without invented cash, purchases, or basis."""

import logging
import os
import subprocess
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from xml.etree import ElementTree

import pytest
from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter
from ofxstatement.statement import InvestStatementLine

from ofxstatement_fidelity.plugin import FidelityCSVParser, IdGenerator

PATCHED = pytest.mark.skipif(
    version("ofxstatement") == "0.9.3", reason="Zero-value notes require patched core"
)
MARKER = "FIDELITY_REVIEW CRYPTO_DEPOSIT"
SHORT_COLUMNS = [
    "Run Date",
    "Action",
    "Symbol",
    "Description",
    "Type",
    "Price",
    "Quantity",
    "Fees",
    "Amount",
    "Settlement Date",
]


def deposit_row(transaction, quantity="", amount=""):
    row = transaction.copy()
    row[:5] = ["03/29/2040", "0.12345678 BTC deposited", "BTC", "BITCOIN", "Deposit"]
    row[5:13] = ["", quantity, "", "", "", amount, "", ""]
    return row


@PATCHED
@pytest.mark.parametrize("quantity", ["", "0.12345678"])
@pytest.mark.parametrize("amount", ["", "0", "456.78"])
def test_crypto_deposit_is_a_searchable_reminder_with_exact_quantity(
    csv_file, transaction, caplog, quantity, amount
):
    row = deposit_row(transaction, quantity, amount)
    short_row = [row[FidelityCSVParser.columns.index(name)] for name in SHORT_COLUMNS]
    parser = FidelityCSVParser(
        csv_file([short_row], SHORT_COLUMNS), balance_check="strict"
    )
    with caplog.at_level(logging.WARNING):
        statement = parser.parse()
    assert len(statement.invest_lines) == 1
    line = statement.invest_lines[0]
    assert (line.trntype, line.trntype_detailed) == ("INVBANKTRAN", "OTHER")
    assert line.amount == Decimal(0)
    assert line.security_id is None
    assert line.units is None
    assert line.unit_price is None
    assert not line.fees
    assert line.memo.startswith(MARKER)
    assert "manually" in line.memo and "source/basis unspecified" in line.memo
    assert "cash/crypto holdings unchanged" in line.memo
    assert "Quantity=0.12345678" in line.memo
    assert "Symbol=BTC" in line.memo
    assert row[1] in line.memo and row[3] in line.memo
    assert f"CSV Amount={amount or '(blank)'} (reference only)" in line.memo
    assert parser.cash_change(line) is None
    assert line.id == IdGenerator().create_stable_id(parser.transaction_identity(row))
    warnings = [record.getMessage() for record in caplog.records]
    assert len(warnings) == 1
    assert "CSV line 2" in warnings[0] and MARKER in warnings[0]
    assert "0.12345678" not in caplog.text
    assert "BTC" not in caplog.text
    assert "456.78" not in caplog.text

    xml = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    bank = root.find(".//INVBANKTRAN/STMTTRN")
    assert bank.findtext("TRNAMT") == "0.00"
    assert bank.findtext("MEMO") == line.memo
    for tag in ("TRANSFER", "SECID", "BUYSTOCK", "INCOME", "FEES", "UNITS"):
        assert root.find(".//" + tag) is None


@PATCHED
def test_crypto_reminder_does_not_corroborate_a_cash_balance(csv_file, transaction):
    row = deposit_row(transaction, amount="456.78")
    row[11] = "100"
    opening = row.copy()
    opening[0:5] = [
        "03/28/2040",
        "DIRECT DEPOSIT SYNTHETIC",
        "",
        "No Description",
        "Cash",
    ]
    opening[10] = "100"
    parser = FidelityCSVParser(csv_file([row, opening]), balance_check="strict")
    parser.parse()
    assert parser.balance_report.checked == 0
    assert not parser.balance_report.mismatches
    assert "noncash_transfer" in {
        issue.reason for issue in parser.balance_report.unverified
    }


@pytest.mark.parametrize(
    "index,value,message",
    [
        (2, "ETH", "Crypto symbol differs between Action and Symbol fields"),
        (4, "Buy", "Crypto deposit action requires Type=Deposit"),
        (6, "0.12345679", "Crypto quantity differs between Action and Quantity fields"),
        (1, "0.00000000 BTC deposited", "Crypto deposit quantity must be positive"),
    ],
)
def test_crypto_conflicts_fail_without_exposing_values(
    csv_file, transaction, index, value, message
):
    row = deposit_row(transaction)
    row[index] = value
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row])).parse()
    assert error.value.message == message
    assert error.value.lineno == 2


@pytest.mark.parametrize(
    "action",
    ["0.12345678 BTC deposited EXTRA", "0.12345678 BTC withdrawn", "BTC deposited"],
)
def test_unconfirmed_crypto_action_formats_still_stop(csv_file, transaction, action):
    row = deposit_row(transaction, amount="1")
    row[1] = action
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row])).parse()
    assert error.value.message == "Unsupported transaction action"


def test_crypto_reminders_require_zero_bank_support(csv_file, transaction, monkeypatch):
    original = InvestStatementLine.assert_valid_invbanktran

    def reject_zero(line):
        assert line.amount
        return original(line)

    monkeypatch.setattr(InvestStatementLine, "assert_valid_invbanktran", reject_zero)
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([deposit_row(transaction)])).parse()
    assert error.value.message == (
        "Crypto deposit review notes require the updated patched ofxstatement core "
        "with zero-value bank entry support"
    )


@PATCHED
@pytest.mark.parametrize("footer", [False, True])
def test_native_parser_keeps_crypto_review_and_eight_decimal_quantity(
    csv_file, transaction, tmp_path, footer
):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP for native libofx integration")
    row = deposit_row(transaction)
    short_row = [row[FidelityCSVParser.columns.index(name)] for name in SHORT_COLUMNS]
    filename = csv_file([short_row], SHORT_COLUMNS)
    if footer:
        boilerplate = Path(__file__).parent / "fixtures" / "crypto" / "footer.txt"
        with open(filename, "a", encoding="utf-8", newline="") as stream:
            stream.write("\n" + boilerplate.read_text(encoding="utf-8"))
    statement = FidelityCSVParser(filename, balance_check="off").parse()
    output = tmp_path / "synthetic-crypto-deposit.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    result = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0
    assert "LibOFX ERROR" not in result.stderr
    callbacks = result.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 1
    assert "Total money amount: 0" in callbacks[0]
    assert MARKER in callbacks[0]
    assert "Quantity=0.12345678" in callbacks[0]
    assert "manually" in callbacks[0]
    assert statement.invest_lines[0].id in callbacks[0]


@pytest.mark.skipif(version("ofxstatement") != "0.9.3", reason="Production core only")
def test_production_crypto_deposit_requests_patched_core(csv_file, transaction):
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([deposit_row(transaction)])).parse()
    assert error.value.message == (
        "Crypto deposit review notes require the updated patched ofxstatement core "
        "with zero-value bank entry support"
    )

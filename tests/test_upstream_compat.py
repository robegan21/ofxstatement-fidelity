"""Regression coverage for upstream PRs 1/3/4 and zhou13/tmwoodruff formats."""

from decimal import Decimal
from xml.etree import ElementTree

import pytest
from ofxstatement import statement as core_statement
from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter

from ofxstatement_fidelity.plugin import FidelityCSVParser


@pytest.mark.parametrize(
    "action,detail",
    [
        ("CHECK RECEIVED (Cash)", "CREDIT"),
        ("TRANSFER OF ASSETS CHECK RECEIVED SYNTHETIC", "CREDIT"),
        ("FOREIGN TAX PAID SYNTHETIC", "DEBIT"),
        ("WIRE TRANSFER TO BANK SYNTHETIC", "DEBIT"),
        ("WIRE TRANSFER FROM SYNTHETIC", "CREDIT"),
        ("Electronic Funds Transfer Received SYNTHETIC", "CREDIT"),
        ("Check Paid # SYNTHETIC", "DEBIT"),
        ("DEBIT CARD PURCHASE SYNTHETIC", "DEBIT"),
        ("DEBIT CARD RETURN SYNTHETIC", "CREDIT"),
        ("BILL PAYMENT SYNTHETIC", "DEBIT"),
        ("CASH ADVANCE SYNTHETIC", "DEBIT"),
        ("ADJUST FEE CHARGED SYNTHETIC", "CREDIT"),
        ("TAX WITHHELD SYNTHETIC", "DEBIT"),
        ("ROLLOVER CASH SYNTHETIC", "CREDIT"),
        ("PART CONTRIB SYNTHETIC", "CREDIT"),
        ("Contributions", "CREDIT"),
        ("Withdrawals", "DEBIT"),
        ("JOURNALED SYNTHETIC", "OTHER"),
        ("TRANSFER OF ASSETS ACAT RECEIVE (Cash)", "XFER"),
        ("TRANSFER OF ASSETS ACAT RES.CREDIT (Cash)", "XFER"),
    ],
)
def test_upstream_cash_actions(csv_file, transaction, action, detail):
    if action == "CHECK RECEIVED (Cash)":
        transaction[10] = "100"  # A normal receipt; negative checks are reversals.
    transaction[1] = action
    transaction[2] = ""
    line = FidelityCSVParser(csv_file([transaction])).parse().invest_lines[0]
    assert line.trntype == "INVBANKTRAN"
    assert line.trntype_detailed == detail


@pytest.mark.parametrize(
    "action,detail",
    [
        ("SHORT-TERM CAP GAIN SYNTHETIC", "CGSHORT"),
        ("LONG-TERM CAP GAIN SYNTHETIC", "CGLONG"),
        ("IN LIEU OF FRX SHARE SPINOFF SYNTHETIC", "MISC"),
    ],
)
def test_upstream_security_income(csv_file, transaction, action, detail):
    transaction[1] = action
    line = FidelityCSVParser(csv_file([transaction])).parse().invest_lines[0]
    assert (line.trntype, line.trntype_detailed) == ("INCOME", detail)
    assert line.security_id == "SYNTH"


@pytest.mark.parametrize(
    "action,direction",
    [
        ("DISTRIBUTION SYNTHETIC", "IN"),
        ("TRANSFER OF ASSETS ACAT RECEIVE SYNTHETIC", "IN"),
        ("TRANSFER OF ASSETS ACAT DELIVER SYNTHETIC", "OUT"),
    ],
)
def test_security_transfers_require_capable_core(
    csv_file, transaction, action, direction
):
    transaction[1] = action
    transaction[10] = "0"
    parser = FidelityCSVParser(csv_file([transaction]))
    if not hasattr(core_statement, "INVEST_TRANSACTION_TFERACTION"):
        with pytest.raises(ParseError) as caught:
            parser.parse()
        assert "patched ofxstatement" in caught.value.message
        return
    statement = parser.parse()
    line = statement.invest_lines[0]
    assert (line.trntype, line.trntype_detailed) == ("TRANSFER", direction)
    assert line.units == Decimal("4")
    xml = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    assert root.findtext(".//TFERACTION") == direction


def test_core_redemption_is_a_security_sale(csv_file, transaction):
    transaction[1] = "REDEMPTION FROM CORE ACCOUNT SYNTHETIC"
    line = FidelityCSVParser(csv_file([transaction])).parse().invest_lines[0]
    assert (line.trntype, line.trntype_detailed) == ("SELLSTOCK", "SELL")


@pytest.mark.parametrize("action", ["YOU BOUGHT", "YOU SOLD", "REDEMPTION PAYOUT"])
@pytest.mark.parametrize("field", [1, 3])
def test_treasury_bills_require_capable_core(csv_file, transaction, action, field):
    transaction[1] = action + " SYNTHETIC"
    transaction[field] = (
        action + " " if field == 1 else ""
    ) + "UNITED STATES TREAS BILLS PRIVATE_REFERENCE"
    transaction[2], transaction[5], transaction[6] = "000000000", "98", "1000"
    transaction[10] = "-980" if action == "YOU BOUGHT" else "980"
    parser = FidelityCSVParser(csv_file([transaction]))
    if not hasattr(core_statement.InvestStatementLine, "accrued_interest"):
        with pytest.raises(ParseError) as caught:
            parser.parse()
        assert "updated patched ofxstatement" in caught.value.message
        assert caught.value.lineno == 2
        assert "PRIVATE" not in caught.value.message
    else:
        line = parser.parse().invest_lines[0]
        assert line.trntype == ("BUYDEBT" if action == "YOU BOUGHT" else "SELLDEBT")
        assert line.security_id_type == "CUSIP"


@pytest.mark.parametrize(
    "action",
    [
        "YOU BOUGHT",
        "YOU SOLD",
        "REDEMPTION PAYOUT",
        "INTEREST",
        "INTEREST as of 2040-06-30",
    ],
)
@pytest.mark.parametrize("field", [1, 3])
def test_treasury_notes_require_capable_core(csv_file, transaction, action, field):
    transaction[1] = action + " SYNTHETIC"
    transaction[field] = (action + " " if field == 1 else "") + (
        "UNITED STATES TREAS SER SYNTHETIC-A 4.80000% 12/31/2040 NTS NOTE"
    )
    transaction[2], transaction[5], transaction[6] = "000000042", "98", "1000"
    transaction[10] = "-980" if action == "YOU BOUGHT" else "980"
    if action.startswith("INTEREST"):
        transaction[5], transaction[6], transaction[10] = "", "0", "48"
    parser = FidelityCSVParser(csv_file([transaction]))
    if not hasattr(core_statement.InvestStatementLine, "accrued_interest"):
        with pytest.raises(ParseError) as caught:
            parser.parse()
        assert "updated patched ofxstatement" in caught.value.message
        assert caught.value.lineno == 2
    else:
        line = parser.parse().invest_lines[0]
        assert line.trntype == (
            "INCOME"
            if action.startswith("INTEREST")
            else "BUYDEBT" if action == "YOU BOUGHT" else "SELLDEBT"
        )
        assert line.security_id_type == "CUSIP"

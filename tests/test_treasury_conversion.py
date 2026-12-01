"""Treasury purchases quote per $100; redemption CSVs quote $1 per face dollar."""

import csv
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
from pathlib import Path
from xml.etree import ElementTree

import pytest
from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter
from ofxstatement.statement import InvestStatementLine

from ofxstatement_fidelity.plugin import FidelityCSVParser

HERE = Path(__file__).parent / "fixtures" / "treasury"
CORE_DETAILS = (
    "security_id_type",
    "security_type",
    "accrued_interest",
    "debt_sell_reason",
    "date_settle",
)


@pytest.fixture
def treasury_core():
    if not all(hasattr(InvestStatementLine, name) for name in CORE_DETAILS):
        pytest.skip("Treasury conversion requires the updated patched core")


def treasury_row(transaction, kind="NOTE", action="YOU BOUGHT"):
    description = (
        "UNITED STATES TREAS SER SYNTHETIC-A 4.80000% 12/31/2040 NTS NOTE"
        if kind == "NOTE"
        else "UNITED STATES TREAS BILLS ZERO CPN 0.00000% 12/31/2040 SYNTHETIC"
    )
    transaction[1] = action + " " + description + " (Cash)"
    transaction[2], transaction[3] = "000000042", description
    transaction[5], transaction[6] = "101.25", "2000"
    transaction[9], transaction[10] = "8", "-2033"
    return transaction


@pytest.mark.parametrize(
    "category,count,expected",
    [
        ("BILLS", 11, {"BUYDEBT": 7, "SELLDEBT": 4}),
        ("NOTES", 10, {"BUYDEBT": 2, "SELLDEBT": 2, "INCOME": 6}),
    ],
)
def test_full_treasury_fixture_or_clear_legacy_error(category, count, expected):
    filename = HERE / f"History_for_Account_SYNTHETIC_{category}.csv"
    parser = FidelityCSVParser(str(filename), balance_check="strict")
    if not all(hasattr(InvestStatementLine, name) for name in CORE_DETAILS):
        with pytest.raises(ParseError) as caught:
            parser.parse()
        assert "updated patched ofxstatement" in caught.value.message
        return
    statement = parser.parse()
    assert parser.balance_report.checked == count - 1
    assert parser.balance_report.mismatches == []
    assert len(statement.invest_lines) == count
    assert Counter(line.trntype for line in statement.invest_lines) == expected
    assert all(
        line.security_id_type == "CUSIP" and line.security_type == "DEBT"
        for line in statement.invest_lines
    )
    assert {line.debt_type for line in statement.invest_lines} == (
        {"ZERO"} if category == "BILLS" else {"COUPON"}
    )
    xml = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    assert root.find(".//STOCKINFO") is None
    assert len(root.findall(".//DEBTINFO")) == (4 if category == "BILLS" else 2)
    output_cash = D(0)
    for node in root.findall(".//INVTRANLIST/*"):
        if node.tag not in ("BUYDEBT", "SELLDEBT", "INCOME"):
            continue
        inner = (
            node.find("INVBUY")
            if node.tag == "BUYDEBT"
            else node.find("INVSELL") if node.tag == "SELLDEBT" else node
        )
        total = inner.findtext("TOTAL")
        assert total is not None
        accrued = D(node.findtext("ACCRDINT", "0"))
        output_cash += D(total) + (-accrued if node.tag == "BUYDEBT" else accrued)
    with filename.open(newline="") as stream:
        expected_cash = sum(
            (D(row["Amount ($)"]) for row in csv.DictReader(stream)), D(0)
        )
    assert output_cash == expected_cash


def test_note_purchase_keeps_principal_costs_interest_and_settlement_separate(
    treasury_core, csv_file, transaction
):
    row = treasury_row(transaction)
    row[7], row[8], row[10] = "5", "1", "-2039"
    statement = FidelityCSVParser(csv_file([row])).parse()
    line = statement.invest_lines[0]
    assert line.units == D("2000")
    assert line.unit_price == D("101.25")
    assert line.amount == D("-2031")
    assert line.fees == D("6")
    assert line.accrued_interest == D("8")
    assert line.date_settle == datetime(2026, 1, 5)
    xml = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    assert root.findtext(".//BUYDEBT/ACCRDINT") == "8.00"
    assert root.findtext(".//INVBUY/TOTAL") == "-2031.00"
    assert root.findtext(".//INVBUY/FEES") == "6.00000"
    assert root.findtext(".//INVTRAN/DTSETTLE") == "20260105"


@pytest.mark.parametrize(
    "action,reason", [("YOU SOLD", "SELL"), ("REDEMPTION PAYOUT", "MATURITY")]
)
@pytest.mark.parametrize("quantity", ["2000", "-2000"])
def test_note_sales_use_negative_face_units_and_correct_reason(
    treasury_core, csv_file, transaction, action, reason, quantity
):
    row = treasury_row(transaction, action=action)
    row[5], row[6], row[9], row[10] = "100", quantity, "0", "2000"
    line = FidelityCSVParser(csv_file([row])).parse().invest_lines[0]
    assert line.units == D("-2000")
    assert line.unit_price == D("100")
    assert line.amount == D("2000")
    assert line.debt_sell_reason == reason


@pytest.mark.parametrize("kind", ["BILL", "NOTE"])
@pytest.mark.parametrize("quantity", ["2000", "-2000"])
@pytest.mark.parametrize("with_charges", [False, True])
def test_one_dollar_redemption_quote_preserves_full_cash_payout(
    treasury_core, csv_file, transaction, kind, quantity, with_charges
):
    row = treasury_row(transaction, kind=kind, action="REDEMPTION PAYOUT")
    fees = D("6") if with_charges else D(0)
    accrued = D("8") if with_charges and kind == "NOTE" else D(0)
    raw_cash = D("2000") - fees + accrued
    row[5], row[6], row[10] = "1.00000", quantity, str(raw_cash)
    row[7], row[8] = ("5", "1") if with_charges else ("", "")
    row[9] = str(accrued) if accrued else ""
    statement = FidelityCSVParser(csv_file([row])).parse()
    line = statement.invest_lines[0]
    assert (line.trntype, line.debt_sell_reason) == ("SELLDEBT", "MATURITY")
    assert line.units == D("-2000")
    assert line.unit_price == D("100")
    assert line.amount == D("2000") - fees
    assert line.amount + (line.accrued_interest or D(0)) == raw_cash
    xml = OfxWriter(statement).toxml()
    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    total = root.findtext(".//INVSELL/TOTAL")
    price = root.findtext(".//INVSELL/UNITPRICE")
    assert total is not None and D(total) == D("2000") - fees
    assert price is not None and D(price) == D("100")
    assert D(total) + D(root.findtext(".//SELLDEBT/ACCRDINT", "0")) == raw_cash


def test_note_sale_separates_received_accrued_interest(
    treasury_core, csv_file, transaction
):
    row = treasury_row(transaction, action="YOU SOLD")
    row[7], row[8], row[10] = "5", "1", "2027"
    line = FidelityCSVParser(csv_file([row])).parse().invest_lines[0]
    assert line.amount == D("2019")
    assert line.accrued_interest == D("8")
    assert line.unit_price == D("101.25")


@pytest.mark.parametrize("action", ["INTEREST", "INTEREST as of 2040-06-30"])
def test_coupon_uses_posting_date_and_never_creates_units(
    treasury_core, csv_file, transaction, action
):
    row = treasury_row(transaction, action=action)
    row[5], row[6], row[9], row[10] = "", "0", "", "48"
    line = FidelityCSVParser(csv_file([row])).parse().invest_lines[0]
    assert (line.trntype, line.trntype_detailed) == ("INCOME", "INTEREST")
    assert line.date == datetime(2026, 1, 2)
    assert line.units is None and line.unit_price is None
    assert line.amount == D("48")


def test_trade_price_uses_cash_precision_instead_of_rounded_csv_quote(
    treasury_core, csv_file, transaction
):
    row = treasury_row(transaction, kind="BILL")
    row[5], row[6], row[9], row[10] = "98.77", "10000", "", "-9876.54"
    line = FidelityCSVParser(csv_file([row])).parse().invest_lines[0]
    assert line.unit_price == D("98.7654")
    assert line.amount == D("-9876.54")


@pytest.mark.parametrize(
    "field,value", [(2, "INVALID"), (6, "0"), (7, "-5"), (9, "-8"), (10, "2033")]
)
def test_invalid_treasury_values_fail_safely(
    treasury_core, csv_file, transaction, field, value
):
    row = treasury_row(transaction)
    row[field] = value
    with pytest.raises(ParseError) as caught:
        FidelityCSVParser(csv_file([row])).parse()
    assert caught.value.lineno == 2
    assert "000000042" not in caught.value.message


def test_older_patched_core_requests_update_before_parsing(
    treasury_core, monkeypatch, csv_file, transaction
):
    monkeypatch.delattr(InvestStatementLine, "accrued_interest")
    row = treasury_row(transaction)
    with pytest.raises(ParseError) as caught:
        FidelityCSVParser(csv_file([row])).parse()
    assert "updated patched ofxstatement" in caught.value.message


def test_treasury_ids_survive_overlapping_exports(treasury_core, csv_file):
    filename = HERE / "History_for_Account_SYNTHETIC_BILLS.csv"
    with filename.open(newline="") as stream:
        data = list(csv.reader(stream))
    full = FidelityCSVParser(str(filename), account="SYNTHETIC").parse()
    subset = FidelityCSVParser(
        csv_file([data[1]], header=data[0]), account="SYNTHETIC"
    ).parse()
    assert subset.invest_lines[0].id in {line.id for line in full.invest_lines}


@pytest.mark.parametrize("action", ["UNKNOWN SYNTHETIC", "TRANSFERRED FROM SYNTHETIC"])
def test_unverified_treasury_actions_do_not_fall_back_to_cash(
    treasury_core, csv_file, transaction, action
):
    row = treasury_row(transaction, action=action)
    with pytest.raises(ParseError):
        FidelityCSVParser(csv_file([row])).parse()

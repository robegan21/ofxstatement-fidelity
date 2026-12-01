import pytest
from decimal import Decimal

from ofxstatement.exceptions import ParseError
from ofxstatement_fidelity.plugin import FidelityCSVParser


@pytest.mark.parametrize("quantity_first", [False, True])
def test_price_and_quantity_follow_headers(csv_file, transaction, quantity_first):
    header = [
        "Run Date",
        "Action",
        "Symbol",
        "Description",
        "Type",
        "Price ($)",
        "Quantity",
        "Commission ($)",
        "Fees ($)",
        "Accrued Interest ($)",
        "Amount ($)",
        "Cash Balance ($)",
        "Settlement Date",
    ]
    if quantity_first:
        header[5], header[6] = header[6], header[5]
        transaction[5], transaction[6] = transaction[6], transaction[5]
    statement = FidelityCSVParser(csv_file([transaction], header)).parse()
    line = statement.invest_lines[0]
    assert line.units == Decimal("4")
    assert line.unit_price == Decimal("25")


def test_reordered_header_aliases(csv_file, transaction):
    header = [
        "Run Date",
        "Action",
        "Symbol",
        "Description",
        "Type",
        "Price",
        "Quantity",
        "Commission",
        "Fees",
        "Accrued Interest",
        "Amount",
        "Cash Balance",
        "Settlement Date",
    ]
    statement = FidelityCSVParser(
        csv_file([list(reversed(transaction))], list(reversed(header)))
    ).parse()
    assert statement.invest_lines[0].amount == Decimal("-100")


@pytest.mark.parametrize("bad_header", ["missing", "duplicate"])
def test_rejects_ambiguous_headers(csv_file, transaction, bad_header):
    header = [
        "Run Date",
        "Action",
        "Symbol",
        "Description",
        "Type",
        "Price",
        "Quantity",
        "Commission",
        "Fees",
        "Accrued Interest",
        "Amount",
        "Cash Balance",
        "Settlement Date",
    ]
    header[6] = "Price" if bad_header == "duplicate" else "Unknown"
    with pytest.raises(ParseError) as caught:
        FidelityCSVParser(csv_file([transaction], header)).parse()
    assert caught.value.lineno == 1
    assert "header" in caught.value.message.lower()

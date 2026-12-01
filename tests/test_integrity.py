import pytest
from decimal import Decimal

from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter
from ofxstatement.ui import UI
from ofxstatement_fidelity.plugin import FidelityPlugin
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


@pytest.mark.parametrize(
    "defect",
    ["date", "extra", "truncated", "settlement", "unknown", "amount", "nan", "empty"],
)
def test_bad_transactions_fail_with_safe_line_number(csv_file, transaction, defect):
    bad = transaction.copy()
    if defect == "date":
        bad[0] = "INVALID_PRIVATE_DATE"
    elif defect == "extra":
        bad.append("PRIVATE_EXTRA")
    elif defect == "truncated":
        bad = bad[:-1]
    elif defect == "settlement":
        bad[12] = "PRIVATE_SETTLEMENT"
    elif defect == "unknown":
        bad[1] = "PRIVATE_UNKNOWN_ACTION"
    elif defect == "amount":
        bad[10] = "PRIVATE_INVALID_NUMBER"
    elif defect == "nan":
        bad[10] = "NaN"
    else:
        bad[10] = ""
    with pytest.raises(ParseError) as caught:
        FidelityCSVParser(csv_file([transaction, bad])).parse()
    assert caught.value.lineno == 3
    assert "PRIVATE" not in caught.value.message


def test_requires_header(csv_file, transaction):
    with pytest.raises(ParseError):
        FidelityCSVParser(csv_file([transaction], header=[])).parse()


@pytest.mark.parametrize("date", ["01/02/2026", "01-02-2026", "01/02/26", "01-02-26"])
def test_supported_fidelity_date_formats(csv_file, transaction, date):
    transaction[0] = date
    transaction[12] = date
    line = FidelityCSVParser(csv_file([transaction])).parse().invest_lines[0]
    assert (line.date.year, line.date.month, line.date.day) == (2026, 1, 2)


@pytest.mark.parametrize("index", [5, 6, 7, 8, 9, 10, 11])
def test_rejects_nonfinite_in_every_numeric_column(csv_file, transaction, index):
    transaction[index] = "Infinity"
    with pytest.raises(ParseError):
        FidelityCSVParser(csv_file([transaction])).parse()


def test_optional_numeric_placeholders(csv_file, transaction):
    for index in (7, 8, 9, 11):
        transaction[index] = "--"
    statement = FidelityCSVParser(csv_file([transaction])).parse()
    assert statement.invest_lines[0].amount == Decimal("-100")


def test_malformed_csv_has_safe_parse_error(csv_file, transaction):
    filename = csv_file([transaction])
    with open(filename, "a") as stream:
        stream.write('"PRIVATE_UNCLOSED_QUOTE')
    with pytest.raises(ParseError) as caught:
        FidelityCSVParser(filename).parse()
    assert "PRIVATE" not in caught.value.message


@pytest.mark.parametrize("action", ["YOU BOUGHT SYNTHETIC", "YOU SOLD SYNTHETIC"])
@pytest.mark.parametrize(
    "commission,fees,total", [("5", "1", "6"), ("5", "", "5"), ("", "1", "1")]
)
def test_trade_costs_preserve_commission(
    csv_file, transaction, action, commission, fees, total
):
    transaction[1] = action
    transaction[7], transaction[8] = commission, fees
    statement = FidelityCSVParser(csv_file([transaction])).parse()
    assert statement.invest_lines[0].fees == Decimal(total)
    xml = OfxWriter(statement).toxml()
    from xml.etree import ElementTree

    root = ElementTree.fromstring(xml[xml.index("<OFX>") :])
    fee_text = root.findtext(".//FEES")
    total_text = root.findtext(".//TOTAL")
    assert fee_text is not None and Decimal(fee_text) == Decimal(total)
    assert total_text is not None and Decimal(total_text) == Decimal("-100")


def test_account_columns_and_configured_identity(csv_file, transaction):
    header = list(FidelityCSVParser.columns) + ["Account", "Account Number"]
    filename = csv_file([transaction + ["Synthetic account", "SOURCE_ACCOUNT"]], header)
    statement = FidelityCSVParser(filename).parse()
    assert statement.account_id == "SOURCE_ACCOUNT"
    plugin = FidelityPlugin(UI(), {"account": "LEDGER_ACCOUNT", "currency": "CAD"})
    configured = plugin.get_parser(filename).parse()
    assert configured.account_id == "LEDGER_ACCOUNT"
    assert configured.currency == "CAD"
    assert configured.invest_lines[0].id != statement.invest_lines[0].id


def test_multiple_source_accounts_cannot_be_merged(csv_file, transaction):
    header = list(FidelityCSVParser.columns) + ["Account Number"]
    filename = csv_file(
        [transaction + ["SOURCE_A"], transaction + ["SOURCE_B"]], header
    )
    with pytest.raises(ParseError) as caught:
        FidelityCSVParser(filename).parse()
    assert caught.value.lineno == 3
    assert "multiple" in caught.value.message.lower()


def test_parser_reuse_does_not_duplicate_transactions(csv_file, transaction):
    parser = FidelityCSVParser(csv_file([transaction]))
    first = parser.parse()
    first_ids = [line.id for line in first.invest_lines]
    second = parser.parse()
    assert len(second.invest_lines) == 1
    assert [line.id for line in second.invest_lines] == first_ids


def test_invalid_xml_text_is_rejected_before_serialization(csv_file, transaction):
    transaction[1] = "YOU BOUGHT PRIVATE\x00INVALID_XML"
    with pytest.raises(ParseError) as caught:
        FidelityCSVParser(csv_file([transaction])).parse()
    assert "PRIVATE" not in caught.value.message

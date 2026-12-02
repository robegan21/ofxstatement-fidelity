"""Footer metadata must not disguise or truncate transaction records."""

import csv
from pathlib import Path

import pytest
from ofxstatement.exceptions import ParseError

from ofxstatement_fidelity.plugin import FidelityCSVParser

FOOTER = Path(__file__).parent / "fixtures" / "crypto" / "footer.txt"
START = (
    "The data and information in this spreadsheet is provided to you solely "
    "for your use and is not for distribution. The spreadsheet is provided for"
)


def append_text(filename, text):
    with open(filename, "a", encoding="utf-8", newline="") as stream:
        stream.write("\n" + text + "\n")


@pytest.mark.parametrize("short", [False, True])
def test_complete_crypto_footer_preserves_transactions_and_ids(
    csv_file, transaction, short
):
    columns = [
        name
        for name in FidelityCSVParser.columns
        if not short or name not in FidelityCSVParser.optional_columns
    ]
    row = [transaction[FidelityCSVParser.columns.index(name)] for name in columns]
    filename = csv_file([row], columns)
    baseline = FidelityCSVParser(filename).parse()
    append_text(filename, FOOTER.read_text(encoding="utf-8"))
    converted = FidelityCSVParser(filename).parse()
    assert len(converted.invest_lines) == 1
    assert converted.start_date == baseline.start_date
    assert converted.end_date == baseline.end_date
    assert converted.invest_lines[0].id == baseline.invest_lines[0].id
    assert converted.invest_lines[0].amount == baseline.invest_lines[0].amount
    assert converted.invest_lines[0].memo == transaction[1]


@pytest.mark.parametrize(
    "row,reason",
    [
        (["03/29/2040"], "Transaction column count differs from header"),
        (["2040-03-29"], "Transaction column count differs from header"),
        (["2040.03.29"], "Transaction column count differs from header"),
        (["1234567"], "Transaction column count differs from header"),
        (["0000042.1.0.9"], "Transaction column count differs from header"),
        (
            ["0000042.1.0", "PRIVATE_EXTRA"],
            "Transaction column count differs from header",
        ),
    ],
)
def test_footer_does_not_hide_truncated_or_unrecognized_records(
    csv_file, transaction, row, reason
):
    filename = csv_file([transaction, [START], row])
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(filename).parse()
    assert error.value.lineno == 4
    assert error.value.message == reason


def test_numeric_reference_without_disclaimer_is_still_an_error(csv_file, transaction):
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([transaction, ["0000042.1.0"]])).parse()
    assert error.value.lineno == 3
    assert error.value.message == "Transaction column count differs from header"


def test_footer_does_not_hide_a_full_width_bad_transaction(csv_file, transaction):
    bad = transaction.copy()
    bad[0] = "0000042.1.0"
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([transaction, [START], bad])).parse()
    assert error.value.lineno == 4
    assert error.value.message == "Invalid date field: Run Date"


def test_valid_data_after_footer_is_not_silently_skipped(csv_file, transaction):
    filename = csv_file([transaction])
    append_text(filename, FOOTER.read_text(encoding="utf-8"))
    later = transaction.copy()
    later[0] = "01/03/2026"
    with open(filename, "a", encoding="utf-8", newline="") as stream:
        csv.writer(stream).writerow(later)
    statement = FidelityCSVParser(filename).parse()
    assert len(statement.invest_lines) == 2
    assert len({line.id for line in statement.invest_lines}) == 2


def test_data_resets_footer_context(csv_file, transaction):
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(
            csv_file([transaction, [START], transaction, ["0000042.1.0"]])
        ).parse()
    assert error.value.lineno == 5
    assert error.value.message == "Transaction column count differs from header"


def test_new_header_resets_footer_context(csv_file, transaction):
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(
            csv_file(
                [transaction, [START], list(FidelityCSVParser.columns), ["0000042.1.0"]]
            )
        ).parse()
    assert error.value.lineno == 5
    assert error.value.message == "Transaction column count differs from header"


def test_disclaimer_cannot_replace_required_header(csv_file):
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([[START], ["0000042.1.0"]], header=[])).parse()
    assert error.value.message == "Missing CSV header"


def test_malformed_csv_after_footer_is_still_reported(csv_file, transaction):
    filename = csv_file([transaction, [START]])
    append_text(filename, '"PRIVATE_UNCLOSED_QUOTE')
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(filename).parse()
    assert error.value.message == "Malformed CSV record"
    assert "PRIVATE" not in str(error.value)

"""Five-column employer-plan exports must preserve units and avoid fake cash."""

import csv
import os
from pathlib import Path
import subprocess
from decimal import Decimal
from xml.etree import ElementTree

import pytest
from ofxstatement import statement as core
from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter

from ofxstatement_fidelity.plugin import FidelityCSVParser

HEADER = ["Date", "Investment", "Transaction Type", "Shares/Unit", "Amount ($)"]
SUPPORTED = (
    hasattr(core.InvestStatementLine, "security_name")
    and hasattr(core.InvestStatementLine, "units_precision")
    and "BUYOTHER" in core.INVEST_TRANSACTION_TYPES
)
PATCHED = pytest.mark.skipif(not SUPPORTED, reason="NetBenefits requires updated core")


def records():
    fixture = (
        Path(__file__).parent
        / "fixtures"
        / "netbenefits"
        / "History_for_Account_SYNTHETIC_NETBENEFITS.csv"
    )
    with fixture.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[0] == HEADER
    return rows[1:]


def xml_root(statement):
    text = OfxWriter(statement).toxml()
    return ElementTree.fromstring(text[text.index("<OFX>") :])


@PATCHED
def test_all_confirmed_types_preserve_units_and_keep_cash_flat(csv_file, caplog):
    parser = FidelityCSVParser(csv_file(records(), HEADER), balance_check="strict")
    statement = parser.parse()
    assert len(statement.invest_lines) == 8
    buys = [line for line in statement.invest_lines if line.trntype == "BUYOTHER"]
    sells = [line for line in statement.invest_lines if line.trntype == "SELLOTHER"]
    assert len(buys) == len(sells) == 2
    assert sum((line.amount for line in statement.invest_lines), Decimal(0)) == 0
    assert sorted(line.amount for line in buys) == [Decimal("-123.45"), Decimal("-100")]
    assert sorted(line.amount for line in sells) == [Decimal("5"), Decimal("100")]
    credit = next(
        line for line in statement.invest_lines if line.trntype_detailed == "CREDIT"
    )
    fee = next(
        line for line in statement.invest_lines if line.trntype_detailed == "FEE"
    )
    assert credit.amount == Decimal("123.45")
    assert "FIDELITY_REVIEW CONTRIBUTION_SOURCE" in credit.memo
    assert fee.amount == Decimal("-5")
    notes = [
        line for line in statement.invest_lines if line.trntype_detailed == "OTHER"
    ]
    assert len(notes) == 2
    assert all(line.amount == 0 for line in notes)
    assert all("FIDELITY_REVIEW NETBENEFITS_GAIN_LOSS" in line.memo for line in notes)
    assert any("7.50" in line.memo for line in notes)
    assert all(not line.fees for line in statement.invest_lines)
    assert parser.balance_report.checked == 0
    assert not parser.balance_report.mismatches
    for secret in (
        "SYNTHETIC GLOBAL",
        "SYNTHETIC STABLE",
        "123.45",
        "7.50",
        "1.23456789",
    ):
        assert secret not in caplog.text

    root = xml_root(statement)
    assert root.find(".//STOCKINFO") is None
    assert root.find(".//TICKER") is None
    assert root.find(".//AVAILCASH") is None
    assert len(root.findall(".//OTHERINFO")) == 2
    assert {node.text for node in root.findall(".//OTHERINFO/SECINFO/SECNAME")} == {
        "SYNTHETIC GLOBAL FUND",
        "SYNTHETIC STABLE FUND",
    }
    assert all(node.text == "OTHER" for node in root.findall(".//SECID/UNIQUEIDTYPE"))
    assert "1.23456789" in [node.text for node in root.findall(".//UNITS")]
    assert len({line.id for line in statement.invest_lines}) == 8


@PATCHED
def test_ids_and_fund_ids_survive_order_overlap_and_numeric_formatting(csv_file):
    source = records()
    first = FidelityCSVParser(csv_file(source, HEADER)).parse()
    subset = [row.copy() for row in source[:2]]
    subset[0][3:5] = ["1.234567890", "123.450"]
    second = FidelityCSVParser(csv_file(list(reversed(subset)), HEADER)).parse()
    assert {line.id for line in second.invest_lines}.issubset(
        {line.id for line in first.invest_lines}
    )
    assert {line.security_id for line in second.invest_lines if line.security_id} == {
        line.security_id for line in first.invest_lines if line.security_id
    }
    other = FidelityCSVParser(
        csv_file(source, HEADER), account="DIFFERENT_PLAN"
    ).parse()
    assert not {line.id for line in first.invest_lines} & {
        line.id for line in other.invest_lines
    }
    assert not {line.security_id for line in first.invest_lines if line.security_id} & {
        line.security_id for line in other.invest_lines if line.security_id
    }


@PATCHED
def test_reordered_header_preamble_and_repeated_rows(csv_file):
    row = records()[0]
    filename = csv_file(
        [list(reversed(row)), list(reversed(row))], list(reversed(HEADER))
    )
    content = Path(filename).read_text(encoding="utf-8-sig")
    Path(filename).write_text(
        "Plan name:,SYNTHETIC EMPLOYER PLAN\nDate Range,01/01/2040 - 12/31/2040\n\n"
        + content,
        encoding="utf-8-sig",
    )
    statement = FidelityCSVParser(filename).parse()
    assert len(statement.invest_lines) == 4
    assert len({line.id for line in statement.invest_lines}) == 4


@pytest.mark.parametrize(
    "index,value,message",
    [
        (0, "PRIVATE_DATE", "Invalid date field: Date"),
        (1, "", "Missing required field: Investment"),
        (2, "PRIVATE_TYPE", "Unsupported NetBenefits transaction type"),
        (3, "NaN", "Invalid numeric field: Shares/Unit"),
        (4, "Infinity", "Invalid numeric field: Amount"),
    ],
)
def test_invalid_netbenefits_fields_fail_privately(csv_file, index, value, message):
    row = records()[0]
    row[index] = value
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row], HEADER)).parse()
    assert error.value.message == message
    assert error.value.lineno == 2
    assert "PRIVATE" not in str(error.value)


@PATCHED
@pytest.mark.parametrize(
    "row",
    [
        ["01/01/2040", "SYNTHETIC", "Contributions", "-1", "10"],
        ["01/01/2040", "SYNTHETIC", "ADMINISTRATIVE FEES", "1", "10"],
        ["01/01/2040", "SYNTHETIC", "Exchanges", "1", "-10"],
        ["01/01/2040", "SYNTHETIC", "Realized Gain/Loss", "1", "10"],
    ],
)
def test_unconfirmed_sign_and_unit_combinations_fail(csv_file, row):
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row], HEADER)).parse()
    assert error.value.message == "Unconfirmed NetBenefits unit/amount convention"


@pytest.mark.parametrize("defect", ["duplicate", "unknown", "missing", "width"])
def test_netbenefits_header_and_width_remain_strict(csv_file, defect):
    header, row = HEADER.copy(), records()[0]
    if defect == "duplicate":
        header[-1] = "Shares/Unit"
    elif defect == "unknown":
        header += ["PRIVATE_EXTRA"]
        row += [""]
    elif defect == "missing":
        del header[3]
        del row[3]
    else:
        row += [""]
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row], header)).parse()
    assert error.value.message == (
        "NetBenefits transaction column count differs from header"
        if defect == "width"
        else "Invalid or ambiguous NetBenefits CSV header"
    )


@PATCHED
def test_unmatched_exchange_gets_a_note_without_invented_balancing_cash(
    csv_file, caplog
):
    statement = FidelityCSVParser(csv_file([records()[2]], HEADER)).parse()
    assert len(statement.invest_lines) == 1
    assert statement.invest_lines[0].units == Decimal("-4")
    assert "FIDELITY_REVIEW NETBENEFITS_EXCHANGE" in statement.invest_lines[0].memo
    assert "FIDELITY_REVIEW NETBENEFITS_EXCHANGE" in caplog.text


def test_netbenefits_requires_stable_account_when_filename_has_no_identity(csv_file):
    filename = Path(csv_file([records()[0]], HEADER))
    renamed = filename.with_name("transactions.csv")
    filename.rename(renamed)
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(str(renamed)).parse()
    assert (
        error.value.message
        == "NetBenefits conversion requires a configured account identifier"
    )


@pytest.mark.skipif(SUPPORTED, reason="Older core only")
def test_netbenefits_reports_core_capability_requirement(csv_file):
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([records()[0]], HEADER)).parse()
    assert error.value.message == (
        "NetBenefits conversion requires the updated patched ofxstatement core "
        "with named OTHER investments and unit precision support"
    )


@PATCHED
def test_native_parser_receives_all_expanded_rows_and_named_funds(csv_file, tmp_path):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP for native libofx integration")
    statement = FidelityCSVParser(csv_file(records(), HEADER)).parse()
    output = tmp_path / "synthetic-netbenefits.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    result = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0
    assert "LibOFX ERROR" not in result.stderr
    callbacks = result.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 8
    for line in statement.invest_lines:
        assert line.id in result.stdout
    for callback in callbacks:
        if "Unique ID of the security being traded:" in callback:
            assert "Name of the security: SYNTHETIC" in callback
    root = xml_root(statement)
    assert "1.23456789" in [node.text for node in root.findall(".//UNITS")]


@PATCHED
def test_subcent_movement_is_not_silently_rounded(csv_file):
    row = records()[0]
    row[4] = "123.451"
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row], HEADER)).parse()
    assert (
        error.value.message
        == "NetBenefits unit movements require cent-precision Amount"
    )


@PATCHED
def test_excessive_unit_precision_fails_without_rounding(csv_file):
    row = records()[0]
    row[3] = "0.0000000000000000001"
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row], HEADER)).parse()
    assert error.value.message == "Shares/Unit precision exceeds supported limit"


@PATCHED
def test_netbenefits_rejects_additional_sections_and_mixed_schemas(
    csv_file, transaction
):
    for rows, header, message in [
        (
            [records()[0], HEADER, records()[1]],
            HEADER,
            "Multiple NetBenefits sections require separate conversion",
        ),
        (
            [transaction, HEADER, records()[0]],
            list(FidelityCSVParser.columns),
            "Cannot mix Fidelity CSV schemas",
        ),
        (
            [records()[0], ["Plan name:", "DIFFERENT PLAN"]],
            HEADER,
            "Multiple NetBenefits sections require separate conversion",
        ),
    ]:
        with pytest.raises(ParseError) as error:
            FidelityCSVParser(csv_file(rows, header)).parse()
        assert error.value.message == message


@PATCHED
def test_realized_gain_loss_stays_a_note_without_security_or_income(csv_file):
    statement = FidelityCSVParser(csv_file([records()[4]], HEADER)).parse()
    root = xml_root(statement)
    assert root.find(".//INCOME") is None
    assert root.find(".//SECID") is None
    assert root.findtext(".//TRNAMT") == "0.00"


@PATCHED
def test_gnu_cash_import_memo_keeps_special_characters(csv_file):
    row = records()[0]
    row[1] = "SYNTHETIC A & B <PLAN>"
    root = xml_root(FidelityCSVParser(csv_file([row], HEADER)).parse())
    assert root.findtext(".//OTHERINFO/SECINFO/SECNAME") == row[1]


@PATCHED
def test_one_sided_exchange_is_flagged_even_within_rounding_tolerance(csv_file):
    row = records()[2]
    row[3:5] = ["-0.001", "-0.01"]
    statement = FidelityCSVParser(csv_file([row], HEADER)).parse()
    assert "FIDELITY_REVIEW NETBENEFITS_EXCHANGE" in statement.invest_lines[0].memo


@PATCHED
@pytest.mark.parametrize("action", ["Dividend", "DIVIDEND", "Dividends"])
@pytest.mark.parametrize("shares,amount", [("0.125", "0.50"), ("0.12345678", "2.50")])
def test_dividend_reinvests_income_without_residual_cash(
    csv_file, caplog, action, shares, amount
):
    row = ["10/30/2040", "SYNTHETIC DIVIDEND FUND", action, shares, amount]
    statement = FidelityCSVParser(csv_file([row], HEADER)).parse()
    assert len(statement.invest_lines) == 2
    income = next(line for line in statement.invest_lines if line.trntype == "INCOME")
    purchase = next(
        line for line in statement.invest_lines if line.trntype == "BUYOTHER"
    )
    assert income.trntype_detailed == "DIV"
    assert income.amount == Decimal(amount)
    assert income.units is None and income.unit_price is None
    assert purchase.amount == -Decimal(amount)
    assert purchase.units == Decimal(shares)
    assert income.security_id == purchase.security_id
    assert income.security_name == purchase.security_name == row[1]
    assert income.security_type == purchase.security_type == "OTHER"
    assert income.id != purchase.id
    assert all(not line.fees for line in statement.invest_lines)
    assert sum((line.amount for line in statement.invest_lines), Decimal(0)) == 0
    assert "CONTRIBUTION_SOURCE" not in caplog.text
    assert "SYNTHETIC DIVIDEND FUND" not in caplog.text
    root = xml_root(statement)
    assert root.findtext(".//INCOME/INCOMETYPE") == "DIV"
    assert Decimal(root.findtext(".//INCOME/TOTAL")) == Decimal(amount)
    assert root.find(".//INCOME/UNITS") is None
    assert root.find(".//INCOME/UNITPRICE") is None
    assert root.find(".//INVBANKTRAN") is None
    assert Decimal(root.findtext(".//BUYOTHER/INVBUY/UNITS")) == Decimal(shares)
    assert Decimal(root.findtext(".//BUYOTHER/INVBUY/TOTAL")) == -Decimal(amount)
    assert len(root.findall(".//OTHERINFO")) == 1


@PATCHED
@pytest.mark.parametrize(
    "shares,amount", [("0", "0.50"), ("-0.125", "-0.50"), ("0.125", "-0.50")]
)
def test_unconfirmed_dividend_shapes_do_not_invent_movements(csv_file, shares, amount):
    row = ["10/30/2040", "SYNTHETIC DIVIDEND FUND", "Dividend", shares, amount]
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row], HEADER)).parse()
    assert error.value.message == "Unconfirmed NetBenefits unit/amount convention"


@PATCHED
def test_adding_dividend_does_not_change_existing_netbenefits_ids(csv_file):
    original = records()
    first = FidelityCSVParser(csv_file(original, HEADER)).parse()
    dividend = ["10/30/2040", original[0][1], "Dividend", "0.125", "0.50"]
    second = FidelityCSVParser(csv_file([dividend] + original, HEADER)).parse()
    assert {line.id for line in first.invest_lines}.issubset(
        {line.id for line in second.invest_lines}
    )
    fund_ids = {line.security_id for line in first.invest_lines if line.security_id}
    assert {
        line.security_id for line in second.invest_lines if line.security_id
    } == fund_ids


@PATCHED
def test_native_parser_reads_dividend_income_and_reinvestment(csv_file, tmp_path):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP for native libofx integration")
    row = ["10/30/2040", "SYNTHETIC DIVIDEND FUND", "Dividend", "0.125", "0.50"]
    statement = FidelityCSVParser(csv_file([row], HEADER)).parse()
    output = tmp_path / "synthetic-netbenefits-dividend.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    parsed = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert parsed.returncode == 0
    assert "LibOFX ERROR" not in parsed.stderr
    callbacks = parsed.stdout.split("ofx_proc_transaction():")[1:]
    assert len(callbacks) == 2
    assert any("Investment transaction type: INCOME" in block for block in callbacks)
    assert any("Investment transaction type: BUYOTHER" in block for block in callbacks)
    assert all(
        "Name of the security: SYNTHETIC DIVIDEND FUND" in block for block in callbacks
    )
    assert all(line.id in parsed.stdout for line in statement.invest_lines)


@pytest.mark.skipif(SUPPORTED, reason="Older core only")
def test_dividend_does_not_bypass_netbenefits_core_requirement(csv_file):
    row = ["10/30/2040", "SYNTHETIC DIVIDEND FUND", "Dividend", "0.125", "0.50"]
    with pytest.raises(ParseError) as error:
        FidelityCSVParser(csv_file([row], HEADER)).parse()
    assert error.value.message == (
        "NetBenefits conversion requires the updated patched ofxstatement core "
        "with named OTHER investments and unit precision support"
    )

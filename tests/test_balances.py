"""Balance checks corroborate converted cash flows without inventing margin debt."""

import logging

import pytest
from ofxstatement.exceptions import ParseError
from ofxstatement.ui import UI

from ofxstatement_fidelity.plugin import FidelityPlugin
from ofxstatement_fidelity.plugin import FidelityCSVParser
from ofxstatement import statement as core_statement


def cash_row(date, amount, balance, account_type="Cash", settlement=""):
    action = "DIRECT DEBIT" if amount.startswith("-") else "DIRECT DEPOSIT"
    return [
        date,
        action + " PRIVATE_SOURCE",
        "",
        "SYNTHETIC",
        account_type,
        "",
        "",
        "",
        "",
        "",
        amount,
        balance,
        settlement,
    ]


def parse_rows(csv_file, rows, mode="strict", tolerance="0.01"):
    parser = FidelityPlugin(
        UI(), {"balance_check": mode, "balance_tolerance": tolerance}
    ).get_parser(csv_file(rows))
    parser.parse()
    return parser


@pytest.mark.parametrize("newest_first", [True, False])
def test_balances_follow_chronological_cash_flow(csv_file, newest_first):
    rows = [cash_row("01/01/2026", "100", "1000"), cash_row("01/02/2026", "-30", "970")]
    parser = parse_rows(csv_file, list(reversed(rows)) if newest_first else rows)
    assert parser.balance_report.checked == 1
    assert parser.balance_report.mismatches == []
    assert parser.balance_report.rounding == 0


def test_strict_balance_mismatch_has_safe_source_line_numbers(csv_file):
    rows = [
        cash_row("01/02/2026", "-300", "970"),
        cash_row("01/01/2026", "100", "1000"),
    ]
    with pytest.raises(ParseError) as caught:
        parse_rows(csv_file, rows)
    assert caught.value.lineno == 2
    assert "balance" in caught.value.message.lower()
    assert "PRIVATE" not in caught.value.message
    assert "1000" not in caught.value.message and "970" not in caught.value.message


def test_default_warns_and_keeps_transaction_data(csv_file, caplog):
    rows = [
        cash_row("01/02/2026", "-300", "970"),
        cash_row("01/01/2026", "100", "1000"),
    ]
    parser = FidelityPlugin(UI(), {}).get_parser(csv_file(rows))
    with caplog.at_level(logging.WARNING):
        statement = parser.parse()
    assert len(statement.invest_lines) == 2
    assert len(parser.balance_report.mismatches) == 1
    assert "Cash balance mismatch" in caplog.text
    assert "PRIVATE" not in caplog.text and "970" not in caplog.text


@pytest.mark.parametrize("balance", ["970", "970.01", "969.99"])
def test_one_cent_rounding_tolerance_is_absolute(csv_file, balance):
    parser = parse_rows(
        csv_file,
        [cash_row("01/01/2026", "100", "1000"), cash_row("01/02/2026", "-30", balance)],
    )
    assert parser.balance_report.checked == 1
    assert parser.balance_report.rounding == (balance != "970")


def test_large_balance_does_not_hide_material_errors(csv_file):
    with pytest.raises(ParseError):
        parse_rows(
            csv_file,
            [
                cash_row("01/01/2026", "100", "1000000000"),
                cash_row("01/02/2026", "-30", "999999971"),
            ],
        )


def test_tolerance_is_configurable(csv_file):
    rows = [
        cash_row("01/01/2026", "100", "1000"),
        cash_row("01/02/2026", "-30", "970.02"),
    ]
    with pytest.raises(ParseError):
        parse_rows(csv_file, rows)
    assert parse_rows(csv_file, rows, tolerance="0.02").balance_report.checked == 1


@pytest.mark.parametrize("account_type", ["Cash", "Margin"])
def test_signed_negative_balances_include_debit_transitions(csv_file, account_type):
    rows = [
        cash_row("01/01/2026", "100", "20", account_type),
        cash_row("01/02/2026", "-50", "-30", account_type),
        cash_row("01/03/2026", "10", "-20", account_type),
    ]
    parser = parse_rows(csv_file, rows)
    assert parser.balance_report.checked == 2
    assert parser.balance_report.mismatches == []


def test_separate_margin_funding_is_unverified_instead_of_mismatch(csv_file):
    rows = [
        cash_row("01/01/2026", "100", "0"),
        cash_row("01/02/2026", "-500", "0", "Margin"),
        cash_row("01/03/2026", "10", "10"),
    ]
    report = parse_rows(csv_file, rows).balance_report
    assert report.checked == 1 and report.mismatches == []
    assert any(issue.reason == "margin" for issue in report.unverified)


def test_known_amounts_bridge_missing_balance_cells(csv_file):
    rows = [
        cash_row("01/01/2026", "100", "1000"),
        cash_row("01/02/2026", "-20", "--"),
        cash_row("01/03/2026", "10", "990"),
    ]
    report = parse_rows(csv_file, rows).balance_report
    assert report.checked == 1 and report.mismatches == []


@pytest.mark.parametrize("marker", ["Processing", "pending", "UNSETTLED"])
def test_processing_balances_break_the_check_without_dropping_rows(csv_file, marker):
    rows = [
        cash_row("01/01/2026", "100", "1000"),
        cash_row("01/02/2026", "-20", marker),
        cash_row("01/03/2026", "10", "5000"),
    ]
    parser = parse_rows(csv_file, rows)
    assert len(parser.statement.invest_lines) == 3
    assert parser.balance_report.checked == 0
    assert parser.balance_report.mismatches == []
    assert any(issue.reason == "pending" for issue in parser.balance_report.unverified)


def test_missing_balances_never_claim_reconciliation(csv_file):
    report = parse_rows(
        csv_file,
        [cash_row("01/01/2026", "100", "--"), cash_row("01/02/2026", "-30", "")],
    ).balance_report
    assert report.checked == 0 and report.mismatches == []
    assert report.unverified


def test_same_day_order_mismatch_is_unverified(csv_file):
    report = parse_rows(
        csv_file,
        [cash_row("01/01/2026", "-30", "970"), cash_row("01/01/2026", "100", "5000")],
    ).balance_report
    assert report.mismatches == []
    assert any(issue.reason == "same_day_order" for issue in report.unverified)


def test_settlement_order_mismatch_is_unverified(csv_file):
    report = parse_rows(
        csv_file,
        [
            cash_row("01/01/2026", "-30", "1000", settlement="01/05/2026"),
            cash_row("01/02/2026", "100", "5000"),
        ],
    ).balance_report
    assert report.mismatches == []
    assert any(issue.reason == "settlement_order" for issue in report.unverified)


def test_unordered_dates_are_not_sorted_into_false_checks(csv_file):
    rows = [
        cash_row("01/03/2026", "10", "50"),
        cash_row("01/01/2026", "100", "1000"),
        cash_row("01/02/2026", "-30", "20"),
    ]
    report = parse_rows(csv_file, rows).balance_report
    assert report.checked == 0 and report.mismatches == []
    assert any(issue.reason == "unordered_dates" for issue in report.unverified)


def test_checks_can_be_disabled(csv_file):
    parser = parse_rows(
        csv_file,
        [cash_row("01/01/2026", "100", "1000"), cash_row("01/02/2026", "-30", "5000")],
        mode="off",
    )
    assert parser.balance_report is None


@pytest.mark.parametrize(
    "settings",
    [
        {"balance_check": "typo"},
        {"balance_tolerance": "-1"},
        {"balance_tolerance": "NaN"},
        {"balance_tolerance": "Infinity"},
        {"balance_tolerance": "bad"},
    ],
)
def test_invalid_balance_configuration_fails_early(settings):
    with pytest.raises(ValueError, match="balance_"):
        FidelityPlugin(UI(), settings).get_parser("unused.csv")


def test_checks_use_converted_cash_not_just_the_csv_amount(csv_file, monkeypatch):
    original = FidelityCSVParser.parse_record

    def corrupt_amount(self, row):
        line = original(self, row)
        if line is not None:
            line.amount /= 100
        return line

    monkeypatch.setattr(FidelityCSVParser, "parse_record", corrupt_amount)
    with pytest.raises(ParseError):
        parse_rows(
            csv_file,
            [
                cash_row("01/01/2026", "100", "1000"),
                cash_row("01/02/2026", "-30", "970"),
            ],
        )


def test_same_day_ambiguity_includes_the_day_boundary(csv_file):
    # The two Jan 2 rows may not be in execution order. Don't certify which
    # one immediately follows Jan 1, even though that pair has different dates.
    rows = [
        cash_row("01/02/2026", "-20", "970"),
        cash_row("01/02/2026", "-10", "980"),
        cash_row("01/01/2026", "100", "1000"),
    ]
    report = parse_rows(csv_file, rows).balance_report
    assert report.mismatches == []
    assert any(issue.reason == "same_day_order" for issue in report.unverified)


@pytest.mark.skipif(
    not hasattr(core_statement, "INVEST_TRANSACTION_TFERACTION"),
    reason="Security transfers require patched core",
)
def test_security_transfer_values_are_not_assumed_to_be_cash(csv_file):
    transfer = [
        "01/02/2026",
        "DISTRIBUTION SYNTHETIC",
        "SYNTH",
        "SYNTHETIC",
        "Cash",
        "",
        "4",
        "",
        "",
        "",
        "500",
        "1000",
        "",
    ]
    report = parse_rows(
        csv_file,
        [
            cash_row("01/01/2026", "100", "1000"),
            transfer,
            cash_row("01/03/2026", "10", "1010"),
        ],
    ).balance_report
    assert report.checked == 1 and report.mismatches == []
    assert any(issue.reason == "noncash_transfer" for issue in report.unverified)


def test_balance_reports_reset_when_parser_is_reused(csv_file):
    rows = [
        cash_row("01/01/2026", "100", "1000"),
        cash_row("01/02/2026", "-30", "5000"),
    ]
    parser = parse_rows(csv_file, rows, mode="warn")
    previous = parser.balance_report
    rows[1][11] = "970"
    csv_file(rows)
    parser.parse()
    assert previous.mismatches
    assert parser.balance_report is not previous
    assert parser.balance_report.checked == 1 and parser.balance_report.mismatches == []


def test_checks_include_the_rounding_of_serialized_cash_fields(csv_file):
    # Four -0.005 amounts serialize as four -0.00 values. A check of unrounded
    # model values alone would incorrectly accept the two-cent balance change.
    rows = [cash_row("01/01/2026", "100", "1000")]
    rows += [cash_row(f"01/0{day}/2026", "-0.005", "") for day in (2, 3, 4)]
    rows.append(cash_row("01/05/2026", "-0.005", "999.98"))
    with pytest.raises(ParseError):
        parse_rows(csv_file, rows)

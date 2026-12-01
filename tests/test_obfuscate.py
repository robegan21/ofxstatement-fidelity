import csv
import importlib.util
import os
from decimal import Decimal
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "obfuscate", Path(__file__).parents[1] / "tools" / "obfuscate.py"
)
assert spec is not None and spec.loader is not None
obfuscator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(obfuscator)


@pytest.mark.parametrize(
    "action",
    [
        "DIRECT DEBIT PRIVATE_PAYEE 123456789",
        "TRANSFERRED TO PRIVATE_PERSON 987654321",
        "DIRECT DEPOSIT PRIVATE_EMPLOYER",
        "YOU BOUGHT PRIVATE_SECURITY",
    ],
)
def test_scrubber_regenerates_sensitive_fields(csv_file, transaction, action):
    transaction[1] = action
    transaction[2] = "PRIVATE_SYMBOL"
    transaction[3] = "PRIVATE_DESCRIPTION"
    transaction[4] = "PRIVATE_TYPE"
    filename = csv_file([transaction], name="PRIVATE_ACCOUNT")
    obfuscator.obfuscate(filename)
    outputs = [p for p in Path(filename).parent.glob("*.csv") if str(p) != filename]
    assert len(outputs) == 1
    output = outputs[0]
    text = output.read_text()
    for secret in ("PRIVATE", "123456789", "987654321", "01/02/2026", "01/05/2026"):
        assert secret not in text
    assert "PRIVATE" not in output.name
    assert next(csv.reader(text.splitlines()))[0] == "Run Date"
    if os.name == "posix":
        assert output.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("defect", ["column", "action", "number"])
def test_scrubber_fails_closed(csv_file, transaction, defect):
    filename = csv_file([transaction])
    if defect == "column":
        with open(filename, "a") as stream:
            stream.write(",PRIVATE_EXTRA" * 14 + "\n")
    elif defect == "action":
        transaction[1] = "PRIVATE_UNRECOGNIZED_ACTION"
        filename = csv_file([transaction])
    else:
        transaction[10] = "PRIVATE_INVALID_NUMBER"
        filename = csv_file([transaction])
    with pytest.raises(ValueError) as caught:
        obfuscator.obfuscate(filename)
    assert "PRIVATE" not in str(caught.value)
    assert list(Path(filename).parent.glob("*.csv")) == [Path(filename)]


def test_scrubber_outputs_do_not_overwrite_each_other(csv_file, transaction):
    filename = csv_file([transaction])
    original = Path(filename).read_bytes()
    obfuscator.obfuscate(filename)
    first = {p: p.read_bytes() for p in Path(filename).parent.glob("*.csv")}
    obfuscator.obfuscate(filename)
    assert len(list(Path(filename).parent.glob("*.csv"))) == 3
    assert Path(filename).read_bytes() == original
    assert all(p.read_bytes() == contents for p, contents in first.items())


def test_synthetic_purchase_has_consistent_totals(csv_file, transaction, monkeypatch):
    monkeypatch.setattr(obfuscator.secrets, "randbelow", lambda limit: 1)
    transaction[7] = "5"
    transaction[8] = "1"
    output = obfuscator.obfuscate(csv_file([transaction]))
    with open(output, newline="") as stream:
        row = list(csv.reader(stream))[1]
    assert Decimal(row[10]) == -(
        Decimal(row[5]) * Decimal(row[6]) + Decimal(row[7]) + Decimal(row[8])
    ).quantize(Decimal("0.01"))


def test_scrubber_accepts_and_removes_account_columns(csv_file, transaction):
    header = list(obfuscator.COLUMNS) + ["Account", "Account Number"]
    output = obfuscator.obfuscate(
        csv_file([transaction + ["PRIVATE_NAME", "PRIVATE_NUMBER"]], header)
    )
    assert "PRIVATE" not in Path(output).read_text()


@pytest.mark.parametrize(
    "action",
    [
        "TRANSFER OF ASSETS ACAT RECEIVE (Cash)",
        "TRANSFER OF ASSETS ACAT RES.CREDIT (Cash)",
        "Contributions",
        "Withdrawals",
    ],
)
def test_scrubber_preserves_cash_action_category(csv_file, transaction, action):
    from ofxstatement_fidelity.plugin import FidelityCSVParser

    transaction[1] = action
    transaction[2] = ""
    original = csv_file([transaction])
    before = FidelityCSVParser(original).parse().invest_lines[0]
    output = obfuscator.obfuscate(original)
    after = FidelityCSVParser(output).parse().invest_lines[0]
    assert (before.trntype, before.trntype_detailed) == (
        after.trntype,
        after.trntype_detailed,
    )


def test_scrubber_does_not_disguise_unsupported_treasury_as_stock(
    csv_file, transaction
):
    transaction[1] = "YOU BOUGHT UNITED STATES TREAS BILLS PRIVATE_REFERENCE"
    filename = csv_file([transaction])
    with pytest.raises(ValueError, match="Treasury bills"):
        obfuscator.obfuscate(filename)
    assert list(Path(filename).parent.glob("*.csv")) == [Path(filename)]


def test_scrubber_does_not_disguise_treasury_notes(csv_file, transaction):
    transaction[3] = "UNITED STATES TREAS SER SYNTHETIC-A 4.80000% 12/31/2040 NTS NOTE"
    filename = csv_file([transaction])
    with pytest.raises(ValueError, match="Treasury notes"):
        obfuscator.obfuscate(filename)
    assert list(Path(filename).parent.glob("*.csv")) == [Path(filename)]


def test_scrubber_generates_consistent_running_balances(csv_file, transaction):
    from ofxstatement_fidelity.plugin import FidelityCSVParser

    output = obfuscator.obfuscate(csv_file([transaction, transaction]))
    with open(output, newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert Decimal(rows[1]["Cash Balance"]) - Decimal(
        rows[0]["Cash Balance"]
    ) == Decimal(rows[1]["Amount"])
    parser = FidelityCSVParser(output, balance_check="strict")
    parser.parse()
    assert parser.balance_report.checked == 1
    assert parser.balance_report.mismatches == []

"""Parse failures identify fields without disclosing financial row contents."""

import pytest
from ofxstatement.exceptions import ParseError
from ofxstatement.statement import InvestStatementLine

from ofxstatement_fidelity.plugin import FidelityCSVParser


@pytest.mark.parametrize(
    "index,value,message",
    [
        (0, "PRIVATE_DATE", "Invalid date field: Run Date"),
        (1, "PRIVATE_ACTION", "Unsupported transaction action"),
        (2, "", "Missing required field: Symbol"),
        (5, "", "Missing required field: Price"),
        (5, "PRIVATE_PRICE", "Invalid numeric field: Price"),
        (5, "0", "Zero Price is unsupported by the installed core"),
        (6, "", "Missing required field: Quantity"),
        (6, "PRIVATE_QUANTITY", "Invalid numeric field: Quantity"),
        (6, "0", "Zero Quantity is unsupported by the installed core"),
        (7, "PRIVATE_COMMISSION", "Invalid numeric field: Commission"),
        (8, "PRIVATE_FEES", "Invalid numeric field: Fees"),
        (9, "PRIVATE_ACCRUED", "Invalid numeric field: Accrued Interest"),
        (10, "", "Missing required field: Amount"),
        (10, "PRIVATE_AMOUNT", "Invalid numeric field: Amount"),
        (10, "0", "Zero Amount is unsupported by the installed core"),
        (11, "PRIVATE_BALANCE", "Invalid numeric field: Cash Balance"),
        (12, "PRIVATE_SETTLEMENT", "Invalid date field: Settlement Date"),
    ],
)
def test_sale_diagnostics_identify_field_without_values(
    csv_file, transaction, caplog, index, value, message
):
    transaction[1] = "YOU SOLD AVERAGE PRICE TRADE DETAILS ON REQUEST PRIVATE_MEMO"
    transaction[2:4] = ["PRIVATE_SYMBOL", "PRIVATE_DESCRIPTION"]
    transaction[5], transaction[6], transaction[10] = "11.25", "-0.4", "4.50"
    transaction[11] = "1234.56"
    bad = transaction.copy()
    bad[index] = value
    # The preceding valid record catches stale per-row diagnostic state.
    with pytest.raises(ParseError) as caught:
        FidelityCSVParser(csv_file([transaction, bad])).parse()
    assert caught.value.lineno == 3
    assert caught.value.message == message
    exposed = str(caught.value) + caplog.text
    for secret in ("PRIVATE", "11.25", "-0.4", "4.50", "1234.56", "01/02/2026"):
        assert secret not in exposed


def test_unrecognized_core_validation_error_keeps_safe_fallback(
    csv_file, transaction, monkeypatch, caplog
):
    def reject(self):
        raise AssertionError("PRIVATE_CORE_ERROR includes PRIVATE_OBJECT")

    monkeypatch.setattr(InvestStatementLine, "assert_valid", reject)
    with pytest.raises(ParseError) as caught:
        FidelityCSVParser(csv_file([transaction])).parse()
    assert caught.value.lineno == 2
    assert caught.value.message == "Invalid or unsupported transaction fields"
    assert "PRIVATE" not in str(caught.value) + caplog.text

"""Contracts for invented examples, not evidence of Fidelity's numeric convention."""

import csv
from collections import defaultdict
from datetime import datetime
from decimal import Decimal as D
from pathlib import Path
import re

import pytest

HERE = Path(__file__).parent / "fixtures" / "treasury"


@pytest.fixture(params=[("BILLS", 11, D("185.00")), ("NOTES", 10, D("259.00"))])
def treasury_example(request):
    category, count, net_cash = request.param
    filename = HERE / f"History_for_Account_SYNTHETIC_{category}.csv"
    with filename.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
        headers = reader.fieldnames
    return category, count, net_cash, headers, rows


def test_examples_retain_export_shape_with_fictional_identifiers(treasury_example):
    category, count, _, headers, rows = treasury_example
    assert headers == [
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
    assert len(rows) == count
    expected_ids = (
        {"000000000", "000000018", "000000026", "000000034"}
        if category == "BILLS"
        else {"000000042", "000000059"}
    )
    assert {row["Symbol"] for row in rows} == expected_ids
    for row in rows:
        assert "SYNTHETIC" in row["Description"]
        assert row["Description"] in row["Action"]
        assert row["Type"] == "Cash"
        assert row["Commission ($)"] == row["Fees ($)"] == ""
        date = datetime.strptime(row["Run Date"], "%m/%d/%Y")
        assert 2038 <= date.year <= 2040
        if row["Settlement Date"]:
            assert datetime.strptime(row["Settlement Date"], "%m/%d/%Y") >= date


def test_transaction_specific_price_conventions_are_internally_consistent(
    treasury_example,
):
    _, _, _, _, rows = treasury_example
    purchased_face = defaultdict(lambda: D(0))
    for row in rows:
        if row["Action"].startswith("YOU BOUGHT "):
            purchased_face[row["Symbol"]] += D(row["Quantity"])
    for row in rows:
        quantity, amount = D(row["Quantity"]), D(row["Amount ($)"])
        if row["Action"].startswith("YOU BOUGHT "):
            assert quantity > 0
            principal = quantity * D(row["Price ($)"]) / 100
            assert amount == -(principal + D(row["Accrued Interest ($)"] or "0"))
            assert row["Settlement Date"]
        elif row["Action"].startswith("REDEMPTION PAYOUT "):
            assert quantity < 0
            assert D(row["Price ($)"]) == D(1)
            assert amount == abs(quantity) * D(row["Price ($)"])
            assert row["Settlement Date"] == ""
        else:
            assert row["Action"].startswith("INTEREST ")
            assert quantity == 0
            assert row["Price ($)"] == row["Accrued Interest ($)"] == ""
            coupon = re.search(r"(\d+\.\d+)%", row["Description"])
            assert coupon is not None
            assert amount == purchased_face[row["Symbol"]] * D(coupon[1]) / 200
            assert row["Settlement Date"] == ""


def test_examples_reconcile_cash_and_close_all_positions(treasury_example):
    _, _, expected_net, _, rows = treasury_example
    balance = D("100000.00")
    quantities = defaultdict(lambda: D(0))
    dates = [datetime.strptime(row["Run Date"], "%m/%d/%Y") for row in rows]
    assert dates == sorted(dates, reverse=True)
    for row in reversed(rows):
        balance += D(row["Amount ($)"])
        quantities[row["Symbol"]] += D(row["Quantity"])
        assert balance == D(row["Cash Balance ($)"])
    assert balance == D("100000.00") + expected_net
    assert all(quantity == 0 for quantity in quantities.values())


def test_notes_include_both_interest_wordings_and_accrued_purchases():
    with (HERE / "History_for_Account_SYNTHETIC_NOTES.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert sum(row["Action"].startswith("INTEREST as of ") for row in rows) == 3
    assert sum(row["Action"].startswith("INTEREST UNITED STATES") for row in rows) == 3
    assert sum(bool(row["Accrued Interest ($)"]) for row in rows) == 2

import csv

import pytest

HEADER = [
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


@pytest.fixture
def transaction():
    return [
        "01/02/2026",
        "YOU BOUGHT SYNTHETIC",
        "SYNTH",
        "Synthetic security",
        "Cash",
        "25",
        "4",
        "0",
        "0",
        "0",
        "-100",
        "1000",
        "01/05/2026",
    ]


@pytest.fixture
def csv_file(tmp_path):
    def write(rows, header=None, name="SYNTHETIC"):
        filename = tmp_path / f"History_for_Account_{name}.csv"
        with filename.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(HEADER if header is None else header)
            writer.writerows(rows)
        return str(filename)

    return write

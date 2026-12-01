"""Generate a synthetic reproducer; never copy arbitrary input text to output."""

import csv
import os
import re
import secrets
import sys
import tempfile
from datetime import datetime, timedelta
from decimal import Decimal, DecimalException

COLUMNS = (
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
)
ACTIONS = (
    "TRANSFER OF ASSETS ACAT RECEIVE (Cash)",
    "TRANSFER OF ASSETS ACAT RES.CREDIT (Cash)",
    "Electronic Funds Transfer Paid",
    "Electronic Funds Transfer Received",
    "TRANSFER OF ASSETS CHECK RECEIVED",
    "TRANSFER OF ASSETS ACAT RECEIVE",
    "TRANSFER OF ASSETS ACAT RES.CREDIT",
    "TRANSFER OF ASSETS ACAT DELIVER",
    "IN LIEU OF FRX SHARE SPINOFF",
    "REDEMPTION FROM CORE ACCOUNT",
    "WIRE TRANSFER TO BANK",
    "WIRE TRANSFER FROM",
    "WIRE TRANSFER TO",
    "SHORT-TERM CAP GAIN",
    "LONG-TERM CAP GAIN",
    "DIVIDEND RECEIVED",
    "PARTIAL DISTRIBUTION",
    "CHECK RECEIVED (Cash)",
    "DIRECT DEPOSIT",
    "TRANSFERRED FROM",
    "TRANSFERRED TO",
    "INTEREST EARNED",
    "DIRECT DEBIT",
    "PARTIC CONTR",
    "PART CONTRIB",
    "CONTRIBUTION",
    "REINVESTMENT",
    "YOU BOUGHT",
    "YOU SOLD",
    "FED TAX W/H",
    "FOREIGN TAX PAID",
    "DISTRIBUTION",
    "ROLLOVER CASH",
    "TAX WITHHELD",
    "Check Paid",
    "DEBIT CARD PURCHASE",
    "DEBIT CARD RETURN",
    "BILL PAYMENT",
    "CASH ADVANCE",
    "ADJUST FEE CHARGED",
    "JOURNALED",
    "Contributions",
    "Withdrawals",
)


def randomize_value(val_str, min_val=1, max_val=1000, decimals=2):
    """Retain only numeric presence, zero, and sign; reject malformed values."""
    val_str = val_str.strip()
    if val_str in ("", "--"):
        return None
    try:
        original = Decimal(val_str.replace(",", ""))
    except DecimalException:
        raise ValueError("Invalid numeric field") from None
    if not original.is_finite():
        raise ValueError("Non-finite numeric field")
    if not original:
        return Decimal(0)
    scale = 10**decimals
    magnitude = (
        Decimal(secrets.randbelow((max_val - min_val) * scale + 1) + min_val * scale)
        / scale
    )
    return -magnitude if original < 0 else magnitude


def synthetic_row(row, index):
    if re.search(
        r"\bUNITED STATES TREAS(?:URY)?\s+BILLS?\b",
        " ".join((row[1], row[3])),
        re.IGNORECASE,
    ):
        raise ValueError("Treasury bills require a manually verified synthetic example")
    if re.search(
        r"\bUNITED STATES TREAS(?:URY)?\b.*\bNTS NOTE\b",
        " ".join((row[1], row[3])),
        re.IGNORECASE | re.DOTALL,
    ):
        raise ValueError("Treasury notes require a manually verified synthetic example")
    action = next(
        (
            prefix
            for prefix in ACTIONS
            if row[1] == prefix or row[1].startswith(prefix + " ")
        ),
        None,
    )
    if action is None:
        raise ValueError("Unsupported action; create a synthetic example manually")
    numbers = [
        randomize_value(
            value,
            min_val=0 if index in (7, 8, 9) else 10,
            max_val=5 if index in (7, 8, 9) else 200,
        )
        for index, value in enumerate(row[5:12], 5)
    ]
    if numbers[5] is None:
        raise ValueError("Missing transaction amount")
    if (
        action in ("YOU BOUGHT", "YOU SOLD", "REINVESTMENT")
        and numbers[0]
        and numbers[1]
    ):
        principal = abs(numbers[0] * numbers[1])
        costs = sum(
            (abs(value) for value in numbers[2:5] if value is not None), Decimal(0)
        )
        numbers[5] = -(principal + costs) if numbers[5] < 0 else principal - costs
    numbers[5] = numbers[5].quantize(Decimal("0.01"))
    date = (datetime(2000, 1, 1) + timedelta(days=index)).strftime("%m/%d/%Y")
    output = [
        date,
        (
            action
            if action
            in (
                "CHECK RECEIVED (Cash)",
                "Contributions",
                "Withdrawals",
                "TRANSFER OF ASSETS ACAT RECEIVE (Cash)",
                "TRANSFER OF ASSETS ACAT RES.CREDIT (Cash)",
            )
            else action + " SYNTHETIC"
        ),
        "SYNTH" if row[2] else "",
        "SYNTHETIC DESCRIPTION",
        "Cash",
    ]
    output.extend("" if value is None else str(value) for value in numbers)
    output[11] = ""  # Filled from generated cash flows after the whole input validates.
    output.append(date if row[12] else "")
    return output


def obfuscate(input_path):
    """Validate the whole input before creating a new private synthetic CSV."""
    rows = []
    order = None
    expected_width = 0
    try:
        with open(input_path, "r", encoding="utf-8-sig", newline="") as stream:
            for row in csv.reader(stream, strict=True):
                if not row or all(not value.strip("\ufeff \t") for value in row):
                    continue
                names = [value.strip().removesuffix(" ($)") for value in row]
                if "Run Date" in names:
                    if (
                        len(names) != len(set(names))
                        or not set(COLUMNS).issubset(names)
                        or not set(names).issubset(
                            set(COLUMNS) | {"Account", "Account Number"}
                        )
                    ):
                        raise ValueError("Unsupported or ambiguous header")
                    order = [names.index(column) for column in COLUMNS]
                    expected_width = len(names)
                    continue
                if len(row) == 1 and not row[0].strip()[:1].isdigit():
                    continue
                if order is None or len(row) != expected_width:
                    raise ValueError("Missing header or unexpected columns")
                rows.append(synthetic_row([row[i].strip() for i in order], len(rows)))
    except csv.Error:
        raise ValueError("Malformed CSV") from None
    if order is None or not rows:
        raise ValueError("No supported transactions found")

    balance = Decimal("50000.00") + sum(
        (abs(Decimal(row[10])) for row in rows), Decimal(0)
    )
    for row in rows:  # Generated dates are chronological, independent of input dates.
        balance += Decimal(row[10])
        row[11] = f"{balance:.2f}"

    descriptor, output_path = tempfile.mkstemp(
        prefix="History_for_Account_TEST",
        suffix=".csv",
        dir=os.path.dirname(os.path.abspath(input_path)),
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(COLUMNS)
            writer.writerows(rows)
    except BaseException:
        os.unlink(output_path)
        raise
    print(f"Created synthetic fixture: {os.path.basename(output_path)}")
    return output_path


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 tools/obfuscate.py <path_to_csv>")
    try:
        obfuscate(sys.argv[1])
    except (ValueError, OSError) as error:
        sys.exit(
            "Could not generate a synthetic fixture; check the schema and numeric fields."
        )

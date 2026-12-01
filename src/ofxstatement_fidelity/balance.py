"""Conservative checks of reported running cash balances, using Decimal only."""

from dataclasses import dataclass, field
from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Optional


@dataclass(frozen=True, repr=False)
class CashRecord:
    line_number: int
    date: datetime
    balance: Optional[Decimal]
    cash_change: Optional[Decimal]
    margin: bool = False
    pending: bool = False
    settlement_date: Optional[datetime] = None


@dataclass(frozen=True)
class BalanceIssue:
    start_line: int
    end_line: int
    reason: str


@dataclass
class BalanceReport:
    checked: int = 0
    rounding: int = 0
    mismatches: list[BalanceIssue] = field(default_factory=list)
    unverified: list[BalanceIssue] = field(default_factory=list)


def reconcile_cash(records: list[CashRecord], tolerance: Decimal) -> BalanceReport:
    report = BalanceReport()
    if not records:
        return report
    dates = [record.date for record in records]
    date_counts = Counter(dates)
    ascending = dates == sorted(dates)
    descending = dates == sorted(dates, reverse=True)
    if not (ascending or descending):
        report.unverified.append(
            BalanceIssue(
                records[0].line_number, records[-1].line_number, "unordered_dates"
            )
        )
        return report
    # Fidelity exports newest first. Keep this convention for same-day ties.
    ordered = list(reversed(records)) if descending else records
    anchor: Optional[CashRecord] = None
    changes = Decimal(0)
    segment: list[CashRecord] = []
    for record in ordered:
        if anchor is None:
            reason = (
                "pending"
                if record.pending
                else (
                    "opening_balance"
                    if record.balance is not None
                    else "missing_balance"
                )
            )
            report.unverified.append(
                BalanceIssue(record.line_number, record.line_number, reason)
            )
            if record.balance is not None and not record.pending:
                anchor = record
            continue
        segment.append(record)
        if record.pending or record.cash_change is None:
            report.unverified.append(
                BalanceIssue(
                    anchor.line_number,
                    record.line_number,
                    "pending" if record.pending else "noncash_transfer",
                )
            )
            anchor = (
                record if record.balance is not None and not record.pending else None
            )
            changes, segment = Decimal(0), []
            continue
        changes += record.cash_change
        if record.balance is None:
            continue
        assert anchor.balance is not None
        difference = record.balance - anchor.balance - changes
        if abs(difference) <= tolerance:
            report.checked += 1
            report.rounding += int(difference != 0)
        else:
            interval = [anchor] + segment
            effective_dates = [
                entry.settlement_date or entry.date for entry in interval
            ]
            if any(entry.margin for entry in interval):
                reason = "margin"
            elif effective_dates != sorted(effective_dates):
                reason = "settlement_order"
            elif any(date_counts[entry.date] > 1 for entry in interval):
                reason = "same_day_order"
            else:
                reason = "mismatch"
            issue = BalanceIssue(anchor.line_number, record.line_number, reason)
            (report.mismatches if reason == "mismatch" else report.unverified).append(
                issue
            )
        # Re-anchor to the reported balance; don't cascade one discrepancy forever.
        anchor, changes, segment = record, Decimal(0), []
    if anchor is not None and segment:
        report.unverified.append(
            BalanceIssue(anchor.line_number, segment[-1].line_number, "missing_balance")
        )
    return report

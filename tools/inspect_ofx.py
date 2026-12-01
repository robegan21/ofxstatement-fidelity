"""Print nonfinancial structural counts for OFX written by ofxstatement.

This accepts the converter's fully closed XML body, not general unclosed OFX
SGML. It reads a local file and never prints paths, IDs, dates, or amounts.
"""

import json
import re
import subprocess
import sys
from datetime import datetime
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

TRANSACTION_TAGS = frozenset(
    "BUYDEBT BUYMF BUYOPT BUYOTHER BUYSTOCK CLOSUREOPT INCOME INVEXPENSE "
    "JRNLFUND JRNLSEC MARGININTEREST REINVEST RETOFCAP SELLDEBT SELLMF "
    "SELLOPT SELLOTHER SELLSTOCK SPLIT TRANSFER INVBANKTRAN".split()
)
SECURITY_TAGS = frozenset("STOCKINFO DEBTINFO MFINFO OPTINFO OTHERINFO".split())


def summarize(text):
    root = ET.fromstring(text[text.index("<OFX>") :])
    securities = {}
    security_types = Counter()
    for node in root.findall(".//SECLIST/*"):
        if node.tag in SECURITY_TAGS:
            security_types[node.tag] += 1
            info = node.find("SECINFO")
            if info is not None:
                key = (
                    info.findtext("SECID/UNIQUEIDTYPE"),
                    info.findtext("SECID/UNIQUEID"),
                )
                securities[key] = bool((info.findtext("SECNAME") or "").strip())
    summary = {
        "transactions": 0,
        "transaction_types": Counter(),
        "missing_fitids": 0,
        "duplicate_fitids": 0,
        "missing_dates": 0,
        "missing_amounts": 0,
        "security_transactions": 0,
        "unresolved_security_references": 0,
        "unnamed_security_references": 0,
        "security_types": security_types,
        "transaction_month_counts_in_date_order": [],
        "security_transactions_after_cash": 0,
    }
    ids = set()
    months = Counter()
    seen_cash = False
    for node in root.findall(".//INVTRANLIST/*"):
        if node.tag in ("DTSTART", "DTEND"):
            continue
        summary["transactions"] += 1
        summary["transaction_types"][
            node.tag if node.tag in TRANSACTION_TAGS else "UNKNOWN"
        ] += 1
        fitid = (node.findtext(".//FITID") or "").strip()
        summary["missing_fitids"] += not fitid
        summary["duplicate_fitids"] += bool(fitid and fitid in ids)
        if fitid:
            ids.add(fitid)
        transaction_date = (
            node.findtext(".//DTTRADE") or node.findtext(".//DTPOSTED") or ""
        ).strip()
        summary["missing_dates"] += not bool(transaction_date)
        try:
            parsed_date = datetime.strptime(transaction_date[:8], "%Y%m%d")
        except ValueError:
            pass
        else:
            months[(parsed_date.year, parsed_date.month)] += 1
        if node.tag == "INVBANKTRAN":
            seen_cash = True
        amount_tag = "TRNAMT" if node.tag == "INVBANKTRAN" else "TOTAL"
        # Security transfers and splits need not have a cash amount.
        if node.tag not in ("TRANSFER", "SPLIT", "JRNLSEC", "CLOSUREOPT"):
            summary["missing_amounts"] += not bool(
                (node.findtext(".//" + amount_tag) or "").strip()
            )
        if node.tag not in ("INVBANKTRAN", "JRNLFUND", "MARGININTEREST"):
            summary["security_transactions"] += 1
            summary["security_transactions_after_cash"] += seen_cash
            secid = node.find(".//SECID")
            key = (
                (None, None)
                if secid is None
                else (secid.findtext("UNIQUEIDTYPE"), secid.findtext("UNIQUEID"))
            )
            if not all(key) or key not in securities:
                summary["unresolved_security_references"] += 1
            elif not securities[key]:
                summary["unnamed_security_references"] += 1
    summary["transaction_month_counts_in_date_order"] = [
        months[key] for key in sorted(months)
    ]
    return summary


def summarize_libofx(stdout, stderr, exit_code):
    """Reduce native output to fixed labels and counts; never echo its text."""
    transactions = stdout.split("ofx_proc_transaction():")[1:]
    summary = {
        "exit_code": exit_code,
        "transactions": len(transactions),
        "transaction_types": Counter(),
        "missing_amounts": 0,
        "missing_account_ids": 0,
        "missing_fitids": 0,
        "duplicate_fitids": 0,
        "unresolved_security_references": 0,
        "parser_errors": stderr.count("LibOFX ERROR"),
        "parser_warnings": stderr.count("LibOFX WARNING"),
    }
    ids = set()
    for transaction in transactions:
        kind = re.search(r"Investment transaction type: ([A-Z]+)\b", transaction)
        label = (
            kind.group(1) if kind and kind.group(1) in TRANSACTION_TAGS else "UNKNOWN"
        )
        summary["transaction_types"][label] += 1
        summary["missing_amounts"] += "Total money amount:" not in transaction
        summary["missing_account_ids"] += not bool(
            re.search(r"(?m)^\s+Account ID\s*:", transaction)
        )
        fitid = re.search(
            r"Financial institution's ID for this transaction: ([^\r\n]+)",
            transaction,
        )
        value = fitid.group(1).strip() if fitid else ""
        summary["missing_fitids"] += not value
        summary["duplicate_fitids"] += bool(value and value in ids)
        if value:
            ids.add(value)
        if "Unique ID of the security being traded:" in transaction:
            summary["unresolved_security_references"] += not (
                "ofx_proc_security():" in transaction
                and "Name of the security:" in transaction
            )
    return summary


def main():
    native = len(sys.argv) == 4 and sys.argv[2] == "--ofxdump"
    if len(sys.argv) != 2 and not native:
        print(
            "Usage: python tools/inspect_ofx.py PATH [--ofxdump EXECUTABLE]",
            file=sys.stderr,
        )
        return 2
    try:
        result = summarize(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError, ET.ParseError):
        print(
            "Cannot inspect: input must be readable OFX from this converter.",
            file=sys.stderr,
        )
        return 1
    if native:
        try:
            parsed = subprocess.run(
                [sys.argv[3], sys.argv[1]],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired):
            print(
                "Cannot run native parser: check the executable and retry.",
                file=sys.stderr,
            )
            return 1
        result["libofx"] = summarize_libofx(
            parsed.stdout, parsed.stderr, parsed.returncode
        )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

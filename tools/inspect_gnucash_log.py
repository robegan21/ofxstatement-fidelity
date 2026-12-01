"""Reduce a local GnuCash 5.14 import trace to nonfinancial counts.

Raw logs can contain account numbers, amounts, memos and paths. Only fixed
labels and integer counts are printed. Unknown messages are never echoed.
"""

import json
import re
import sys
from pathlib import Path

REJECTIONS = {
    "missing_amount": (
        "ofx_proc_transaction_cb",
        "The transaction doesn't have a valid amount",
    ),
    "missing_account_id": (
        "ofx_proc_transaction_cb",
        "account ID for this transaction is unavailable!",
    ),
    "unmapped_source_account": (
        "ofx_proc_transaction_cb",
        "Unable to find account for id ",
    ),
    "unsupported_transaction": (
        "ofx_proc_transaction_cb",
        "Unsupported OFX transaction type.",
    ),
    "no_splits": (
        "ofx_proc_transaction_cb",
        "No splits in transaction (missing account?), ignoring.",
    ),
    "missing_commodity": (
        "process_investment_transaction",
        "Commodity not found for the investment transaction",
    ),
    "unmapped_investment_account": (
        "process_investment_transaction",
        "Failed to determine an investment asset account.",
    ),
    "invalid_units_or_price": (
        "process_investment_transaction",
        "Unable to add investment split, unit price or units were invalid.",
    ),
}
EVENTS = {
    "ofx_import_runs": ("gnc_file_ofx_import", "Begin..."),
    "ofx_files_opened": ("gnc_file_ofx_import_process_file", "Filename found: "),
    "bank_transactions_processed": (
        "process_bank_transaction",
        "Adding split; Ordinary banking transaction",
    ),
    "investment_cash_splits_started": (
        "process_investment_transaction",
        "Adding investment cash split.",
    ),
    "transactions_discarded_as_duplicates": (
        "gnc_gen_trans_list_add_trans_internal",
        "Transaction with same online ID exists, destroying current transaction",
    ),
    "deferred_transfer_events": ("runMatcher", "Potential transfer "),
}


def summarize(text):
    result = {label: 0 for label in EVENTS}
    result.update(
        transactions_sent_to_matcher=0,
        remaining_transaction_counts=[],
        rejections={label: 0 for label in REJECTIONS},
        other_import_errors=0,
        other_import_warnings=0,
        libofx_errors=text.count("LibOFX ERROR"),
        libofx_warnings=text.count("LibOFX WARNING"),
    )
    # Anchor matching to the logging domain, originating function and message
    # prefix. Similar phrases inside transaction descriptions are not events.
    record = re.compile(r"\b(DEBUG|INFO|WARN|CRIT|ERROR)\s+<gnc\.import>\s+(.*)")
    function = re.compile(r"^\[([A-Za-z_]\w*)(?:\(\))?\]\s*(.*)")
    for line in text.splitlines():
        entry = record.search(line)
        if not entry:
            continue
        level, message = entry.groups()
        origin = function.match(message)
        name, message = origin.groups() if origin else (None, message)
        known_rejection = False
        for label, (expected_name, prefix) in REJECTIONS.items():
            if name == expected_name and message.startswith(prefix):
                result["rejections"][label] += 1
                known_rejection = True
        for label, (expected_name, prefix) in EVENTS.items():
            if name == expected_name and message.startswith(prefix):
                result[label] += 1
        if name == "ofx_proc_transaction_cb" and re.fullmatch(
            r"\d+ splits sent to the importer gui", message
        ):
            result["transactions_sent_to_matcher"] += 1
        if name == "runMatcher":
            remaining = re.match(
                r"(\d+) transactions remaining to process in file ", message
            )
            if remaining:
                result["remaining_transaction_counts"].append(int(remaining.group(1)))
        if level in ("CRIT", "ERROR") and not known_rejection:
            result["other_import_errors"] += 1
        if level == "WARN":
            result["other_import_warnings"] += 1
    return result


def main():
    if len(sys.argv) != 2:
        print("Usage: python tools/inspect_gnucash_log.py TRACE", file=sys.stderr)
        return 2
    try:
        text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
    except OSError:
        print("Cannot inspect: trace must be a readable local file.", file=sys.stderr)
        return 1
    print(json.dumps(summarize(text), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

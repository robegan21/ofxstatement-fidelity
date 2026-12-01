"""GnuCash trace diagnostics must never repeat financial text or file paths."""

import json
import runpy
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).parents[1] / "tools" / "inspect_gnucash_log.py"


def line(function, message, level="DEBUG", domain="gnc.import"):
    # GnuCash 5.14 DEBUG/INFO macros omit parentheses; PERR/PWARN add them.
    suffix = "()" if level in ("CRIT", "ERROR", "WARN") else ""
    return f"* 12:34:56 {level} <{domain}> [{function}{suffix}] {message}\n"


def test_counts_acceptance_rejection_and_batch_messages_without_private_text():
    namespace = runpy.run_path(str(TOOL))
    text = (
        line("gnc_file_ofx_import", "Begin...")
        + line("gnc_file_ofx_import_process_file", "Filename found: /PRIVATE/path.ofx")
        + line(
            "process_bank_transaction",
            "Adding split; Ordinary banking transaction, money flows from or into the source account",
        )
        + line("process_investment_transaction", "Adding investment cash split.")
        + line("ofx_proc_transaction_cb", "2 splits sent to the importer gui") * 2
        + line(
            "ofx_proc_transaction_cb",
            "The transaction doesn't have a valid amount",
            "CRIT",
        )
        + line(
            "ofx_proc_transaction_cb",
            "account ID for this transaction is unavailable!",
            "CRIT",
        )
        + line(
            "ofx_proc_transaction_cb",
            "Unable to find account for id PRIVATE_ACCOUNT",
            "CRIT",
        )
        + line("ofx_proc_transaction_cb", "Unsupported OFX transaction type.", "CRIT")
        + line(
            "ofx_proc_transaction_cb",
            "No splits in transaction (missing account?), ignoring.",
            "CRIT",
        )
        + line(
            "process_investment_transaction",
            "Commodity not found for the investment transaction",
            "CRIT",
        )
        + line(
            "process_investment_transaction",
            "Failed to determine an investment asset account.",
            "CRIT",
        )
        + line(
            "process_investment_transaction",
            "Unable to add investment split, unit price or units were invalid.",
            "CRIT",
        )
        + line(
            "gnc_gen_trans_list_add_trans_internal",
            "Transaction with same online ID exists, destroying current transaction",
        )
        * 3
        + line(
            "runMatcher",
            "Potential transfer PRIVATE_ACCOUNT PRIVATE_SECURITY 98765.43 PRIVATE_DATE",
        )
        + line(
            "runMatcher", "23 transactions remaining to process in file PRIVATE_PATH"
        )
        + line("runMatcher", "0 transactions remaining to process in file PRIVATE_PATH")
        + line("different_function", "PRIVATE_OTHER_ERROR 98765.43", "CRIT")
        + line("different_function", "PRIVATE_OTHER_WARNING", "WARN")
        # Similar text inside a memo or an unrelated module is not an event.
        + line("fill_transaction_notes", "memo: Unsupported OFX transaction type.")
        + line(
            "ofx_proc_transaction_cb",
            "2 splits sent to the importer gui",
            domain="gnc.other",
        )
        + "LibOFX ERROR: PRIVATE_ERROR 98765.43\n"
        + "LibOFX WARNING: PRIVATE_WARNING\n"
    )
    result = namespace["summarize"](text)
    assert result == {
        "ofx_import_runs": 1,
        "ofx_files_opened": 1,
        "bank_transactions_processed": 1,
        "investment_cash_splits_started": 1,
        "transactions_sent_to_matcher": 2,
        "transactions_discarded_as_duplicates": 3,
        "deferred_transfer_events": 1,
        "remaining_transaction_counts": [23, 0],
        "rejections": {
            "missing_amount": 1,
            "missing_account_id": 1,
            "unmapped_source_account": 1,
            "unsupported_transaction": 1,
            "no_splits": 1,
            "missing_commodity": 1,
            "unmapped_investment_account": 1,
            "invalid_units_or_price": 1,
        },
        "other_import_errors": 1,
        "other_import_warnings": 1,
        "libofx_errors": 1,
        "libofx_warnings": 1,
    }
    output = json.dumps(result)
    assert "PRIVATE" not in output
    assert "98765" not in output
    assert "12:34:56" not in output


def test_empty_or_unrecognized_trace_is_explicitly_all_zero():
    namespace = runpy.run_path(str(TOOL))
    result = namespace["summarize"]("PRIVATE_UNKNOWN_CONTENT")
    assert result.get("ofx_import_runs") == 0
    assert result.get("transactions_sent_to_matcher") == 0
    assert result.get("remaining_transaction_counts") == []
    assert all(value == 0 for value in result["rejections"].values())


def test_cli_outputs_only_summary(tmp_path):
    filename = tmp_path / "PRIVATE_FILENAME.log"
    filename.write_text(
        line("ofx_proc_transaction_cb", "2 splits sent to the importer gui")
        + line("unknown", "PRIVATE_MEMO 98765.43"),
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, str(TOOL), str(filename)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0
    assert result.stderr == ""
    assert json.loads(result.stdout).get("transactions_sent_to_matcher") == 1
    assert "PRIVATE" not in result.stdout
    assert "98765" not in result.stdout


def test_cli_error_does_not_expose_path(tmp_path):
    result = subprocess.run(
        [sys.executable, str(TOOL), str(tmp_path / "PRIVATE_MISSING.log")],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert "Cannot inspect" in result.stderr
    assert "PRIVATE" not in result.stderr

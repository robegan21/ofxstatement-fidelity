"""Local diagnostics must not print financial contents, even on errors."""

import json
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).parents[1] / "tools" / "inspect_ofx.py"


def inspect(path):
    return subprocess.run(
        [sys.executable, str(TOOL), str(path)],
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_structural_counts_without_account_ids_amounts_or_memos(tmp_path):
    filename = tmp_path / "PRIVATE_ACCOUNT.csv.ofx"
    filename.write_text(
        "OFXHEADER:100\nVERSION:102\n\n"
        "<OFX><INVSTMTMSGSRSV1><INVSTMTTRNRS><INVSTMTRS>"
        "<INVACCTFROM><ACCTID>PRIVATE_ACCOUNT</ACCTID></INVACCTFROM>"
        "<INVTRANLIST><DTSTART>20260101</DTSTART><DTEND>20260201</DTEND>"
        "<BUYDEBT><INVBUY><INVTRAN><FITID>PRIVATE_ID</FITID>"
        "<DTTRADE>20260102</DTTRADE><MEMO>PRIVATE_MEMO</MEMO></INVTRAN>"
        "<SECID><UNIQUEID>PRIVATE_CUSIP</UNIQUEID><UNIQUEIDTYPE>CUSIP</UNIQUEIDTYPE>"
        "</SECID><TOTAL>-98765.43</TOTAL></INVBUY></BUYDEBT>"
        "<INCOME><INVTRAN><FITID>PRIVATE_ID</FITID><DTTRADE>20260103</DTTRADE>"
        "</INVTRAN><SECID><UNIQUEID>MISSING_SECURITY</UNIQUEID>"
        "<UNIQUEIDTYPE>TICKER</UNIQUEIDTYPE></SECID><TOTAL>123.45</TOTAL></INCOME>"
        "<INVBANKTRAN><STMTTRN><TRNAMT>10</TRNAMT></STMTTRN></INVBANKTRAN>"
        "</INVTRANLIST></INVSTMTRS></INVSTMTTRNRS></INVSTMTMSGSRSV1>"
        "<SECLISTMSGSRSV1><SECLIST><DEBTINFO><SECINFO>"
        "<SECID><UNIQUEID>PRIVATE_CUSIP</UNIQUEID><UNIQUEIDTYPE>CUSIP</UNIQUEIDTYPE>"
        "</SECID><SECNAME>PRIVATE_SECURITY</SECNAME></SECINFO></DEBTINFO>"
        "</SECLIST></SECLISTMSGSRSV1></OFX>",
        encoding="utf-8",
    )
    result = inspect(filename)
    assert result.returncode == 0
    assert result.stderr == ""
    summary = json.loads(result.stdout)
    assert summary == {
        "transactions": 3,
        "transaction_types": {"BUYDEBT": 1, "INCOME": 1, "INVBANKTRAN": 1},
        "missing_fitids": 1,
        "duplicate_fitids": 1,
        "missing_dates": 1,
        "missing_amounts": 0,
        "security_transactions": 2,
        "unresolved_security_references": 1,
        "unnamed_security_references": 0,
        "security_types": {"DEBTINFO": 1},
        "transaction_month_counts_in_date_order": [2],
        "security_transactions_after_cash": 0,
    }
    assert "PRIVATE" not in result.stdout + result.stderr
    assert "MISSING_SECURITY" not in result.stdout + result.stderr
    assert "98765" not in result.stdout + result.stderr
    assert "123.45" not in result.stdout + result.stderr
    assert "2026" not in result.stdout + result.stderr


def test_reports_month_coverage_and_interleaved_security_transactions(tmp_path):
    filename = tmp_path / "synthetic.ofx"
    filename.write_text(
        "<OFX><INVTRANLIST>"
        "<INVBANKTRAN><STMTTRN><DTPOSTED>20260101</DTPOSTED></STMTTRN></INVBANKTRAN>"
        "<BUYSTOCK><INVBUY><INVTRAN><DTTRADE>20260201</DTTRADE></INVTRAN></INVBUY></BUYSTOCK>"
        "<INCOME><INVTRAN><DTTRADE>20260301</DTTRADE></INVTRAN></INCOME>"
        "<INCOME><INVTRAN><DTTRADE>20260302</DTTRADE></INVTRAN></INCOME>"
        "</INVTRANLIST></OFX>",
        encoding="utf-8",
    )
    result = inspect(filename)
    assert result.returncode == 0
    summary = json.loads(result.stdout)
    assert summary["transaction_month_counts_in_date_order"] == [1, 1, 2]
    assert summary["security_transactions_after_cash"] == 3


def test_malformed_input_has_generic_error_without_contents_or_path(tmp_path):
    filename = tmp_path / "PRIVATE_FILENAME.ofx"
    filename.write_text("<OFX><PRIVATE_SECRET>", encoding="utf-8")
    result = inspect(filename)
    assert result.returncode != 0
    assert result.stdout == ""
    assert "Cannot inspect" in result.stderr
    assert "PRIVATE" not in result.stderr


def test_unreadable_input_has_generic_error_without_path(tmp_path):
    result = inspect(tmp_path / "PRIVATE_MISSING.ofx")
    assert result.returncode != 0
    assert result.stdout == ""
    assert "Cannot inspect" in result.stderr
    assert "PRIVATE" not in result.stderr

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


def test_native_parser_summary_counts_fields_without_echoing_financial_text(tmp_path):
    import runpy

    namespace = runpy.run_path(str(TOOL))
    summarize_native = namespace.get("summarize_libofx")
    assert callable(summarize_native), "Native parser diagnostics are not implemented"
    stdout = (
        "ofx_proc_transaction():\n"
        "    Account ID : PRIVATE_ACCOUNT\n"
        "    Total money amount: -98765.43\n"
        "    Financial institution's ID for this transaction: PRIVATE_ID\n"
        "    Investment transaction type: BUYSTOCK (Buy stock)\n"
        "    Unique ID of the security being traded: PRIVATE_TICKER\n"
        "    Extra transaction information (memo): PRIVATE_MEMO\n"
        "ofx_proc_security():\n    Name of the security: PRIVATE_SECURITY\n"
        "ofx_proc_transaction():\n"
        "    Account ID : PRIVATE_ACCOUNT\n"
        "    Financial institution's ID for this transaction: PRIVATE_ID\n"
        "    Investment transaction type: INCOME (Investment income)\n"
        "    Unique ID of the security being traded: PRIVATE_CUSIP\n"
        "ofx_proc_transaction():\n"
        "    Total money amount: 123.45\n"
        "    Investment transaction type: INVBANKTRAN (Cash transfer)\n"
    )
    stderr = "LibOFX ERROR: PRIVATE_ERROR\nLibOFX WARNING: PRIVATE_WARNING\n"
    summary = summarize_native(stdout, stderr, 1)
    assert summary == {
        "exit_code": 1,
        "transactions": 3,
        "transaction_types": {"BUYSTOCK": 1, "INCOME": 1, "INVBANKTRAN": 1},
        "missing_amounts": 1,
        "missing_account_ids": 1,
        "missing_fitids": 1,
        "duplicate_fitids": 1,
        "unresolved_security_references": 1,
        "parser_errors": 1,
        "parser_warnings": 1,
    }
    text = json.dumps(summary)
    assert "PRIVATE" not in text
    assert "98765" not in text
    assert "123.45" not in text


def test_native_cli_never_echoes_subprocess_output_or_errors(
    tmp_path, monkeypatch, capsys
):
    import runpy

    namespace = runpy.run_path(str(TOOL))
    filename = tmp_path / "PRIVATE_FILE.ofx"
    filename.write_text("<OFX></OFX>", encoding="utf-8")
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(
            args,
            1,
            "ofx_proc_transaction():\n    Total money amount: 98765.43\n",
            "LibOFX ERROR: PRIVATE_ERROR at PRIVATE_PATH\n",
        )

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(sys, "argv", [str(TOOL), str(filename), "--ofxdump", "ofxdump"])
    assert namespace["main"]() == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    summary = json.loads(captured.out)
    assert summary["libofx"]["transactions"] == 1
    assert summary["libofx"]["parser_errors"] == 1
    assert "PRIVATE" not in captured.out
    assert "98765" not in captured.out
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args == ["ofxdump", str(filename)]
    assert kwargs.get("capture_output") is True
    assert kwargs.get("timeout") == 30
    assert not kwargs.get("shell", False)


def test_native_subprocess_failure_is_generic(tmp_path, monkeypatch, capsys):
    import runpy

    namespace = runpy.run_path(str(TOOL))
    filename = tmp_path / "PRIVATE_FILE.ofx"
    filename.write_text("<OFX></OFX>", encoding="utf-8")

    def run(args, **kwargs):
        raise FileNotFoundError("PRIVATE_PATH")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(sys, "argv", [str(TOOL), str(filename), "--ofxdump", "ofxdump"])
    assert namespace["main"]() == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Cannot run" in captured.err
    assert "PRIVATE" not in captured.err

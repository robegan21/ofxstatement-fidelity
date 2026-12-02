"""Opt-in tests against the native parser used by GnuCash.

Set FIDELITY_OFXDUMP to the ofxdump executable (from libofx). Only reviewed
synthetic fixtures are passed to this subprocess; output can contain their data.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest
from ofxstatement.ofx import OfxWriter

from ofxstatement_fidelity.plugin import FidelityCSVParser

HERE = Path(__file__).parent
SOURCES = (
    sorted(HERE.glob("*.csv"))
    + sorted((HERE / "fixtures" / "treasury").glob("*.csv"))
    + sorted((HERE / "fixtures" / "netbenefits").glob("*.csv"))
)


@pytest.mark.parametrize("source", SOURCES, ids=lambda source: source.stem)
def test_native_parser_preserves_transactions_and_resolves_securities(source, tmp_path):
    executable = os.environ.get("FIDELITY_OFXDUMP")
    if not executable:
        pytest.skip("Set FIDELITY_OFXDUMP to enable native libofx integration tests")
    statement = FidelityCSVParser(str(source), balance_check="off").parse()
    output = tmp_path / "synthetic.ofx"
    output.write_text(OfxWriter(statement).toxml(), encoding="utf-8")
    result = subprocess.run(
        [executable, str(output)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert "LibOFX ERROR" not in result.stderr, result.stderr
    transactions = result.stdout.split("ofx_proc_transaction():")[1:]
    assert len(transactions) == len(statement.invest_lines)
    ids = re.findall(
        r"Financial institution's ID for this transaction: ([^\r\n]+)", result.stdout
    )
    assert set(ids) == {line.id for line in statement.invest_lines}
    assert len(ids) == len(set(ids))
    # GnuCash skips investment transactions without resolved security metadata.
    for transaction in transactions:
        if "Unique ID of the security being traded:" in transaction:
            assert "ofx_proc_security():" in transaction
            assert "Name of the security:" in transaction

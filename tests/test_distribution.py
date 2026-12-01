"""Installer checks; CI supplies a freshly built wheel via FIDELITY_DIST."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.fixture
def built_wheel():
    distribution_dir = os.environ.get("FIDELITY_DIST")
    if distribution_dir is None:
        pytest.skip("Set FIDELITY_DIST to check a freshly built distribution")
    wheels = list(Path(distribution_dir).glob("ofxstatement_fidelity-*.whl"))
    assert len(wheels) == 1, "Expected exactly one freshly built plugin wheel"
    return wheels[0].resolve()


@pytest.mark.parametrize("version,accepted", [("3.9", False), ("3.10", True)])
def test_installer_enforces_supported_python(built_wheel, tmp_path, version, accepted):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "download",
            "--no-deps",
            "--no-index",
            "--only-binary=:all:",
            "--find-links",
            str(built_wheel.parent),
            "--dest",
            str(tmp_path),
            "--python-version",
            version,
            "ofxstatement-fidelity",
        ],
        capture_output=True,
        text=True,
    )
    if accepted:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode != 0, "Installer accepted unsupported Python 3.9"
        assert "requires a different Python" in result.stderr

"""Arayüzün deneme destesi ve regex isteği yardımcıları (web/probe.js) node ile denenir."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_probe_yardimcilari():
    script = Path(__file__).with_name("probe_check.js")
    result = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"

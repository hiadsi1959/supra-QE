#!/usr/bin/env python3
"""Exécute tests/test_ph_timing.js (chrono ph.x reprise) via Node."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JS_TEST = ROOT / "tests" / "test_ph_timing.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="node absent")
def test_ph_timing_js():
    r = subprocess.run(
        ["node", str(JS_TEST)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert r.returncode == 0, (r.stdout or "") + (r.stderr or "")
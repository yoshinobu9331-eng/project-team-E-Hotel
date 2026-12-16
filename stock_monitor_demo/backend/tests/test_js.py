"""Run the browser-helper tests (tests/js/*.test.mjs) with Node's built-in test runner."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

JS_TESTS = Path(__file__).parent / "js"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_browser_helpers_pass_their_javascript_tests():
    result = subprocess.run(
        ["node", "--test", *map(str, sorted(JS_TESTS.glob("*.test.mjs")))],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]

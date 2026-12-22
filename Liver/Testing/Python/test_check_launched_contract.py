# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""Contract of ``check_launched.py``: which launched runs count as green.

Each case runs the real checker and the real driver as child processes on
throwaway tests, without Slicer.  ``launched_crash_selftest`` covers the
same path with a real Slicer.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_CHECKER = os.path.join(_HERE, "check_launched.py")
_DRIVER = os.path.join(_HERE, "run_pytest_launched.py")
_CRASH = os.path.join(os.path.dirname(_HERE), "CrashOnPurpose")

_TWO_PASSES = """
    def test_a(): pass
    def test_b(): pass
"""

# Stands in for a launcher that hides the outcome of what it started.
_HIDES_EXIT_CODE = "import subprocess, sys; subprocess.run([sys.executable, *sys.argv[1:]])"


def _root(tmp_path, name: str, body: str = "") -> str:
    root = tmp_path / name
    root.mkdir()
    if body:
        (root / f"test_{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")
    return str(root)


def _check(mode: list[str], targets: list[str], hide_exit_code: bool = False):
    command = [sys.executable]
    if hide_exit_code:
        command += ["-c", _HIDES_EXIT_CODE]
    return subprocess.run(
        [sys.executable, _CHECKER, *mode, *command, _DRIVER, "--", *targets],
        capture_output=True,
        text=True,
        timeout=300,
        env={**os.environ, "SLICER_PYTEST_LAUNCHED_FORCE_SYSEXIT": "1"},
    )


def _assert_red(result, reason: str) -> None:
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert reason in result.stdout, output


def test_complete_run_is_green(tmp_path):
    roots = [_root(tmp_path, "one", _TWO_PASSES), _root(tmp_path, "two", _TWO_PASSES)]
    result = _check(["--min-passed", "4"], roots)
    assert result.returncode == 0, result.stdout + result.stderr


def test_too_few_passes_is_red(tmp_path):
    result = _check(["--min-passed", "3"], [_root(tmp_path, "one", _TWO_PASSES)])
    _assert_red(result, "2 tests passed, at least 3 expected")


@pytest.mark.parametrize(
    "second", ["", "import pytest\ndef test_s(): pytest.skip('module missing')\n"], ids=["empty", "all-skipped"]
)
def test_root_without_a_pass_is_red(tmp_path, second):
    roots = [_root(tmp_path, "one", _TWO_PASSES), _root(tmp_path, "two", second)]
    _assert_red(_check(["--min-passed", "1"], roots), "no test passed in " + roots[1])


def test_failing_test_is_red(tmp_path):
    root = _root(tmp_path, "one", _TWO_PASSES + "    def test_c(): assert False\n")
    _assert_red(_check(["--min-passed", "1"], [root]), "exit code 1")


def test_exit_with_zero_partway_is_red(tmp_path):
    root = _root(tmp_path, "one", "import os\ndef test_a(): pass\ndef test_b(): os._exit(0)\n")
    _assert_red(_check(["--min-passed", "1"], [root]), "no end-of-run marker")


def test_child_driver_does_not_write_the_marker(tmp_path):
    """The suite runs the driver as a child; only the outer run may finish."""
    inner = _root(tmp_path, "inner", _TWO_PASSES)
    outer = _root(
        tmp_path,
        "outer",
        f"""
        import os, subprocess, sys
        def test_a():
            subprocess.run([sys.executable, {_DRIVER!r}, "--", {inner!r}], check=True)
        def test_b():
            os._exit(0)
        """,
    )
    _assert_red(_check(["--min-passed", "1"], [outer]), "no end-of-run marker")


def test_crash_is_red_even_if_the_exit_code_is_hidden(tmp_path):
    root = _root(tmp_path, "one", "import os, signal\ndef test_a(): os.kill(os.getpid(), signal.SIGSEGV)\n")
    result = _check(["--min-passed", "1"], [root], hide_exit_code=True)
    _assert_red(result, "no end-of-run marker")


def test_self_test_is_green_on_a_reported_crash():
    result = _check(["--expect-crash"], [_CRASH])
    assert result.returncode == 0, result.stdout + result.stderr


def test_self_test_is_red_if_the_crash_is_hidden():
    result = _check(["--expect-crash"], [_CRASH], hide_exit_code=True)
    _assert_red(result, "Slicer crashed but the exit code is 0")


def test_self_test_is_red_if_nothing_crashed(tmp_path):
    result = _check(["--expect-crash"], [_root(tmp_path, "one", _TWO_PASSES)])
    _assert_red(result, "the deliberate crash was never reached")

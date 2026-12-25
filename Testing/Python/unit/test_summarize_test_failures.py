# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""The coverage job's last step must name each failed test with its first error."""

from __future__ import annotations

import pathlib
import subprocess
import sys

_SCRIPT = pathlib.Path(__file__).resolve().parents[3] / ".github/scripts/summarize_test_failures.py"

_CTEST_LOG = """\
test 1
1: ERROR this belongs to a test that passed
1/3 Test #1: good ............   Passed    0.01 sec
2: E   assert 1 == 2
2: \x1b[31mFAILED\x1b[0m test_x.py::test_a - assert 1 == 2
2: ERROR test_y.py - ImportError: no module named z
3: starting
3: vtkFoo.cxx:12: error: wrong bounds
3: another error
33: error of test 33

67% tests passed, 2 tests failed out of 3

The following tests FAILED:
\t  2 - pytest_row (Failed)                 pytest;offscreen
\t  3 - vtkFooTest (SEGFAULT)
Errors while running CTest
"""


def _run(*paths) -> str:
    result = subprocess.run([sys.executable, str(_SCRIPT), *map(str, paths)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_ctest_log_names_each_failed_test_with_its_first_error(tmp_path):
    log = tmp_path / "ctest.log"
    log.write_text(_CTEST_LOG, encoding="utf-8")
    assert _run(log).splitlines() == [
        "== ctest.log",
        "pytest_row (Failed)",
        "    FAILED test_x.py::test_a - assert 1 == 2",
        "    ERROR test_y.py - ImportError: no module named z",
        "vtkFooTest (SEGFAULT)",
        "    vtkFoo.cxx:12: error: wrong bounds",
    ]


def test_long_pytest_log_is_cut(tmp_path):
    log = tmp_path / "pytest.log"
    log.write_text("".join(f"FAILED t.py::test_{i} - {'x' * 999}\n" for i in range(40)), encoding="utf-8")
    lines = _run(log).splitlines()
    assert lines[-1] == "... and 15 more"
    assert len(lines) == 27
    assert max(map(len, lines)) == 300


def test_run_that_died_shows_where_it_stopped(tmp_path):
    log = tmp_path / "killed.log"
    log.write_text("collected 9 items\nFatal Python error: Aborted\n", encoding="utf-8")
    assert "Fatal Python error: Aborted" in _run(log)


def test_missing_log_is_reported(tmp_path):
    assert "no log" in _run(tmp_path / "absent.log")

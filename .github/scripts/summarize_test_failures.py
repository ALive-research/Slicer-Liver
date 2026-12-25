# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""Repeat the failed tests, each with its first error, from saved test logs.

The coverage job prints thousands of lines after its tests, so the reason for
a red job is far from the end of the log.  Its last step runs this script to
put the reason there.

Usage: summarize_test_failures.py <log>...

Each log is the output of ``ctest -V`` or of ``pytest`` (with ``-ra``, as set
in pytest.ini).  The script only reports; it always exits with 0.
"""

import os
import re
import sys

MAX_TESTS = 25
MAX_ERRORS = 25
MAX_WIDTH = 300

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_CTEST_ROW = re.compile(r"\s+(\d+) - (\S+) \((.+?)\)")
_PYTEST_ROW = re.compile(r"(FAILED|ERROR) \S")
_ERROR = re.compile(r"error|fail|exception|assert|segmentation|abort|not found", re.IGNORECASE)


def _first_errors(lines):
    """pytest's own failure rows, else the first error-like line, else the last line."""
    rows = [line for line in lines if _PYTEST_ROW.match(line)]
    if rows:
        more = len(rows) - MAX_ERRORS
        return rows[:MAX_ERRORS] + ([f"... and {more} more"] if more > 0 else [])
    lines = [line for line in lines if line.strip()]
    return [line for line in lines if _ERROR.search(line)][:1] or lines[-1:]


def summarize(text):
    """Return the summary lines for one log; empty if it shows no failure."""
    lines = _ANSI.sub("", text).splitlines()
    if "The following tests FAILED:" not in lines:
        rows = [line for line in lines if _PYTEST_ROW.match(line)]
        return _first_errors(rows) if rows else []

    start = len(lines) - lines[::-1].index("The following tests FAILED:")
    failed = [match for match in map(_CTEST_ROW.match, lines[start:]) if match]
    summary = []
    for number, name, reason in (match.groups() for match in failed[:MAX_TESTS]):
        # ``ctest -V`` starts every output line of test N with "N: ".
        output = [line[len(number) + 2 :] for line in lines if line.startswith(f"{number}: ")]
        summary.append(f"{name} ({reason})")
        summary += ["    " + line.strip() for line in _first_errors(output)]
    if len(failed) > MAX_TESTS:
        summary.append(f"... and {len(failed) - MAX_TESTS} more tests")
    return summary


def main(paths):
    for path in paths:
        print(f"== {os.path.basename(path)}")
        try:
            with open(path, encoding="utf-8", errors="replace") as log:
                text = log.read()
        except OSError:
            print("no log: the step did not get as far as its tests")
            continue
        # A run that died early has no list of failures; show where it stopped.
        lines = summarize(text) or ["no failed test listed; the log ends with:"] + text.splitlines()[-5:]
        for line in lines:
            print(line[:MAX_WIDTH])


if __name__ == "__main__":
    main(sys.argv[1:])

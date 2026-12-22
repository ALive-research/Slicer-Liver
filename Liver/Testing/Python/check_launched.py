# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""Start the launched-Slicer pytest run and judge it from outside.

Usage::

    check_launched.py --min-passed N COMMAND...

COMMAND is the Slicer command line that runs ``run_pytest_launched.py``.
That driver dies with Slicer, so it cannot report a crash itself, and an
exit code of 0 does not prove that the suite ran.  ``--min-passed``
therefore succeeds only if all of these hold:

* the command exited with 0;
* the driver wrote its end-of-run marker;
* at least N tests passed in total;
* at least one test passed in every test root.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile


def _run(command: list[str]) -> tuple[int, dict | None]:
    """Run the command; return its exit code and the marker."""
    with tempfile.TemporaryDirectory() as tmp:
        result = os.path.join(tmp, "result.json")
        env = {**os.environ, "LIVER_PYTEST_RESULT": result}
        code = subprocess.run(command, env=env).returncode
        marker = None
        if os.path.exists(result):
            with open(result, encoding="utf-8") as f:
                marker = json.load(f)
        return code, marker


def _problems(code: int, marker: dict | None, min_passed: int) -> list[str]:
    problems = []
    if code != 0:
        problems.append(f"exit code {code}")
    if marker is None:
        problems.append("no end-of-run marker: the suite did not finish")
        return problems
    total = sum(marker["passed"].values())
    print(f"[check_launched] {total} passed: {marker['passed']}", flush=True)
    if total < min_passed:
        problems.append(f"{total} tests passed, at least {min_passed} expected")
    problems += [f"no test passed in {root}" for root, n in marker["passed"].items() if n == 0]
    return problems


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[0] == "--min-passed":
        min_passed = int(argv[1])
        code, marker = _run(argv[2:])
        problems = _problems(code, marker, min_passed)
    else:
        print(__doc__, file=sys.stderr)
        return 2
    for problem in problems:
        print(f"[check_launched] FAILED: {problem}", flush=True)
    if not problems:
        print("[check_launched] OK", flush=True)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

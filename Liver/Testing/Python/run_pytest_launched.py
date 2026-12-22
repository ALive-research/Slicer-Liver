# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""Launched-Slicer pytest driver.

Slicer runs this thin script via ``--python-script`` so the project
pytest tree executes inside a live ``qSlicerApplication``.  This is the
ADDITIVE counterpart to the bare ``PythonSlicer -m pytest`` path
(ADR-0008 §1): the same ``test_liver_shell_*`` files run, but now the
widget-level tests actually execute instead of skipping via
``conftest._require_qt_widget``.

Why a driver is needed
----------------------
``Slicer --no-main-window --python-script`` does NOT auto-exit when the
script returns: control falls back into Slicer's QApplication event
loop, which keeps running until something calls ``slicer.app.exit()``.
A plain ``pytest.main()`` return value is therefore swallowed and the
process hangs until the CTest / workflow timeout fires AND reports the
wrong status.  This driver closes that gap by funnelling pytest's
integer exit code through ``slicer.util.exit`` -- the exit-propagation
pattern proven by ``LiverResections/Testing/Python/replay_test.py``
(``_exit`` helper).

Argv contract
-------------
Test roots are passed as trailing positional arguments after a ``--``
separator (the convention used by ``replay_test`` / ``capture_baseline``
for ``--python-script`` arg slicing): everything after the first
``--`` is forwarded verbatim to ``pytest.main`` as the list of roots.

Fail-closed posture (ADR-0008 §6)
---------------------------------
The driver propagates pytest's integer exit code unchanged and never
collapses a non-zero code to 0.  In particular:

* test failure / error -> non-zero (propagated);
* collection / import error -> non-zero (propagated);
* ``NO_TESTS_COLLECTED`` (pytest exit 5) -> non-zero (propagated).

A launched harness whose entire purpose is running a known, non-empty
set of test roots must treat "a declared root collected nothing" as a
broken invocation, not a green run.  Because pytest already returns a
non-zero code for every one of these, faithful propagation IS the
fail-closed guarantee -- the driver must not remap any of them to 0.

End-of-run marker
-----------------
An exit code cannot tell "everything ran" from "the process ended early
with 0", from "every test skipped", or from "one of several roots was
empty".  When ``LIVER_PYTEST_RESULT`` names a file, the driver writes the
exit code and the number of passes per root there after pytest returns.
``check_launched.py``, which starts Slicer for CTest, reads it.

See also
--------
* Docs/adr/0008-testing-strategy.md §1, §6
* LiverResources/Testing/Python/replay_test.py -- ``_exit`` precedent
"""

from __future__ import annotations

import json
import os
import sys

# Path of the end-of-run marker; set by check_launched.py.
_RESULT_ENV = "LIVER_PYTEST_RESULT"

# Test-only escape hatch.  The contract self-test
# (test_run_pytest_launched_contract.py) drives this script as a
# subprocess to assert exit-code propagation, but runs it WITHOUT a
# launched QApplication event loop -- under PythonSlicer ``slicer`` is
# importable yet ``slicer.util.exit`` cannot propagate a code with no
# loop to quit.  When this variable is set the driver routes through
# ``sys.exit`` (faithful in any interpreter), so the self-test checks
# the propagation logic deterministically.  The real ``pytest_launched``
# harness leaves it unset and uses ``slicer.util.exit`` (the launched
# event loop carries the code out, per the replay_test precedent).
_FORCE_SYSEXIT_ENV = "SLICER_PYTEST_LAUNCHED_FORCE_SYSEXIT"


def _test_roots(argv: list[str]) -> list[str]:
    """Extract the trailing test roots from the process argv.

    Everything after the first ``--`` separator is the list of pytest
    roots.  When no ``--`` is present (e.g. a developer invokes the
    driver directly with bare positionals), fall back to all positional
    arguments after the script name.  An empty result is left empty:
    ``pytest.main([])`` then collects from the configured ``testpaths``
    in ``pytest.ini``, which is the intended default for an in-tree run.
    """
    if "--" in argv:
        return argv[argv.index("--") + 1:]
    return argv[1:]


def _unshadow_pypi_packaging() -> None:
    """Drop a ``slicer`` package dir from ``sys.path`` when it shadows ``packaging``.

    In some Slicer builds the ``slicer`` *package directory itself* lands on
    ``sys.path`` (not merely its parent), so the ``packaging.py`` it bundles
    shadows the real ``site-packages/packaging`` package.  pytest's
    ``_checkversion`` then runs ``from packaging.version import Version`` and
    crashes at startup with ``'packaging' is not a package`` -- which is why a
    launched pytest run could only be exercised on CI, never locally.

    Remove any ``sys.path`` entry that is a ``slicer`` package dir carrying a
    ``packaging.py``, and evict a half-imported single-module ``packaging`` so
    the next import resolves to the real package.  No-op when the shadow is
    absent (e.g. CI), so it is safe everywhere.
    """
    cleaned = [
        p
        for p in sys.path
        if not (
            p
            and os.path.basename(os.path.normpath(p)) == "slicer"
            and os.path.isfile(os.path.join(p, "packaging.py"))
        )
    ]
    if len(cleaned) != len(sys.path):
        sys.path[:] = cleaned
        shadow = sys.modules.get("packaging")
        if shadow is not None and not hasattr(shadow, "__path__"):
            sys.modules.pop("packaging", None)


class _PassCounter:
    """Pytest plugin: count the passed tests under each test root."""

    def __init__(self, args: list[str]) -> None:
        # The arguments may include pytest options; only paths are roots.
        self.passed = {arg: 0 for arg in args if os.path.exists(arg)}
        self._root_of: dict[str, str] = {}

    def pytest_itemcollected(self, item) -> None:
        path = os.path.realpath(item.path)
        for root in self.passed:
            real_root = os.path.realpath(root)
            if path == real_root or path.startswith(real_root + os.sep):
                self._root_of[item.nodeid] = root
                return

    def pytest_runtest_logreport(self, report) -> None:
        # An unexpected pass of an xfail test is not a pass, as in pytest's
        # own summary.
        if report.when == "call" and report.passed and not hasattr(report, "wasxfail"):
            root = self._root_of.get(report.nodeid)
            if root is not None:
                self.passed[root] += 1


def main(argv: list[str] | None = None) -> int:
    """Run pytest against the supplied roots and return its exit code.

    Returns pytest's integer exit code unchanged -- including the
    non-zero ``NO_TESTS_COLLECTED`` (5) and collection-error codes -- so
    the fail-closed contract holds (ADR-0008 §6).
    """
    if argv is None:
        argv = sys.argv

    # Taken out of the environment before any test runs: the suite starts
    # this driver again as a child process (its contract test), and a child
    # that inherited the path would write the marker mid-run.
    result_path = os.environ.pop(_RESULT_ENV, None)

    _unshadow_pypi_packaging()
    _disable_quit_on_last_window_closed()

    import pytest

    args = _test_roots(argv)
    counter = _PassCounter(args)
    code = int(pytest.main(args, plugins=[counter]))
    if result_path:
        with open(result_path, "w", encoding="utf-8") as marker:
            json.dump({"exit_code": code, "passed": counter.passed}, marker)
    return code


def _disable_quit_on_last_window_closed() -> None:
    """Stop a test's window teardown from quitting the app mid-suite.

    With ``--no-main-window`` Qt's default ``quitOnLastWindowClosed`` is true,
    so a test that creates and then destroys a top-level widget (e.g. the
    workflow arena's standalone ``qMRMLThreeDWidget``) QUEUES an application
    quit on ``lastWindowClosed``.  The first later test that spins the event
    loop delivers it -> ``aboutToQuit`` -> the module manager unloads every
    module mid-run -> all later ``slicer.modules.<name>`` consults fail with a
    false "module not registered" (mass attribute wipe observed: 169 -> 4).
    Disabling the flag keeps the suite in one live application; the driver's
    ``_exit`` still terminates explicitly.
    """
    try:
        import slicer  # type: ignore[import-not-found]

        slicer.app.setQuitOnLastWindowClosed(False)
    except Exception as exc:  # pragma: no cover - best-effort
        print(f"[launched] quitOnLastWindowClosed not disabled: {exc!r}", flush=True)


def _exit(code: int) -> None:
    """Terminate the process even when running inside Slicer.

    Inside a launched Slicer the pytest verdict is already decided when
    this runs, but the ORDERLY teardown path (``slicer.util.exit`` ->
    QApplication shutdown -> VTK/GL context destruction) aborts in glibc
    with heap corruption on this stack -- an exit-time crash that turned
    fully green launched rows into CTest failures the moment the row
    became a hard gate.  The harness therefore hard-exits via
    ``os._exit`` after flushing the streams: the process reports pytest's
    exit code and skips the corrupting teardown entirely.  Trade-off:
    at-exit leak reporting is forfeited in this row; the per-test scene
    leak guard in conftest covers leak detection DURING the run.

    Fall back to ``sys.exit`` for the standalone CPython invocation (the
    harness self-test in ``test_run_pytest_launched_contract.py``, or a
    local lint run).  Same shape as ``replay_test._exit``.
    """
    if os.environ.get(_FORCE_SYSEXIT_ENV) == "1":
        sys.exit(code)
    try:
        import slicer  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        sys.exit(code)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(int(code))


if __name__ == "__main__":
    _exit(main())

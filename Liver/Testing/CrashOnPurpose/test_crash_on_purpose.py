# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""Crash Slicer on purpose, for the ``launched_crash_selftest`` CTest row.

In a directory of its own so that no ordinary test root contains it.  The
row passes the directory, not this file: Slicer takes a ``.py`` file on its
command line as the script to run and then ignores ``--python-script``.
"""

import os
import signal

import pytest


def test_before_the_crash():
    pass


def test_crash():
    reached = os.environ.get("LIVER_CRASH_REACHED")
    if not reached:
        pytest.skip("only crashes under check_launched.py --expect-crash")
    with open(reached, "w", encoding="utf-8"):
        pass
    os.kill(os.getpid(), signal.SIGSEGV)


def test_after_the_crash():
    pass

# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""ADR-0042 — the TotalSegmentator extension is a soft prerequisite.

Pins the wrapper's three backend states and its setup path, with the
extension, its logic and the installed package metadata MOCKED through the
wrapper's call-path seams (``_extensionPresent`` / ``_extensionLogic`` /
``_distributionVersion`` / ``_confirmInstall``):

  * extension missing            -> ``BACKEND_EXTENSION_MISSING``; nothing is
    installed and no dialog is shown (no pip fallback);
  * extension present, Python requirements absent or too old
                                 -> ``BACKEND_REQUIREMENTS_MISSING``; setup goes
    through the extension's ``setupPythonRequirements()`` after the surgeon's
    confirmation (ADR-0024's confirmation UX, kept);
  * everything present           -> ``BACKEND_READY``; no dialog, no setup.

Pure-Python: the wrapper is loaded from its source file as a PRIVATE module
object (never registered in ``sys.modules``), so each test gets fresh module
state and the shared launched-Slicer interpreter is never touched.  Runs bare
and launched alike.
"""

from __future__ import annotations

import importlib.util
import os
import re

import pytest

_WRAPPER_PATH = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__),
        os.pardir,
        os.pardir,
        "LiverSegmentationLib",
        "ToolWrappers",
        "TotalSegmentator.py",
    )
)

_READY_VERSIONS = {"TotalSegmentator": "2.14.0", "torch": "2.5.1", "nnunetv2": "2.7.0"}


class _FakeInstallError(Exception):
    """Shape of the extension's ``InstallError`` (``restartRequired`` flag)."""

    def __init__(self, message, restartRequired=False):
        super().__init__(message)
        self.restartRequired = restartRequired


class _FakeLogic:
    """Stand-in for ``TotalSegmentatorLogic``: setup fills the metadata."""

    def __init__(self, versions, installs=None, error=None):
        self._versions = versions
        self._installs = installs if installs is not None else dict(_READY_VERSIONS)
        self._error = error
        self.setup_calls = 0

    def setupPythonRequirements(self, upgrade=False):
        self.setup_calls += 1
        if self._error is not None:
            raise self._error
        self._versions.update(self._installs)


@pytest.fixture
def wrapper():
    spec = importlib.util.spec_from_file_location(
        "_liverseg_totalseg_wrapper_under_test", _WRAPPER_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def backend(wrapper, monkeypatch):
    """Mocked environment; tweak ``state`` then call the wrapper."""
    state = {
        "present": True,
        "versions": {},
        "logic": None,
        "confirm": True,
        "confirm_calls": 0,
        "logic_calls": 0,
    }

    def _confirm(parent=None):
        state["confirm_calls"] += 1
        return state["confirm"]

    def _logic():
        state["logic_calls"] += 1
        return state["logic"]

    monkeypatch.setattr(wrapper, "_extensionPresent", lambda: state["present"])
    monkeypatch.setattr(wrapper, "_extensionLogic", _logic)
    monkeypatch.setattr(
        wrapper, "_distributionVersion", lambda name: state["versions"].get(name)
    )
    monkeypatch.setattr(wrapper, "_confirmInstall", _confirm)
    return state


# --------------------------------------------------------------------------- #
# Detection: the three states.
# --------------------------------------------------------------------------- #


def test_extension_missing_is_its_own_state(wrapper, backend):
    backend["present"] = False
    backend["versions"] = dict(_READY_VERSIONS)  # even a stray pip package
    state, detail = wrapper.backendStatus()
    assert state == wrapper.BACKEND_EXTENSION_MISSING
    assert "Extensions Manager" in detail


def test_extension_present_without_requirements(wrapper, backend):
    backend["versions"] = {"torch": "2.5.1"}
    state, detail = wrapper.backendStatus()
    assert state == wrapper.BACKEND_REQUIREMENTS_MISSING
    assert "TotalSegmentator" in detail and "nnunetv2" in detail
    assert "torch" not in detail


def test_extension_present_with_requirements_is_ready(wrapper, backend):
    backend["versions"] = dict(_READY_VERSIONS)
    state, detail = wrapper.backendStatus()
    assert state == wrapper.BACKEND_READY
    assert "2.14.0" in detail


def test_package_older_than_floor_needs_setup(wrapper, backend):
    backend["versions"] = {**_READY_VERSIONS, "TotalSegmentator": "2.3.0"}
    state, detail = wrapper.backendStatus()
    assert state == wrapper.BACKEND_REQUIREMENTS_MISSING
    assert "2.3.0" in detail and wrapper.TOTALSEGMENTATOR_MIN_VERSION in detail


def test_version_floor_compares_numerically(wrapper):
    assert wrapper._versionAtLeast("2.10.0", "2.4.0")
    assert wrapper._versionAtLeast("2.4.0", "2.4.0")
    assert not wrapper._versionAtLeast("2.3.9", "2.4.0")


# --------------------------------------------------------------------------- #
# Setup path: ensureBackendInstalled.
# --------------------------------------------------------------------------- #


def test_ready_backend_needs_no_dialog_and_no_setup(wrapper, backend):
    backend["versions"] = dict(_READY_VERSIONS)
    assert wrapper.ensureBackendInstalled() is True
    assert backend["confirm_calls"] == 0
    assert backend["logic_calls"] == 0


def test_missing_extension_installs_nothing(wrapper, backend):
    backend["present"] = False
    assert wrapper.ensureBackendInstalled() is False
    assert backend["confirm_calls"] == 0, "no dialog: there is nothing to set up"
    assert backend["logic_calls"] == 0, "no logic lookup and no pip fallback"
    assert "Extensions Manager" in wrapper.unavailableReason()


def test_setup_goes_through_the_extension_after_confirmation(wrapper, backend):
    logic = _FakeLogic(backend["versions"])
    backend["logic"] = logic
    assert wrapper.ensureBackendInstalled() is True
    assert backend["confirm_calls"] == 1
    assert logic.setup_calls == 1
    assert wrapper.backendStatus()[0] == wrapper.BACKEND_READY


def test_confirm_false_skips_only_our_dialog(wrapper, backend):
    logic = _FakeLogic(backend["versions"])
    backend["logic"] = logic
    assert wrapper.ensureBackendInstalled(confirm=False) is True
    assert backend["confirm_calls"] == 0
    assert logic.setup_calls == 1


def test_declined_setup_runs_nothing(wrapper, backend):
    logic = _FakeLogic(backend["versions"])
    backend["logic"] = logic
    backend["confirm"] = False
    assert wrapper.ensureBackendInstalled() is False
    assert logic.setup_calls == 0
    assert "declined" in wrapper.unavailableReason()


def test_setup_failure_is_logged_and_reported(wrapper, backend, caplog):
    backend["logic"] = _FakeLogic(
        backend["versions"],
        error=_FakeInstallError(
            "This module requires PyTorch extension. Install it from the "
            "Extensions Manager."
        ),
    )
    with caplog.at_level("ERROR"):
        assert wrapper.ensureBackendInstalled() is False
    assert "PyTorch extension" in wrapper.unavailableReason()
    assert any("PyTorch extension" in r.getMessage() for r in caplog.records)
    assert any(r.exc_info for r in caplog.records), "full traceback in the log"


def test_restart_required_is_surfaced(wrapper, backend):
    backend["logic"] = _FakeLogic(
        backend["versions"],
        error=_FakeInstallError("numpy was updated", restartRequired=True),
    )
    assert wrapper.ensureBackendInstalled() is False
    assert "restart Slicer" in wrapper.unavailableReason()


def test_setup_that_leaves_requirements_missing_fails(wrapper, backend):
    backend["logic"] = _FakeLogic(backend["versions"], installs={"torch": "2.5.1"})
    assert wrapper.ensureBackendInstalled() is False
    assert "nnunetv2" in wrapper.unavailableReason()


def test_unavailable_logic_fails_cleanly(wrapper, backend):
    backend["logic"] = None
    assert wrapper.ensureBackendInstalled() is False
    assert "could not be loaded" in wrapper.unavailableReason()


def test_success_clears_a_previous_failure(wrapper, backend):
    backend["confirm"] = False
    assert wrapper.ensureBackendInstalled() is False
    backend["confirm"] = True
    backend["logic"] = _FakeLogic(backend["versions"])
    assert wrapper.ensureBackendInstalled() is True
    assert wrapper.unavailableReason().startswith("TotalSegmentator 2.14.0")


def test_run_raises_typed_error_with_reason(wrapper, backend):
    backend["present"] = False
    with pytest.raises(wrapper.TotalSegmentatorNotInstalled, match="Extensions Manager"):
        wrapper.run()


# --------------------------------------------------------------------------- #
# Source conformance: no own pip install of the backend remains.
# --------------------------------------------------------------------------- #


def test_wrapper_has_no_pip_install_of_the_backend():
    source = open(_WRAPPER_PATH, encoding="utf-8").read()
    code = re.sub(r'""".*?"""', "", source, flags=re.S)  # drop docstrings
    assert "pip_install(" not in code, (
        "the wrapper must not pip-install TotalSegmentator itself; the "
        "extension's setupPythonRequirements() is the only install path "
        "(ADR-0042)."
    )
    assert "TOTALSEGMENTATOR_REQUIREMENT" not in source


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))

# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""TotalSegmentator tool wrapper — AI backend for Stage 2.

ADR-0042 (superseding ADR-0024 §"Lazy install for AI backends"): the
TotalSegmentator Slicer *extension* is a soft prerequisite, checked at run
time and NOT declared as an ``EXTENSION_DEPENDS``.  Its Python requirements
(PyTorch, nnU-Net, the TotalSegmentator package) are installed by the
extension's own ``TotalSegmentatorLogic.setupPythonRequirements()`` after an
explicit surgeon confirmation.  This wrapper never pip-installs anything.

The backend is in one of three states (:func:`backendStatus`):

  * ``BACKEND_EXTENSION_MISSING``    — the TotalSegmentator module is not
    loaded; the surgeon must install the extension (nothing to set up here);
  * ``BACKEND_REQUIREMENTS_MISSING`` — the module is loaded but its Python
    requirements are absent or older than :data:`TOTALSEGMENTATOR_MIN_VERSION`;
  * ``BACKEND_READY``                — inference can run.

Import-time purity (pinned by
``Testing/Python/test_liversegmentation_import_purity.py``): this module must
import cleanly with no network and no model download.  ``slicer``, the
TotalSegmentator module logic and the ``totalsegmentator`` package are reached
on the call path only, and the requirement check reads package metadata
without importing the packages.

On install failure (missing PyTorch/NNUNet extension, network, disk, user
cancel) the wrapper logs the full error, keeps a short reason for the status
surface (:func:`unavailableReason`) and leaves the manual Segment-Editor path
available (ADR-0024 §"Failure paths").
"""

from __future__ import annotations

import logging
import re

#
# Soft-prerequisite contract (ADR-0042).  Module-level named constants so the
# confirmation copy, the version floor and the state names are grep-able and
# editable in one place.
#

#: Human-readable download-size estimate shown in the install-confirm dialog.
TOTALSEGMENTATOR_DOWNLOAD_SIZE = "~3 GB"

#: Name of the Slicer module the TotalSegmentator extension registers.
TOTALSEGMENTATOR_MODULE_NAME = "TotalSegmentator"

#: Oldest TotalSegmentator Python package whose CLI and task names
#: (``total`` / ``liver_vessels``, ``--roi_subset``) the inference targets
#: below rely on.  The extension pins its own (newer) revision; the floor
#: only rejects a stale package left from an earlier install.
TOTALSEGMENTATOR_MIN_VERSION = "2.4.0"

#: Python distributions the extension's setup installs and a backend run
#: needs.  Checked through package metadata, never by importing them.
REQUIRED_DISTRIBUTIONS = ("TotalSegmentator", "torch", "nnunetv2")

#: The importable backend package name (distinct from the PyPI project name).
BACKEND_MODULE_NAME = "totalsegmentator"

#: Backend states reported by :func:`backendStatus`.
BACKEND_EXTENSION_MISSING = "extension-missing"
BACKEND_REQUIREMENTS_MISSING = "requirements-missing"
BACKEND_READY = "ready"

#: Backend task specs per structure-card SCT code.  Mirrors the
#: ``Resources/Terminology/LabelToSCT/TotalSegmentator.json`` bridge
#: (ADR-0011); ``labels`` names the per-class output files the backend
#: writes into the output directory.  ``fast`` marks tasks with a
#: CPU-viable 3 mm fast variant (``total`` only; ``liver_vessels`` has
#: none).  Hepatic vein maps to the combined ``liver_vessels`` class —
#: deliberately over-inclusive until the Kumar-Oram per-vessel
#: refinement lands (the bridge JSON records the same caveat for the
#: combined portal label).
INFERENCE_TARGETS = {
    # Liver (SCT 10200004)
    "10200004": {
        "task": "total",
        "roi_subset": ["liver"],
        "labels": ["liver"],
        "fast": True,
    },
    # Portal vein (SCT 32764006) — TS combines portal + splenic.
    "32764006": {
        "task": "total",
        "roi_subset": ["portal_vein_and_splenic_vein"],
        "labels": ["portal_vein_and_splenic_vein"],
        "fast": True,
    },
    # Hepatic vein (SCT 8993003) — combined intrahepatic vessels.
    "8993003": {
        "task": "liver_vessels",
        "roi_subset": None,
        "labels": ["liver_vessels"],
        "fast": False,
    },
    # Mass (SCT 4147007)
    "4147007": {
        "task": "liver_vessels",
        "roi_subset": None,
        "labels": ["liver_tumor"],
        "fast": False,
    },
}


class TotalSegmentatorNotInstalled(RuntimeError):
    """Raised when the backend is unavailable (extension, setup or decline)."""


#: Short reason of the last failed :func:`ensureBackendInstalled` (``None``
#: after a success).  Read through :func:`unavailableReason`.
_lastFailure: str | None = None


def _extensionPresent() -> bool:
    """True iff the TotalSegmentator Slicer module is loaded in this Slicer.

    Asks the module manager only — no module widget or logic is created, so
    the status row can poll it cheaply.
    """
    try:
        import slicer

        return bool(slicer.app.moduleManager().module(TOTALSEGMENTATOR_MODULE_NAME))
    except Exception:  # noqa: BLE001 — no app / no module manager: absent
        return False


def _extensionLogic():
    """The TotalSegmentator module's logic, or ``None`` when unavailable."""
    import slicer

    try:
        return slicer.util.getModuleLogic(TOTALSEGMENTATOR_MODULE_NAME)
    except RuntimeError:
        return None


def _distributionVersion(name: str) -> str | None:
    """Installed version of distribution ``name`` (metadata only), or None."""
    import importlib.metadata

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _versionAtLeast(installed: str, minimum: str) -> bool:
    """``installed >= minimum`` (PEP 440; numeric fallback without packaging)."""
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError:  # pragma: no cover — Slicer ships packaging

        def _key(text):
            return tuple(int(part) for part in re.findall(r"\d+", text)[:3])

        return _key(installed) >= _key(minimum)
    try:
        return Version(installed) >= Version(minimum)
    except InvalidVersion:
        return False


def backendStatus() -> tuple:
    """``(state, detail)``: which of the three backend states holds now.

    ``state`` is one of the ``BACKEND_*`` constants; ``detail`` is a short,
    surgeon-facing explanation (what is missing, or the ready version).
    Cheap and side-effect free: no install, no import of the backend.
    """
    if not _extensionPresent():
        return (
            BACKEND_EXTENSION_MISSING,
            "TotalSegmentator extension not installed — install it from the "
            "Extensions Manager and restart Slicer",
        )
    versions = {name: _distributionVersion(name) for name in REQUIRED_DISTRIBUTIONS}
    missing = [name for name, version in versions.items() if version is None]
    if missing:
        return (
            BACKEND_REQUIREMENTS_MISSING,
            "Python packages not set up yet ("
            + ", ".join(missing)
            + f"; one-time {TOTALSEGMENTATOR_DOWNLOAD_SIZE} download)",
        )
    installed = versions["TotalSegmentator"]
    if not _versionAtLeast(installed, TOTALSEGMENTATOR_MIN_VERSION):
        return (
            BACKEND_REQUIREMENTS_MISSING,
            f"TotalSegmentator {installed} is older than "
            f"{TOTALSEGMENTATOR_MIN_VERSION} — set it up again",
        )
    return (BACKEND_READY, f"TotalSegmentator {installed}")


def unavailableReason() -> str:
    """Why the backend is not usable: the last install failure, else status."""
    if _lastFailure:
        return _lastFailure
    return backendStatus()[1]


def _confirmInstall(parent=None) -> bool:
    """Show a size-confirmation dialog; return True iff the surgeon accepts.

    Uses a Qt message box so the surgeon sees the download footprint before a
    multi-GB install begins (ADR-0024 §"Lazy install", kept by ADR-0042).
    Falls back to refusing the install in a headless context where Qt has no
    usable dialog surface.
    """
    try:
        import qt
    except ImportError:  # pragma: no cover — headless / no-Qt context
        logging.warning(
            "TotalSegmentator install confirmation requested without Qt; "
            "declining the install (no interactive surface available)."
        )
        return False

    message = (
        f"Set up TotalSegmentator? {TOTALSEGMENTATOR_DOWNLOAD_SIZE} download "
        "(PyTorch, nnU-Net and TotalSegmentator), installed by the "
        "TotalSegmentator extension. A GPU is recommended.\n\n"
        "This happens once per Slicer installation. "
        "You can keep working with manual Segment Editor tools if you decline."
    )
    answer = qt.QMessageBox.question(
        parent,
        "Set up TotalSegmentator",
        message,
        qt.QMessageBox.Ok | qt.QMessageBox.Cancel,
        qt.QMessageBox.Cancel,
    )
    return answer == qt.QMessageBox.Ok


def _fail(reason: str) -> bool:
    global _lastFailure
    _lastFailure = reason
    return False


def ensureBackendInstalled(parent=None, confirm=True) -> bool:
    """Ensure the backend is ready; set it up through the extension if needed.

    Reusable hook (the Stage-2 Pre-download affordance reuses it).  Returns
    True iff :func:`backendStatus` is ``BACKEND_READY`` on return; never
    raises, so the caller can fall back to the manual Segment-Editor path.

    Flow (ADR-0042):
      1. Ready -> True (no dialog, no install).
      2. Extension missing -> False; nothing is installed (no pip fallback).
      3. Requirements missing + ``confirm`` -> size-confirm dialog; on decline
         return False.
      4. ``TotalSegmentatorLogic.setupPythonRequirements()`` (the extension's
         own installer, which may ask once more before PyTorch/nnU-Net), then
         re-check.  Failures are logged in full; a short reason is kept for
         :func:`unavailableReason`.
    """
    global _lastFailure
    state, detail = backendStatus()
    if state == BACKEND_READY:
        _lastFailure = None
        return True
    if state == BACKEND_EXTENSION_MISSING:
        logging.warning("TotalSegmentator backend unavailable: %s.", detail)
        return _fail(detail)

    if confirm and not _confirmInstall(parent):
        logging.info("TotalSegmentator setup declined by the surgeon.")
        return _fail("setup declined")

    logic = _extensionLogic()
    if logic is None:
        logging.error("TotalSegmentator module logic is not available.")
        return _fail(
            "the TotalSegmentator module could not be loaded — check the "
            "Extensions Manager and the error log"
        )

    logging.info("Setting up TotalSegmentator through the TotalSegmentator extension.")
    try:
        logic.setupPythonRequirements()
    except Exception as exc:  # noqa: BLE001 — surface every install failure mode
        logging.exception("TotalSegmentator setup failed: %s", exc)
        if getattr(exc, "restartRequired", False):
            return _fail(f"restart Slicer to finish the setup ({exc})")
        return _fail(f"setup failed: {exc}")

    import importlib

    importlib.invalidate_caches()
    state, detail = backendStatus()
    if state != BACKEND_READY:
        logging.error(
            "TotalSegmentator setup finished but the backend is not ready: %s.",
            detail,
        )
        return _fail(detail)
    logging.info("TotalSegmentator backend ready (%s).", detail)
    _lastFailure = None
    return True


def run(parent=None, confirm=True):
    """Entry point for an AI segmentation step (setup-guarded).

    Ensures the backend is ready (prompting on first use), then imports it
    inside this call path and returns the imported module for the orchestrator
    to drive.  Raises :class:`TotalSegmentatorNotInstalled` when the backend is
    unavailable so the orchestrator can route the surgeon to the manual path.
    """
    if not ensureBackendInstalled(parent=parent, confirm=confirm):
        raise TotalSegmentatorNotInstalled(
            f"TotalSegmentator backend is not available ({unavailableReason()}); "
            "use the Segment Editor manual path."
        )

    import importlib

    return importlib.import_module(BACKEND_MODULE_NAME)


def resolveExecutable() -> str | None:
    """Path to the ``TotalSegmentator`` console script, or ``None``.

    ``pip_install`` inside Slicer lands console scripts beside the Python
    interpreter (``python-install/bin/``); derive that location from the
    installed backend package so the resolve works regardless of the
    launcher's ``PATH``.  Falls back to a plain ``PATH`` lookup.  Import
    stays inside the call path (the import-purity invariant).
    """
    import importlib
    import os
    import shutil

    try:
        backend = importlib.import_module(BACKEND_MODULE_NAME)
    except ImportError:
        return shutil.which("TotalSegmentator")

    # site-packages/totalsegmentator/__init__.py -> python-install/bin/
    package_dir = os.path.dirname(os.path.abspath(backend.__file__))
    prefix = os.path.dirname(os.path.dirname(os.path.dirname(package_dir)))
    candidate = os.path.join(prefix, "bin", "TotalSegmentator")
    if os.path.isfile(candidate):
        return candidate
    return shutil.which("TotalSegmentator")


def detectDevice() -> str:
    """``"gpu"`` when an NVIDIA driver is visible, else ``"cpu"``.

    The backend's default device is GPU and errors out without CUDA; an
    explicit device keeps the CPU-only path deterministic.
    """
    import shutil

    return "gpu" if shutil.which("nvidia-smi") else "cpu"


def buildCommand(executable, input_path, output_dir, sct_code, device) -> list:
    """The backend command line for one structure target (pure, testable).

    Per-class file output (no ``--ml``): the backend writes
    ``<output_dir>/<label>.nii.gz`` per class, which the orchestrator
    loads by name — no class-index bookkeeping.  Single-structure
    convenience over :func:`buildCommandForStructures`.
    """
    return buildCommandForStructures(
        executable, input_path, output_dir, [sct_code], device
    )


def buildCommandForStructures(
    executable, input_path, output_dir, sct_codes, device
) -> list:
    """One backend command line covering several coalesced structures.

    The job queue's coalescing (ADR-0034 §Decision 4/5) collapses every
    structure sharing a backend task into ONE invocation; this builder merges
    their specs: the ``roi_subset`` flag is the deduplicated union (emitted
    only when EVERY spec restricts — one unrestricted spec means the task
    already produces everything), ``--fast`` only when every spec supports
    it.  All codes must share one task (the coalescing key); ``ValueError``
    otherwise.  Pure and testable like :func:`buildCommand`.
    """
    specs = [INFERENCE_TARGETS[str(code)] for code in sct_codes]
    if not specs:
        raise ValueError("buildCommandForStructures needs at least one SCT code")
    tasks = {spec["task"] for spec in specs}
    if len(tasks) != 1:
        raise ValueError(
            f"structures span multiple backend tasks {sorted(tasks)}; the job "
            "queue coalesces per task — one command covers one task only."
        )
    command = [
        str(executable),
        "-i",
        str(input_path),
        "-o",
        str(output_dir),
        "--task",
        tasks.pop(),
    ]
    if all(spec["roi_subset"] for spec in specs):
        roi_subset: list = []
        for spec in specs:
            for roi in spec["roi_subset"]:
                if roi not in roi_subset:
                    roi_subset.append(roi)
        command += ["--roi_subset", *roi_subset]
    if all(spec["fast"] for spec in specs):
        command.append("--fast")
    command += ["--device", str(device)]
    return command


def runInference(input_path, output_dir, sct_code, progress_callback=None) -> None:
    """Run one structure's inference as a SUBPROCESS, streaming progress.

    Out-of-process keeps the Slicer GUI alive during the minutes-long
    inference; each backend stdout/stderr line reaches
    ``progress_callback`` (the structure card's status surface).  Raises
    ``RuntimeError`` with the output tail on a non-zero exit, and
    :class:`TotalSegmentatorNotInstalled` when no executable resolves.
    """
    import subprocess

    executable = resolveExecutable()
    if executable is None:
        raise TotalSegmentatorNotInstalled(
            "TotalSegmentator console script not found; run the install first."
        )

    command = buildCommand(executable, input_path, output_dir, sct_code, detectDevice())
    logging.info("TotalSegmentator invocation: %s", " ".join(command))

    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    tail: list = []
    assert process.stdout is not None
    # Byte-chunk read split on BOTH newline kinds: the backend's tqdm
    # progress refreshes with bare carriage returns, which a readline
    # loop would sit on for the whole download/predict phase — exactly
    # the silent stretch the progress surface exists for.
    buffer = b""
    while True:
        chunk = process.stdout.read1(4096)
        if not chunk:
            break
        buffer += chunk
        *pieces, buffer = _split_stream_pieces(buffer)
        for piece in pieces:
            tail.append(piece)
            del tail[:-20]
            if progress_callback is not None:
                progress_callback(piece)
    remainder = buffer.decode("utf-8", "replace").strip()
    if remainder:
        tail.append(remainder)
        if progress_callback is not None:
            progress_callback(remainder)
    returncode = process.wait()
    if returncode != 0:
        raise RuntimeError(
            "TotalSegmentator failed (exit %d):\n%s" % (returncode, "\n".join(tail))
        )


def _split_stream_pieces(buffer: bytes) -> list:
    """Split ``buffer`` on ``\\r``/``\\n``; last element is the unterminated rest.

    Returns decoded, stripped pieces (empties dropped) with the raw
    undecoded remainder as the final element — the streaming loop's
    carry-over.
    """
    parts = re.split(rb"[\r\n]", buffer)
    remainder = parts.pop()
    pieces = [
        part.decode("utf-8", "replace").strip()
        for part in parts
        if part.strip()
    ]
    return [*pieces, remainder]


#
# Progress parsing — the backend's raw output is NOT surgeon-facing.
#
# TotalSegmentator emits two overlapping progress channels (both reach the
# merged child stream):
#
#   * Milestone lines on STDOUT via ``print()`` (suppressed only under
#     ``--quiet``, which we deliberately do NOT pass): "Resampling...",
#     "Predicting part 1 of 3 ...", "Predicting...", "Saving segmentations..."
#     and a few others.  These are ordered phase markers, not percentages.
#   * The nnU-Net sliding-window ``tqdm`` bar on STDERR (enabled whenever
#     ``allow_tqdm = not quiet``): the one fine-grained percent TotalSegmentator
#     produces, refreshed with bare carriage returns
#     (``" 45%|████      | 9/20 [00:12<00:15,  1.4s/it]"``).
#
# The raw tqdm text carries its own bar glyphs and per-iteration timing — it is
# never shown verbatim on our surface.  :func:`parseProgressLine` distils each
# line to a clean ``(stage, percent)`` pair the widget renders in its own
# format (e.g. "Portal vein — predicting 45%" / "Portal vein — saving…").
#

#: The leading integer percent of an nnU-Net tqdm refresh.  Anchored so a
#: stray "0.5s" or an ISO time never reads as a percent (the ``%`` is required).
_TQDM_PERCENT_RE = re.compile(r"(?<![\d.])(\d{1,3})\s*%")

#: TotalSegmentator milestone substrings -> our clean stage word, most specific
#: first.  Matched case-insensitively.  These are phase markers, not
#: percentages, so they render as indeterminate clean stage text rather than a
#: fabricated number (a made-up percent on a non-quantified milestone would
#: mislead more than an honest "resampling…").
_STAGE_MARKERS = (
    ("predicting part", "predicting"),
    ("predicting", "predicting"),
    ("resampling", "resampling"),
    ("generating rough segmentation", "preparing"),
    ("cropping from", "preparing"),
    ("splitting into subparts", "preparing"),
    ("saving segmentations", "saving"),
    ("generating preview", "saving"),
    ("calculating statistics", "finishing"),
)


def parseProgressLine(line):
    """Distil one raw backend line to a clean ``(stage, percent)`` pair.

    The tuple drives OUR progress surface; the raw tqdm/milestone text is
    never echoed verbatim (it embeds tqdm's own bar glyphs and timings).

      * An nnU-Net tqdm refresh (a leading ``NN%``) is the one fine-grained
        percent the backend emits -> ``("predicting", NN)`` (0–100 clamped).
      * A recognised milestone line -> ``(stage, None)``: an ordered phase
        marker rendered indeterminate with clean stage text.
      * Anything else -> ``(None, None)``: the caller leaves its bar
        untouched rather than surface unrecognised backend chatter.
    """
    text = str(line).strip()
    if not text:
        return (None, None)
    match = _TQDM_PERCENT_RE.search(text)
    if match is not None:
        return ("predicting", max(0, min(100, int(match.group(1)))))
    low = text.lower()
    for needle, stage in _STAGE_MARKERS:
        if needle in low:
            return (stage, None)
    return (None, None)

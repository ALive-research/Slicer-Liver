# 0042. TotalSegmentator extension as a soft prerequisite

- **Status:** Accepted
- **Date:** 2026-12-09
- **Deciders:** Rafael Palomar
- **Supersedes (in part):**
  [ADR-0024](0024-segmentation-orchestration.md) §"Lazy install for AI
  backends", only where it says how the backend gets installed: our own
  `slicer.util.pip_install(...)`, and "does not require the upstream Slicer
  TotalSegmentator extension".  The same wording in
  [ADR-0023](0023-unified-gui-stage-workflow.md) §"AI extension dependencies
  — lazy install" is superseded with it.  Not `EXTENSION_DEPENDS`, explicit
  confirmation before a download, failure paths and import purity all stay
  as ADR-0024 has them.
- **PR:** <filled in on merge>

## Context

Stage 2 decided the backend was usable by checking whether
`import totalsegmentator` worked, and installed it with a plain
`pip_install("TotalSegmentator>=2.4.0")`.  User reports showed two problems
with that:

- The TotalSegmentator *extension* installs its Python package only the
  first time its module is run (`TotalSegmentatorLogic.setupPythonRequirements()`).
  A user who has installed the extension is told TotalSegmentator is missing.
- That setup is selective, and ours is not.  It installs PyTorch through
  PyTorchUtils (SlicerPyTorch), nnU-Net through SlicerNNUNet (needs
  `nnunetv2>=2.7.0` on macOS), and TotalSegmentator from a pinned commit
  with `--no-deps`.  It also skips packages Slicer ships or that break
  inside Slicer (SimpleITK, requests, `dicom2nifti`).  Our plain install
  resolves around 120 packages from PyPI and failed on macOS arm64.

Other extensions (for example LungCTAnalyzer) treat TotalSegmentator as a
soft runtime dependency: `slicer.util.getModuleLogic("TotalSegmentator")`,
and ask the user to install the extension if it is absent.  No extension in
the ExtensionsIndex declares it as a build dependency.

## Decision

1. The TotalSegmentator extension is a **soft prerequisite**.  Stage 2
   checks for it at run time and it stays out of `EXTENSION_DEPENDS`.
   If the module is not loaded, Slicer-Liver installs nothing and tells the
   surgeon to install the extension.  There is no pip fallback.
2. When the extension is present, its Python requirements are installed only
   by `TotalSegmentatorLogic.setupPythonRequirements()`, after the same
   explicit size confirmation ADR-0024 required.  The confirmation step is
   kept, not the installer.  Failures are logged with a traceback, and a
   short reason (missing PyTorch/NNUNet extension, cancel, restart needed)
   is shown on the status surface.
3. `ToolWrappers/TotalSegmentator.py` reports three states
   (`backendStatus()`): *extension missing*, *requirements missing*
   (TotalSegmentator, torch or nnunetv2 absent, or TotalSegmentator older
   than `TOTALSEGMENTATOR_MIN_VERSION`), and *ready*.  The check reads
   package metadata and does not import the packages.
4. Inference keeps the out-of-process console-script path (`runInference`).
   `TotalSegmentatorLogic.process()` runs synchronously: it reads the
   child's output line by line (`readline`, so tqdm's carriage-return
   refreshes arrive late) and returns only when the child has finished.
   Switching to it would undo the job queue (ADR-0034 §Decision 5), with its
   coalescing, cancel and responsive GUI.

## Alternatives considered

### Alternative A — copy the extension's selective install

Re-implement PyTorchUtils / SlicerNNUNet / pinned `--no-deps` / skip list in
our wrapper.  Rejected: a second dependency policy that drifts from upstream
every time the extension bumps its pin or platform rules, and it still needs
the PyTorch and NNUNet extensions.

### Alternative B — `EXTENSION_DEPENDS` on TotalSegmentator

Makes the Extensions Manager pull the extension along with Slicer-Liver.
Rejected for the reasons ADR-0024 gave (large optional AI stack for users
who never run it), and no other extension in the index does it.

### Alternative C — keep the plain pip install as a fallback

Rejected: it is the path that failed, and it would keep two install paths to
support.

## Consequences

- Users with the extension get one supported install path, the same one the
  TotalSegmentator module uses.  The extension and Slicer-Liver also share
  one package version.
- Users without the extension must install it (and, through it, PyTorch and
  NNUNet) from the Extensions Manager first.  The status row says so.
- A TotalSegmentator package installed some other way does not count as
  ready unless the extension is loaded.
- The extension may show its own confirmation before PyTorch/nnU-Net, so
  the surgeon can see two dialogs on first setup.
- The Stage-2 row's "Pre-download" sets up the Python packages; model
  weights still download on the first inference, as before.

## Conformance

- `LiverSegmentation/Testing/Python/test_liversegmentation_totalseg_backend_setup.py`:
  the three states, setup through the extension logic only, no setup when
  the extension is missing, failure reasons, and no `pip_install(` in the
  wrapper.
- `test_liversegmentation_backend_status_row.py::test_status_row_shows_the_three_backend_states`.
- `test_liversegmentation_import_purity.py`: importing the module, wrapper
  or queue pulls in neither `totalsegmentator` nor the `TotalSegmentator`,
  `PyTorchUtils` or `SlicerNNUNetLib` modules.
- `test_liversegmentation_conformance.py`: still no `EXTENSION_DEPENDS` on
  TotalSegmentator.

## References

- SlicerTotalSegmentator, `TotalSegmentator/TotalSegmentator.py`:
  `setupPythonRequirements`, `pipInstallSelective`, `InstallError`.
- SlicerLungCTAnalyzer: soft runtime use of the TotalSegmentator logic.
- ADR-0024 §"Lazy install for AI backends", §"Failure paths";
  ADR-0034 §Decision 5 (job queue).

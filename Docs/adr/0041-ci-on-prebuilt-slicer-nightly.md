# 0041. CI on prebuilt Slicer nightly via GitHub Actions

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** Rafael Palomar
- **Supersedes (in part):**
  [ADR-0030](0030-ci-slicer-image-pinning.md) — only for the **non-required
  nightly-tree job** introduced here: that job builds against a rolling
  Slicer tree and is exempt from §1 ("pin both CI jobs to a specific
  `:main-<sha>` build") and §2 ("bump deliberately, via a dedicated
  image-bump PR").  ADR-0030 §3 (runtime smoke, fail fast) is kept and
  applied to the new job.  ADR-0030 continues to govern the required
  `build-test` and `coverage` jobs unchanged.
- **Relates to:**
  [ADR-0005](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0005-github-actions-ci.md)
  (CI on GitHub Actions; its "project-maintained image" rationale — *no
  public prebuilt Slicer exists* — is no longer true, see Context),
  [ADR-0006](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0006-branch-model.md)
  (`main` = Slicer stable, `preview` = Slicer main),
  [ADR-0021](0021-coverage-measurement.md) (coverage job, untouched).
- **PR:** [#655](https://github.com/ALive-research/Slicer-Liver/pull/655)

## Context

ADR-0005 chose a project-maintained Docker image (ALive-Docker,
Ubuntu 24.04 + **Qt 6.9** + Slicer main) because no maintained prebuilt
Slicer existed for extension CI.  ADR-0030 then pinned it to
`:main-<sha>` for reproducibility.  Keeping that image costs a ~3 h
Slicer build per bump and the maintenance of VMTK/ExtraMarkups/LayerDM
layers baked into it.

Kyle Sunderland's GitHub Actions infrastructure (Slicer#9391, branch
`Sunderlandkyl/Slicer:ci/github-actions-build`, not yet upstream)
publishes a rolling `nightly` release with prebuilt Slicer build trees
(Linux tree built on ubuntu-22.04 with **Qt 5.15.2**), a composite action
`setup-slicer-build` that restores the tree + Qt + CMake + ccache, and a
reusable `extension-build.yml`.  Extensions that depend on other
extensions get their build trees from a registry of forks
(`extension-repositories.json`), each republished per Slicer commit.

Facts established by the pilot (`.github/workflows/nightly-build-pilot.yml`):

- The `nightly` tree is **not** upstream Slicer main: it is the tip of
  Kyle's branch (`68b9374`), i.e. Slicer main at `b5d5d9e`
  (2026-11-10) + 6 CI commits, 20 commits behind upstream at the time
  of writing.  Its assets are replaced in place, so a run cannot pin a
  tree; it can only record the commit it got.
- **Silent-pass risk.**  The reusable workflow, on push/PR, *skips and
  reports success* when a dependency is not yet built for the nightly
  Slicer commit (`SLICER_EXT_SKIP_UNREADY`).  For Slicer-Liver this is
  the case today: SlicerVMTK is published against Slicer `4ba698e`, not
  `68b9374`, and SegmentEditorExtraEffects publishes no build tree.  A
  required check built on the reusable workflow would be green without
  building anything.  ExtraMarkups is not in the registry at all and is
  built from its ExtensionsIndex source.
- **Qt.**  Linux trees are Qt 5.15.2; our required CI and our image are
  Qt 6.9; Slicer main is moving to Qt 6.  A Qt 5 job tests a
  configuration that neither our users on Slicer main nor our required
  CI run.  The pilot found no Qt-specific failure (see Measurements).
- **Staleness of the pin.**  The pinned image (`main-4fb4ac4`) is Slicer
  main of 2026-06-08, 682 commits behind the nightly's base.  The
  pilot's launched-pytest failures are drift inside that gap, invisible
  to the required CI until the next bump (ADR-0030 §2).

## Decision

Adopt option **B** only as an **additional, non-required** signal, for a
two-week trial on `preview`; keep option **A** as the required gate.

1. A `nightly-build` job runs Slicer-Liver's build and the same three
   CTest groups as `build-test` against the `nightly` tree, on a schedule
   and on manual dispatch (not on every PR during the trial).  It is never
   added to branch protection.
2. The job drives `setup-slicer-build` and the `slicer-ci.sh` sub-steps
   directly; it does **not** call the reusable `extension-build.yml`.
   The action and its helper scripts are pinned to one full commit SHA.
3. A dependency that cannot be provided is a **hard failure**
   (`SLICER_EXT_SKIP_UNREADY=false`, plus an assertion on the resolved
   set).  Registry trees are used when built for the restored Slicer
   commit; anything else is built from ExtensionsIndex source, with
   Unix Makefiles (SlicerVMTK does not generate under Ninja).  A
   separate strict probe reports whether the registry alone suffices.
   pytest is pinned to the version of the required CI's image.
4. Nothing is published: no releases, no `contents: write`, no secrets.
5. Each run records the Slicer commit, revision and Qt version it built
   against (ADR-0030 §3's runtime smoke is kept).
6. Scope is `preview` (Slicer main) only.  `main` (Slicer stable, per
   ADR-0006) stays on option A: the nightly carries no stable tree.

Revisit at the end of the trial: promote, extend (option C), or drop.

## Alternatives considered

### Option A — keep the pinned ALive-Docker image (status quo)

Reproducible (ADR-0030), Qt 6.9, already green.  Costs a 3-hour image
rebuild per bump and image maintenance for every dependency.  **Kept**
as the required gate; not replaced by an infrastructure that is not yet
upstream.

### Option B — Kyle's rolling nightly, non-pinned

No image to maintain, ccache-warm builds, closer to how upstream will
build extensions once Slicer#9391 lands.  Not reproducible (rolling
assets), Qt 5 on Linux, tracks a fork's tip rather than Slicer main, and
the registry is a set of forks we do not control.  **Proposed as a
non-required trial only.**

### Option C — self-hosted pinned release (ALive-research/Slicer fork)

Run Kyle's `build.yml` in an `ALive-research/Slicer` fork and publish
per-commit releases (e.g. `main-<sha>`) that we pin as ADR-0030 wants.
Restores reproducibility and lets us choose the Slicer commit (and Qt 6
once the infrastructure supports it).  Costs: prerequisites build in
several staged runs (multi-GB release assets), Slicer itself ~31 min on
Linux with cached prerequisites (Kyle's run 46047505274), release-storage
housekeeping, and owning a fork of pre-upstream CI code.  **Deferred**:
worth it only if the trial shows B's signal is valuable and ADR-0030's
reproducibility is needed for it.

## Consequences

- Easier: early warning of Slicer-main and Qt 5 breakage without an
  image bump; measured cost of moving away from the image.
- Harder: a red nightly job may be upstream's fault (fork tip, registry
  staleness); it informs, it never blocks.  Two Slicer configurations
  (Qt 6 pinned, Qt 5 rolling) can disagree — that disagreement is the
  signal being trialled.
- ADR-0030 and ADR-0005 are not edited.  The ADR README asks for a
  superseded ADR's status to read "Superseded by NNNN"; whether that
  one-line link is added to ADR-0030 on acceptance is the maintainer's
  call.
- Follow-up: if upstream Slicer adopts Slicer#9391, re-evaluate with
  upstream's own release instead of the fork's.

## Measurements

Pilot runs on `ci/kyle-nightly-pilot`, 2026-11-28, ubuntu-22.04
GitHub-hosted runners, Slicer 5.13 r35472 (`68b9374`), Qt 5.15.2.

Baseline: `ci.yml` build-test, run 40328536599, same head (`0bbf89a`),
image `main-4fb4ac4` (Slicer main of 2026-06-08, Qt 6.9).  Pilot runs:
46127474836 (R1), 46128495810 (R2), 46129634375 (R3), 46130424232 (R4).

| Step | ci.yml | R2 (cold ccache) | R3 (warm) | R4 (warm) |
|---|---|---|---|---|
| Restore / container pull | 2m19s | 3m01s | 3m58s | 3m14s |
| Dependencies (VMTK, ExtraMarkups, SEEE from source; MarkupsToModel tree) | in image | 5m52s | 1m21s | 2m21s |
| Configure | 10s | 4s | 3s | 8s |
| Build | 5m45s | 2m30s | 22s | 39s |
| CTest (main) | 3m15s | 1m09s | 1m13s | 2m03s |
| CTest (visual, soft) | 23s | 9s | 10s | 16s |
| CTest (launched pytest) | 2m29s | 1s (no display) | 49s | 1m25s |
| Package + load in Slicer | not run | 2s | 2s | 3s |
| **Job total** | **14m26s** | **13m09s** | **8m21s** | **10m31s** |

ccache: ~4% hits cold, ~93% warm (1.4k compilations, 0.06 GB).
The strict registry probe takes ~10 s.

Test outcomes (same 170 CTest rows registered as `ci.yml`):

| Group | ci.yml | Pilot (R4) |
|---|---|---|
| Main | 163/163 | 163/163 |
| Visual regression | 6/6 | 6/6 (xvfb + llvmpipe) |
| Launched pytest | 1028 passed, 39 skipped | 993 passed, **38 failed**, 36 skipped |

What the runs taught:

- R1 failed provisioning SlicerVMTK from source: the helper script
  defaults to Ninja and SlicerVMTK's inner build installs
  `Icons/ToggleEdges.svg` twice, which Ninja rejects.  Dependencies are
  now built with Unix Makefiles.
- R2/R3 failed three bare-pytest rows with `ImportError ...
  vtkMRMLLayerDMPipelineFactory`; pinning pytest to the image's 9.0.3
  (R4) made them pass, as it did one VascularTerritories
  `pytest.approx` failure.  pytest must be pinned in any CI that
  installs it.
- The 38 launched failures are all in LiverResections' LayerDM
  pipelines: 18 report that a Slicer-Liver mapper
  (`vtkOpenGLBezierResectionPolyDataMapper`, ...) "is not reachable from
  the 'slicer' namespace", the rest are the pipelines that then build
  no representation.  None is Qt-specific.  The nightly is 682 Slicer
  commits newer than the pinned image; among them is vtkAddon's pruning
  of wrapped-module Python dependencies for lazy VTK loading
  (`Slicer/vtkAddon@2ba1b7666`, 2026-08-07), which runs on our
  `VTKWidgets` kit in the pilot build and not in the image build — the
  leading suspect, unconfirmed.  This build is also the first to take
  the "LayerDM provided by Slicer core" path.  Either way this is drift
  that the required CI cannot see until the pin is bumped.
- Packaging and loading the extension into the restored Slicer work
  (135 modules loaded).

## Conformance

- [review] The nightly job is never listed in branch protection.
- [review] The job does not call `extension-build.yml`, sets
  `SLICER_EXT_SKIP_UNREADY=false`, and has no `contents: write`.
- [review] `setup-slicer-build` and the helper-script `ref` are the same
  full SHA.

## References

- Slicer#9391; `Docs/developer_guide/build_instructions/github_actions.md`
  on `Sunderlandkyl/Slicer:ci/github-actions-build`.
- [ADR-0005](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0005-github-actions-ci.md),
  [ADR-0006](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0006-branch-model.md),
  [ADR-0030](0030-ci-slicer-image-pinning.md).

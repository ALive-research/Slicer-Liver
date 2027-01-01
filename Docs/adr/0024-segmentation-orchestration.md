# 0024. Segmentation orchestration — Stage 2 per-structure micro-workflows

- **Status:** Accepted; superseded in part by [ADR-0042](0042-totalsegmentator-extension-soft-prerequisite.md) and [ADR-0048](0048-vessel-tools-own-module.md)
- **Date:** 2026-05-21
- **Deciders:** R. Palomar
- **Diagrams:** inline below; see also [`Docs/architecture/gui-stage-flow.md`](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/architecture/gui-stage-flow.md) for the cross-stage context.
- **PR:** <filled on merge>

## Amendments

- **2026-07-09 — Stage-2 segments table supersedes the tab UI and the
  scratch-merge review mechanism.**  [ADR-0034](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0034-stage2-segments-table.md)
  replaces the four per-structure tabs and the separate import section
  with one pre-seeded anatomy segments table, and moves the review
  contract from node level (scratch node merged into canonical on
  Accept) to segment level (results land in the canonical node as
  pending-review; a per-segment confirm tag records the attestation).
  This ADR's lazy-install contract, terminology bridges,
  canonical-singleton rule, and per-structure micro-workflow tool
  choices are UNCHANGED; the micro-workflow map is promoted into
  ADR-0034's per-structure tool registry.

## Context

Slicer-Liver v2.0.0's Stage 2 (Anatomy Definition) per
[ADR-0023](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0023-unified-gui-stage-workflow.md)
covers the surgeon's workflow step upstream of resection planning:
segmenting the liver parenchyma, portal and hepatic veins, and any
tumors. The decision *what* — stitch existing tools (TotalSegmentator,
VMTK, Kumar-Oram-internal) rather than training new models — was
settled on 2026-05-14 in the segmentation-stitch discussion and
refined on 2026-05-21 (see Alternative H below for the
MONAILabel-DeepGrow scope change). This ADR sharpens the contract:
*which module hosts the orchestration, which class calls each tool,
where outputs land, how SCT dispatch ties the stages together, and
what the failure / refinement loops look like*.

The constraints in play:

- Multiple per-structure workflows (Liver / Portal vein / Hepatic vein /
  Tumors), each with its own backend chain (TotalSegmentator alone for
  the liver parenchyma and the tumor channel; TotalSegmentator + Kumar-
  Oram refinement for vessels; Segment Editor for all manual fixes).
- Downstream stages (Stages 3, 4, 5) consume a *single canonical*
  `vtkMRMLSegmentationNode` with SCT-tagged segments, not a bag of
  per-target nodes.
- ADR-0011 names SCT triples as the canonical dispatch key, with
  per-tool `LabelToSCT.json` bridges already shipped under
  `Resources/Terminology/LabelToSCT/<Tool>.json` (the v2.0 path
  amended in PR #406's ADR-0011 §3 update).
- ADR-0012 explicitly defers the LayerDM display-node migration for
  segmentation outputs to v2.1; v2.0 uses stock Slicer Segmentation
  rendering.
- ADR-0013 reserves "Pipeline" for one Python class per display-node
  type. Segmentation orchestration is *not* a Pipeline in that sense.
- TotalSegmentator is a heavy install (multi-GB models, GPU
  recommended). Per ADR-0023 §"AI extension dependencies — lazy
  install", it is pip-installed on first use, not declared as
  `EXTENSION_DEPENDS`. The lazy-pip-install pattern works because
  TotalSegmentator can be consumed as a Python package directly with
  no external runtime — server-architecture AI tools that would
  require a separately-running process (e.g., MONAILabel) are
  deliberately out of v2.0 scope (see Alternative H).
- Per ADR-0009's IEC 62366 relaxation, Slicer-Liver is research-tool-
  grade; surgeon clinical training is the validation surface, not
  automated gates.

The existing `LiverSegments/` module is *not* segmentation — it
computes Couinaud vascular territories from centerlines
(`vtkLiverSegmentsLogic::SegmentClassificationProcessing`). Per
ADR-0023, that module is renamed to `VascularTerritories/` (Stage 3),
freeing the conceptual space for a new module to host Stage 2.

## Decision

Slicer-Liver v2.0.0 ships a new scripted module **`LiverSegmentation/`**
(with the `Liver` prefix kept per maintainer preference, diverging
from the post-T2.7 prefix-drop convention applied to the Bezier-
surface class family in PRs #341/#345) that hosts a Python
**orchestrator** sequencing per-structure micro-workflows.

### Terminology (closed vocabulary)

| Term | Definition |
|------|------------|
| **tool** | External segmenter consumed via a Python wrapper (currently TotalSegmentator in v2.0). |
| **effect** | Slicer Segment Editor effect (a `qSlicerSegmentEditorAbstractEffect` subclass) shipped by Slicer-Liver. v2.0 adds one: Kumar-Oram. See [ADR-0026](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0026-segment-editor-effects.md) (forthcoming). |
| **stage** | Logical UX phase (Stage 2 = Anatomy Definition in [ADR-0023](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0023-unified-gui-stage-workflow.md)). |
| **step** | A single tool invocation parameterised by SCT target + ROI. |
| **Pipeline** | Reserved for LayerDM display-side classes per [ADR-0013](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0013-layerdm-pipeline-pattern.md). The orchestrator is **not** a Pipeline. |
| **orchestrator** | Python logic class that sequences steps, dispatches by SCT, owns transient state. |
| **scratch node** | Orchestrator-private `vtkMRMLSegmentationNode` holding a tool's pending output before surgeon Accept. |
| **canonical node** | The single `vtkMRMLSegmentationNode` Stage 2 publishes; downstream stages consume this. |
| **commit / Accept** | Surgeon-approved promotion: a scratch node's segments copy into the canonical node. |

### Architecture

```mermaid
flowchart LR
    Image["CT image<br/>(Portal-venous role,<br/>from Stage 1)"]
    Orch["LiverSegmentation/<br/>orchestrator<br/>(Python logic)"]
    TS["TotalSegmentator<br/>wrapper"]
    SE["Segment Editor<br/>(stock Slicer)"]
    KO["Kumar-Oram<br/>(Segment Editor effect)"]
    Scratch["Scratch<br/>vtkMRMLSegmentationNode<br/>(one per tool-run)"]
    Canonical["Canonical<br/>vtkMRMLSegmentationNode<br/>(SCT-tagged segments)"]
    Stages["Stages 3 / 4 / 5"]

    Image --> Orch
    Orch --> TS
    Orch -."open Segment Editor<br/>+ activate effect".-> SE
    SE --> KO
    TS --> Scratch
    KO -.in-place refine.-> Canonical
    SE -.manual edit.-> Canonical
    Scratch -.surgeon Accept.-> Canonical
    Canonical --> Stages
```

Kumar-Oram is hosted as a Slicer Segment Editor *effect* rather than
an orchestrator-invoked Python wrapper. The orchestrator's vessel
card surfaces a "Refine in Segment Editor with Kumar-Oram" one-click
affordance that programmatically opens Segment Editor with the vessel
segment selected and the effect pre-activated (hybrid pattern per
[ADR-0026](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0026-segment-editor-effects.md) — forthcoming). The effect remains accessible
standalone via Segment Editor's toolbar outside the orchestrated
flow — preserving the 2026-05-15 contingency-path commitment for
noisy-AI vessel cases.

### Per-structure micro-workflows

Stage 2's surgeon UI exposes four per-structure cards. Each card runs
its own micro-workflow:

| Structure | Tools (in order) | Notes |
|-----------|-----------------|-------|
| **Liver parenchyma** | TotalSegmentator → manual fixes (Segment Editor) → Accept | Single AI step; manual editing if AI mask is off. |
| **Portal vein** | TotalSegmentator (`liver_vessels`) → Accept → Kumar-Oram (Segment Editor effect) → manual fixes | Vessels uniquely benefit from Kumar-Oram's centerline-tracking refinement; the AI mask is the seed, not the answer. Kumar-Oram is a Slicer Segment Editor effect per [ADR-0026](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0026-segment-editor-effects.md). The orchestrator's vessel card includes a "Refine with Kumar-Oram" button that opens Segment Editor with the segment selected + effect pre-activated. |
| **Hepatic vein** | TotalSegmentator (`liver_vessels`) → Accept → Kumar-Oram (Segment Editor effect) → manual fixes | Same chain as Portal vein, dispatched by SCT target. |
| **Tumors** | TotalSegmentator (tumor channel) → manual fixes (Segment Editor) → Accept | Multi-focal supported (N tumors per case). Interactive tumor refinement (e.g., point-click DeepGrow-style) is deferred to v2.1+ — see Alternative H for why the originally-proposed MONAILabel-DeepGrow path is dropped from v2.0. |

Invocation order across structures is **hinted, not enforced**.
TotalSegmentator-first is the default; surgeon may invoke Kumar-Oram
or DeepGrow standalone as a contingency (per the 2026-05-15 Kumar-Oram
decision: standalone is the noisy-AI fallback).

### Output contract

Stage 2 publishes **one canonical `vtkMRMLSegmentationNode`** per case,
with one segment per SCT-tagged structure (Liver 10200004; Portal vein
32764006; Hepatic vein 8993003; Mass 4147007). Per-tool intermediate
results live in scratch `vtkMRMLSegmentationNode`s under the
orchestrator's control; on surgeon Accept they merge into the canonical
node.

Downstream stages reference the canonical node via Slicer's standard
node-reference mechanism. No custom display node, no LayerDM Pipeline.
Stock `vtkMRMLSegmentationDisplayNode` handles rendering.

Stage 3 wraps the canonical segmentation with a
`vtkMRMLAbstractTerritoriesNode` subclass (method wrapper carrying
SCT codes, subdivision enum, and method-specific inputs); the wrapper
references the segmentation via its `segments` node-reference role.
This is the *wrapper-vs-carrier* pattern authored by
[ADR-0014](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0014-livermarkups-dissolution.md) amendment
"Fourth layer: clinical/method wrapper" and applied in
[ADR-0023](0023-unified-gui-stage-workflow.md) amendment
"Wrapper-vs-carrier pattern".

### Module layout

```
LiverSegmentation/
├── CMakeLists.txt
├── LiverSegmentation.py                  # Module + Widget + Logic (scripted module pattern)
├── ToolWrappers/
│   ├── TotalSegmentator.py
│   └── VMTK.py                           # used by Kumar-Oram effect for centerline extraction
├── Effects/
│   └── SegmentEditorKumarOramEffect.py   # qSlicerSegmentEditorAbstractEffect subclass; see ADR-0026
├── Resources/
│   └── UI/
│       └── LiverSegmentation.ui          # per-structure cards
└── Testing/
    └── Python/                            # invariant tests against v2.0 design (T5.4)
```

The per-tool wrappers each consume their respective
`LabelToSCT.json` bridge under `Resources/Terminology/LabelToSCT/`
(repo-root location, not `LiverSegmentation/Resources/`). Bridges
are extension-wide assets per ADR-0011 §3 (amended in PR #406).

### Lazy install for AI backends

Per [ADR-0023](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0023-unified-gui-stage-workflow.md)
§"AI extension dependencies — lazy install":

- TotalSegmentator is **not** declared as `EXTENSION_DEPENDS`. It
  installs via `slicer.util.pip_install(...)` on first surgeon
  invocation of an AI feature.
- The TotalSegmentator wrapper checks the import succeeds before use;
  on `ImportError`, prompts the surgeon with a confirmation dialog
  ("Install TotalSegmentator? ~XGB download + GPU recommended.").
- After successful install, the wrapper proceeds and remembers the
  install for the session.
- A settings panel under the Liver shell exposes pre-download and
  re-install affordances for surgeons going offline.
- `SlicerLayerDM` and `SlicerVMTK` remain hard `EXTENSION_DEPENDS`.

Slicer-Liver consumes TotalSegmentator's Python API **directly** —
it does not require the upstream Slicer TotalSegmentator extension
to be installed. Surgeon interacts via Slicer-Liver's own UI, not
via the upstream extension's widget.

The lazy-pip-install pattern is only viable for AI tools that consume
as a Python package with no external runtime. Tools that require a
separately-running server process (e.g., MONAILabel) cannot follow
this pattern and are out of v2.0 scope — see Alternative H.

### Failure paths

| Failure | Surgeon-facing handling |
|---------|------------------------|
| AI mask is visually wrong | Surgeon edits via Segment Editor (always one click away) or re-runs the tool with different parameters. |
| Kumar-Oram refinement diverges | Surgeon discards the scratch node (Reject); canonical state unchanged. |
| Tool produces a label outside the bridge file's coverage | Wrapper attaches `Unknown` to the orphan segment; UI surfaces a one-time mapping prompt rather than blocking. |
| AI install fails (network, disk, GPU absence) | Per-tool wrapper surfaces a clear error + the manual-edit path remains available. |

Scratch nodes from rejected runs are garbage-collected on module exit
or on Accept of a successor run for the same structure.

## Alternatives considered

### Alternative A — Orchestration as a LayerDM Pipeline

Treat the orchestrator as a `vtkMRMLLayerDMPipeline` subclass under
the LayerDM framework, mirroring the Stage 4 resection-surface
Pipeline pattern.

**Rejected because** [ADR-0013](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0013-layerdm-pipeline-pattern.md)
reserves "Pipeline" for one Python class per display-node type, and
the orchestrator's output is a stock `vtkMRMLSegmentationNode` rendered
by the upstream `vtkMRMLSegmentationDisplayNode` — not a Slicer-Liver-
specific display surface. Forcing the Pipeline framing here violates
ADR-0013's coupling rule and would re-introduce the per-module-DM
anti-pattern that closed PR #366 (see memory
`feedback_layerdm_no_custom_dm.md`).

### Alternative B — Per-target Segmentation nodes (one per structure)

Stage 2 publishes four nodes: `vtkMRMLSegmentationNode` named "Liver",
"Portal vein", "Hepatic vein", "Tumors". Downstream stages reference
each individually.

**Rejected because** it forces downstream code to enumerate four refs
where one suffices; it complicates the scene's Subject Hierarchy under
ADR-0023's per-stage folder convention; and it diverges from Slicer's
established idiom (Segment Editor produces one Segmentation node
holding multiple segments). The scratch-and-Accept pattern preserves
the per-tool lifecycle the alternative wanted, while exposing a single
canonical node to downstream consumers.

### Alternative C — Hard `EXTENSION_DEPENDS` for TotalSegmentator

Declare TotalSegmentator as a required `EXTENSION_DEPENDS` entry,
matching the SlicerLayerDM precedent in PR #368.

**Rejected because** the TotalSegmentator install footprint is multi-GB
and assumes GPU availability. Forcing the install on every Slicer-Liver
user contradicts the v2.0.0 user-facing-leap framing: many surgeons and
researchers want the planning workflow without the AI overhead.
Lazy install preserves the AI capability for users who want it and a
lean install for users who do not.

### Alternative D — Auto-commit (no scratch + Accept)

Each AI tool's output writes directly into the canonical Segmentation
node, replacing the previous segment in-place.

**Rejected because** AI errors are common enough that a "did this
work?" review step is non-negotiable for clinical confidence — the
Accept step is the surgeon's audit gate. Auto-commit also leaves no
recovery path if a tool-run goes badly; with scratch nodes the
surgeon can reject and try alternatives without polluting the
canonical state.

### Alternative E — Enforced invocation order (TotalSegmentator before Kumar-Oram)

The orchestrator blocks Kumar-Oram if no TotalSegmentator output is
present; Kumar-Oram's UI is greyed until the prerequisite runs.

**Rejected because** the 2026-05-15 Kumar-Oram decision keeps
standalone Kumar-Oram available as the contingency for noisy AI.
Enforcement would close off that path. The UI surfaces the
recommended order via card layout (TotalSegmentator-first card on
top) without preventing alternative flows.

### Alternative F — `LiverSegments/` rename to host orchestration

Repurpose the existing `LiverSegments/` module for Stage 2 instead of
renaming it to `VascularTerritories/` (Stage 3) and creating a new
module.

**Rejected because** `LiverSegments/` carries existing Couinaud-
territory logic (`vtkLiverSegmentsLogic::SegmentClassificationProcessing`)
that is the substance of Stage 3, not Stage 2. Conflating the two
stages in one module name would confuse every contributor for years.
[ADR-0023](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0023-unified-gui-stage-workflow.md)
already commits the rename direction.

### Alternative G — Kumar-Oram as an orchestrator-invoked Python wrapper

Originally drafted as `LiverSegmentation/ToolWrappers/KumarOram.py` —
the orchestrator's vessel card calls the wrapper directly, the wrapper
produces a scratch node, surgeon Accepts to canonical. Mirrors the
TotalSegmentator wrapper pattern.

**Rejected because** Kumar-Oram is an *interactive vessel refinement*
algorithm that fits the Slicer Segment Editor effect contract
(`qSlicerSegmentEditorAbstractEffect`) much more naturally than a
one-shot wrapper: surgeon may want to iteratively place seeds, see
the centerline track in 3D, adjust, re-run. The wrapper pattern would
re-implement Segment Editor's existing interaction chrome (effect
toolbar, in-progress preview, accept/cancel buttons) inside the
orchestrator's vessel card — bespoke UX competing with the Slicer
surface surgeons already know.

The Segment Editor effect framing also opens the upstream-contribution
path per [ADR-0010](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0010-accessibility-and-i18n.md)'s
"align with Slicer, contribute upstream" principle: a well-designed
Kumar-Oram effect could land in upstream Slicer's segmentation effects
extension. The orchestrator still drives the dominant case — the
vessel card includes a "Refine with Kumar-Oram" button that opens
Segment Editor with the segment selected + effect pre-activated
(hybrid pattern per [ADR-0026](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0026-segment-editor-effects.md) — forthcoming) — while the standalone-effect
path remains available for the noisy-AI contingency.

### Alternative H — MONAILabel-DeepGrow for interactive tumor refinement

Originally drafted: tumors get a `LiverSegmentation/ToolWrappers/MONAILabel.py`
that invokes MONAILabel-DeepGrow for interactive point-click tumor
refinement after TotalSegmentator's coarse tumor mask. Mirrors the
TotalSegmentator wrapper pattern and the original 2026-05-14
stitch-decision tool list.

**Rejected because** MONAILabel is a client/server architecture: the
Slicer extension is the client; the AI models run in a separately-
running MONAILabel *server* process (local Docker, native install, or
remote). Surgeon must install + run + maintain the server alongside
Slicer — substantially heavier than the v2.0.0 lazy-pip-install
framing was meant to support. The lazy-pip-install pattern only works
for AI tools that consume as a Python package with no external
runtime; MONAILabel breaks that envelope.

Three v2.1+ paths remain open:

- **DeepGrow inference without MONAILabel server** — pip-install
  `monai` directly and run the DeepGrow model inline. More
  implementation effort (no server scaffolding to lean on) but
  preserves the server-less promise.
- **Custom Segment Editor effect** for interactive tumor refinement —
  similar to Kumar-Oram per [ADR-0026](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0026-segment-editor-effects.md);
  algorithm-of-choice TBD.
- **Slicer-stock GrowFromSeeds / Paint** — non-AI interactive refinement
  with surgeon doing the work.

v2.0 ships tumors with TotalSegmentator + Segment Editor manual fixes
only. The interactive-refinement gap is real but small for the
TotalSegmentator-coarse-mask-plus-manual-edit common case; surgeons
needing more get the deferred-to-v2.1 path.

## Consequences

### What becomes easier

- Stage 2 has one well-defined module home (`LiverSegmentation/`) with
  a clear public surface (one canonical `vtkMRMLSegmentationNode`).
- Downstream stages consume one node reference, not four.
- AI capability does not bloat the base install — surgeons opt in
  per-feature.
- Per-tool wrappers isolate upstream API churn (TotalSegmentator
  rev-bumps land in `ToolWrappers/TotalSegmentator.py` only).
- Per-structure micro-workflows let the surgeon's mental model match
  the UI surface (one card per structure, sequential refinement).
- Scratch-and-Accept gives the surgeon an explicit audit gate on AI
  output without losing recovery paths.

### What becomes harder

- The orchestrator must manage scratch-node lifecycle (creation, persistence,
  garbage collection on module exit or successor Accept).
- Tool-wrapper error handling has more failure modes to surface
  (network, GPU, model file, version mismatch).
- First-use install latency surprises new surgeons — the prompt-on-
  first-use UX must be clear about the wait.
- Per-tool `LabelToSCT.json` files must stay in sync as upstream tools
  evolve their output vocabulary (existing concern, not new).

### Follow-on work

- **Issue [#409](https://github.com/ALive-research/Slicer-Liver/issues/409)**
  — implement `LiverSegmentation/` per this ADR (the module skeleton +
  TotalSegmentator wrapper as the first end-to-end vertical slice).
- **Issue [#408](https://github.com/ALive-research/Slicer-Liver/issues/408)**
  — `LiverSegments/` → `VascularTerritories/` rename clears the
  conceptual space.
- Subsequent PRs add the Kumar-Oram Segment Editor effect (per ADR-0026).
- Interactive tumor refinement (DeepGrow-without-server, custom effect,
  or other) is a deferred v2.1+ decision per Alternative H.
- A settings panel under the Liver shell (a sub-affordance of
  [ADR-0023](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0023-unified-gui-stage-workflow.md)
  §Stage 6) exposes installed-AI-backend status + pre-download
  for offline use.

## Conformance

Invariants that signal this decision is honoured, tagged by how each is
enforced:

- **[test]** — pinned by an automated test; a regression turns CI red.
- **[review]** — a convention upheld at code review. These are mostly
  *absence* properties ("no X under the module"): nobody adds the artifact
  by accident, and a contributor who adds it deliberately would simply
  delete any guard — so an automated "X is absent" test is low-value
  (testing the colour of the sky) and is intentionally NOT written.
- **[future]** — belongs to a later deliverable (the Kumar-Oram effect per
  [ADR-0026](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0026-segment-editor-effects.md));
  not in the v2.0 module-skeleton scope.

- **[test]** `LiverSegmentation/` registers as the scripted module
  `liversegmentation` (so the Liver shell auto-discovers Stage 2) and its
  logic exposes `isStageComplete()`.
- **[review]** `LiverSegmentation/LiverSegmentation.py` hosts the
  orchestrator class; tool wrappers live under
  `LiverSegmentation/ToolWrappers/`.
- **[test]** `LiverSegmentation/CMakeLists.txt` declares no
  `EXTENSION_DEPENDS` entry for `TotalSegmentator` — it is *used*, so
  hard-depending on it is a plausible regression of the lazy-install design.
- **[review]** No `MONAILabel` anywhere in the module — no
  `EXTENSION_DEPENDS` entry and no `ToolWrappers/MONAILabel.py` (out of v2.0
  scope per Alternative H). Pure absence; a convention, not a test.
- **[test]** `slicer.util.pip_install` appears only under
  `LiverSegmentation/ToolWrappers/` — an install call leaking into the
  orchestrator or widget is a real import-purity regression.
- **[review]** No new `vtkMRML*DisplayNode` subclass for segmentation
  output; Stage 2 uses stock `vtkMRMLSegmentationDisplayNode`. Adding a
  custom display node is a deliberate act caught at review.
- **[test]** The orchestrator publishes a single `vtkMRMLSegmentationNode`
  per case: scratch nodes are flagged via a node attribute, and `accept()`
  merges scratch into the one canonical node rather than minting a second.
- **[review]** A Subject Hierarchy "Anatomy" folder (per ADR-0023's Subject
  Hierarchy convention) collects all Stage 2 nodes.
- **[future]** `LiverSegmentation/Effects/SegmentEditorKumarOramEffect.py`
  (a `qSlicerSegmentEditorAbstractEffect` subclass per ADR-0026) and the
  vessel-card "Refine with Kumar-Oram" activation path
  (`setActiveEffectByName("KumarOram")` or equivalent) — deferred to the
  ADR-0026 effect deliverable, not the v2.0 module skeleton.

## References

- [ADR-0002 — Migrate to SlicerLayerDM](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0002-migrate-to-slicerlayerdm.md). Display logic lives in LayerDM Pipelines; the orchestrator is *not* a Pipeline and produces stock-rendered output.
- [ADR-0004 — Python/C++ boundary](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0004-python-cpp-boundary.md). The orchestrator and tool wrappers are Python; no new C++ MRML node classes in v2.0.
- [ADR-0011 — SCT terminology dispatch](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0011-sct-terminology-dispatch.md). Per-tool `LabelToSCT.json` bridges drive the dispatch; §3 path examples were amended in PR #406 to reflect the actual `Resources/Terminology/LabelToSCT/` location.
- [ADR-0012 — LayerDM migration v2.0 scope](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0012-layerdm-migration-v2-scope.md). LiverSegments (now VascularTerritories) and LiverVolumetry LayerDM display-node migrations remain deferred to v2.1.0.
- [ADR-0013 — LayerDM Pipeline pattern](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0013-layerdm-pipeline-pattern.md). Pipeline = one Python class per display-node type. The orchestrator's output is a stock Segmentation node; no per-module Pipeline.
- [ADR-0023 — Unified GUI / six-stage surgeon workflow](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0023-unified-gui-stage-workflow.md). Stage 2 section + AI lazy-install decision + module renames.
- [ADR-0026 — Segment Editor effects in Slicer-Liver](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0026-segment-editor-effects.md) (forthcoming). Codifies the Segment Editor effect pattern with Kumar-Oram as the first instance — and supersedes the 2026-05-15 Kumar-Oram PKS subnote's "LayerDM Pipeline + Python orchestration" framing.
- Tracker [issue #305](https://github.com/ALive-research/Slicer-Liver/issues/305) — v2.0.0 release tracker, T5.1.
- Issue [#413](https://github.com/ALive-research/Slicer-Liver/issues/413) — this ADR's tracking issue.
- Issue [#409](https://github.com/ALive-research/Slicer-Liver/issues/409) — `LiverSegmentation/` module implementation.

---

*AI-assisted authorship: this ADR was drafted with help from Anthropic's Claude (Opus 4.7, `claude-opus-4-7`) via Claude Code, drawing on the 2026-05-21 segmentation-orchestration planner output + the maintainer-resolution section appended to it and the Stage 2 section of ADR-0023.*

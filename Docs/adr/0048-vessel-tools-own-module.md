# 0048. Vessel tools: a module of their own, with the vessel tree as the source

- **Status:** Accepted; superseded in part by [ADR-0049](0049-vessels-confirmed-before-use.md)
- **Date:** 2027-01-01
- **Deciders:** Rafael Palomar
- **Diagrams:** [target-vessel-tree](../architecture/target-vessel-tree.md)
- **Supersedes:** [ADR-0026](0026-segment-editor-effects.md)
- **Supersedes (in part):**
  - [ADR-0024](0024-segmentation-orchestration.md) §"Output contract" and
    §"Per-structure micro-workflows", for the portal and hepatic veins only;
  - [ADR-0034](0034-stage2-segments-table.md) Decisions 3 and 4, where they
    name Kumar-Oram as the vessel tool;
  - [ADR-0037](0037-vascular-territories-off-markups.md) Decision 4, when a
    vessel tree exists.
- **PR:** <filled in on merge>

## Context

Liver vessels need correction by hand: pieces are missing, false pieces are
present, and portal and hepatic veins are mixed up.  The user corrects
*vessels* (extend, connect, remove, cut, change type), not voxels.

ADR-0026 put interactive vessel work in a Segment Editor effect, with
Kumar-Oram as the first one.  That effect was never built, and the model does
not fit.  ADR-0026 limits an effect to one segment, while changing a branch
from portal to hepatic changes two.  It also has no place to keep a tree.

Facts about the code that shape the decision:

- Stage 4 reads one distance volume, made from the segments tagged portal and
  hepatic (`LiverSegmentationLib/distance_maps.py`, ADR-0031).
- Stage 3 recomputes centre lines with VMTK from the vessel surface (ADR-0037
  Decision 4).  It looks for segments tagged with the general Vein or Artery
  codes.  Stage 2 tags them with the portal and hepatic codes, so Stage 3 does
  not find them.
- The undo of the MRML scene is off by default.  It copies every node that
  opts in and keeps its history per scene, not per tool.
- `SlicerLiverInteractionLib` (ADR-0038) handles a small set of points.  Its
  hit test visits every point in Python on each click, and it does not do this
  while the mouse only moves.  Showing the vessel under the mouse in a tree of
  thousands of points needs something faster.

## Decision

### 1. A new module, `VesselTree`

The tools live in a new scripted module, `VesselTree/`, with its own C++ MRML
classes, built like `VascularTerritories/`.  It can be opened on its own.  In
the Liver shell it is part of Stage 2, opened from the portal and hepatic rows
of the segments table.  It is not a new stage.

`LiverSegmentation` and `VascularTerritories` may depend on `VesselTree`, never
the other way round.

The tools are not Segment Editor effects, and the Kumar-Oram effect will not be
built.  The embedded Segment Editor of Stage 2 stays for all structures.

### 2. Three layers

| Layer | Holds | May import |
|---|---|---|
| `VesselTreeCore` | the tree, its edits, tracking, outlines, the surface field, export | numpy, scipy |
| MRML classes | the stored tree and how it is shown | C++, data only (ADR-0004) |
| Module | panel, pipelines, worker, conversion to and from VTK and MRML | everything |

The core does not read files and does not make triangles: it returns blocks of
field values, and VTK makes the mesh.  This keeps it usable outside Slicer, for
example in a web page.

### 3. The tree is the master copy

`vtkMRMLVesselTreeNode` is a C++, data-only, storable and displayable node.  It
holds one `vtkPolyData`:

- **Points**, in RAS millimetres, each with a stable id, radius, type (portal,
  hepatic, unidentified), review state (not decided, confirmed, not sure),
  origin (computed, drawn by hand) and a mark for "changed since import".
- **Links**, as lines from parent to child, each marked computed or made by
  the user.  Links are records of their own, so loops can be allowed later
  without a new file format.  For now the core refuses loops.  Branches are
  worked out from the links and not stored.
- **Removals**, one record each: the removed points, and the changes of type
  and link that the removal caused in what stays.  The points alone do not
  describe the result.  A removed part can be brought back after the scene is
  opened again.  Types and links are then restored too, except where the user
  has changed them since.

Types map to SCT codes in one table ([ADR-0011](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0011-sct-terminology-dispatch.md)).
A connected piece has one type, except across a link the user made between
portal and hepatic after a second question.  Extra short branches are cleaned
out before the tree is stored, so the user never clicks on something not drawn.

**Save and load.**  `vtkMRMLVesselTreeStorageNode` writes `.vtree.vtp`:
compressed, in LPS like other Slicer files, with a schema version.  A reader
must ignore arrays it does not know, and keep them when the file is saved
again.  A hand-edited outline, for example, can then be added later without
breaking files.  Previews and undo history
are not saved.

**Undo.**  The module keeps whole earlier trees in memory, one per accepted
edit, up to a fixed number.  A tree is small, so this is fast and exact.  The
scene's undo is not used.

### 4. Segmentations are the way in and the way out

**In.**  The tree starts from vessel segments: TotalSegmentator, an import or a
manual segmentation.  The mask it starts from is kept unedited in a separate
node, which the tree refers to.

**Out.**  Export happens when the user asks.  It starts from the unedited mask
and applies the marked changes:

| Change | Voxels |
|---|---|
| type | move to the other segment; the wall stays |
| type, to unidentified | leave the portal or hepatic segment and go to a segment of their own, so nothing disappears unseen |
| removed | those that belong to the removed part are cleared |
| added | filled along the new part, into background only |

All other voxels stay identical.  Exporting twice gives the same result, and
undo followed by export gives the earlier result.  The target is the canonical
portal and hepatic segments, or a new segmentation.  If a target segment was
edited by hand since the last export, the module asks first.

### 5. The surface

The vessels are drawn as a convolution surface computed from the tree and, for
thick vessels, the image (Decision 9).  It is derived data: it is rebuilt after
loading and not saved.

- The core computes the field in blocks, in **Python**.  `vtkFlyingEdges3D`
  makes the mesh of each block.
- Each block is remembered under a key made from the points and
  outlines that affect it.
  After an edit, only blocks with a new key are computed.
- During a preview the accepted surface stays as it is.  The blocks that would
  change are drawn see-through beside it.  Accept swaps them in, Esc drops
  them.  The node changes only on accept.  Remove works differently
  (Decision 6).
- The block computation moves to a C++ class without MRML, in the style of
  [ADR-0015](https://github.com/ALive-research/Slicer-Liver/blob/preview/Docs/adr/0015-cpp-algorithm-library.md), only if a profile in Slicer shows
  that it breaks the time limit in Decision 7 (ADR-0004).

### 6. Drawing and clicks

One C++, data-only `vtkMRMLVesselTreeDisplayNode`, with one LayerDM pipeline
for 3D views and one for slice views (ADR-0013, ADR-0032).  They draw the
surface, its outline in slices, the preview, markers and direction lines.

From `SlicerLiverInteractionLib` they use the event handling, the pick seam,
the slice projection and the fading.  Picking a vessel uses a locator over the
tree instead of the library's loop over points.  The preview lives in the
module's Python session, not in MRML, so a scene saved during a preview never
contains it.

Every edit works the same way: show, then accept or drop.  Type and state are
never shown by colour alone (ADR-0010).

**Remove is the central tool.**  No automatic shape is right for every vessel,
so the design relies on quick correction by hand.  It works as in our
prototype:

- **Mark.**  A click in 3D or in a slice marks a length of the nearest vessel,
  equally far to both sides, measured along the vessel.  The mark is shown in
  3D and in the slices.
- **Length.**  The mouse wheel changes it.  It is held at the next junction;
  turning further goes on into all branches beyond, never towards the trunk.
- **Thickness limit.**  Shift + wheel changes it.  Parts thicker than the limit
  stay, and so does everything behind them.  It starts from the thickness at
  the clicked place, so no fixed size separates thick from thin vessels here.
- **Loose pieces.**  What would lose its hold is not removed.  It becomes an
  unidentified piece, and this is shown before the user accepts.  The exception
  is a thick piece that runs straight on into another open end of similar
  width: it is joined to that vessel and keeps its type.
- **Label.**  A label tied to the click shows both settings, says why something
  stops or is refused, and has buttons for everything the wheel does.  The user
  can drag it away.
- **Accept or drop.**  Enter or the button accepts, Esc drops.  One undo takes
  the whole removal back.

Remove takes whole points of the clicked tree.  It changes no radius or
position of what stays, and it never touches the points of a vessel close by.

The preview only marks points on the surface already drawn, so it runs on the
main thread and does not wait for the worker.  On accept the tree changes at
once, and the old surface is shown without the removed part.  The worker makes
the new surface while a sign says that it is working.  The user can go on
meanwhile: a further edit replaces the unfinished surface, and an older surface
never replaces a newer one.

In Slicer the wheel alone moves the slices or zooms in 3D.  It belongs to
Remove only while a mark is shown, and the view shows that.  Ctrl + wheel keeps
zooming, and the slices still move with the keys and the slider.

The start values, steps and ranges are provisional.  They are listed in
[target-vessel-tree](../architecture/target-vessel-tree.md), not here.  Open:
how the slices follow a mark made in 3D, and how that mark draws attention in
the slices.

### 7. Slow steps run in a worker process

Nothing that takes longer than about 0.1 s runs on the main thread.

| Where | Steps |
|---|---|
| Main thread | picking, drawing, accepting, undo |
| `VesselTree` worker | mask to tree, types, wall and outline measurement, tracking for a preview, surface blocks, export |
| Stage 2 job queue (ADR-0034) | TotalSegmentator, as today |

The worker is one `QProcess` that stays alive while the module is open and
holds the image and the tree.  The Stage 2 queue cannot do this: it runs one
job at a time, so an edit would wait for a segmentation to finish.  Each answer
names the tree version it was made for, and an answer for an older version is
dropped.  If the worker stops, the tree is unharmed and the module says so.

### 8. What changes for the consumers

| Consumer | With a tree | Without a tree |
|---|---|---|
| Canonical segmentation (ADR-0024) | still the source for liver and tumours; its vessel segments are an input or an export | as today |
| Segments table (ADR-0034) | same rows and statuses; an edit sets the affected rows back to `InProgress`; rows older than the tree say so | as today |
| Territories (ADR-0037) | centre lines come from the tree, without VMTK | VMTK, as today |
| Resection distances (ADR-0031) | portal and hepatic channels come from the vessel model; see below | as today |
| Volumetry | no change | no change |

One function answers "which vessels does this case have?", so that no consumer
chooses for itself.

**Distances.**  The model and the segmentation can differ, mostly in thick
vessels, and either can be wrong.  A vessel that is too thin makes the margin
look larger than it is; one that is too wide makes it look smaller, which is
the safer error.  The distance is therefore measured to the *nearer* of
two: the model, and the source mask with the user's edits applied.  An outline that
lies inside the segmentation can then not make the distance look too large.
This does not help where both are too thin.

An edit marks the distance map as out of date and never recomputes it by
itself.  Unidentified vessels are in neither channel, and the panel says so
wherever distances are shown.

**Difference view.**  The module shows where model and source mask differ, in
slices and in 3D.  It shows that the two disagree, not which one is right.  The
panel says so, and the user judges against the image.

### 9. Thick vessels: corrected by hand

Most vessels are drawn round, with one radius per point.  Thick vessels get an
outline that need not be round.  It is measured from the **image**, not from the
source mask, and smoothed along the vessel.  Where the image shows no clear
wall, or the image is missing, it falls back to round.  How far it may differ
from round is limited.  This is the default.  Which vessels count as thick is a
provisional setting in the code.

The outline is computed from the tree and the image when it is needed, and not
stored.  The surface, the difference view and the distances all use the same one.

There is no search for one automatic shape that suits all vessels, and no
option for a finer outline.  The source mask can itself be wrong at thick
vessels, so a model that agrees with it is not shown to be right.  What is
wrong is corrected by hand, first of all with Remove (Decision 6).

Open: a bulge on the side of a thick vessel is not a piece of its own in the
tree, so Remove cannot take it away.  Whether this needs a separate tool, and
which, is not decided.  Such a tool would follow the same show-then-accept
rule, leave neighbouring vessels alone, and never add or remove centre lines.

### 10. Research label

The panel says that the tools are for research, until a study shows that the
corrected vessels are good enough.

### 11. Origin and licence

All code is BSD-3-Clause.  It moves in from our prototype piece by
piece, with the step that needs it and as new commits.  In the end there is one
copy, here.

The idea of following a vessel through its
cross-sections comes from Kumar et al. (see References) and is credited in the
code and the user documentation.  No code is copied from NorMIT, and no model
weights with a non-commercial licence are used or shipped.

### 12. Version 2 only

Nothing of this goes to `main` while stable Slicer uses that branch.

## Order of work

The work is done in small steps, each with its tests (ADR-0003, ADR-0027).
Tests use made-up shapes.  The steps are grouped into five reviews, and each
review ends in something the user can open and try.

| Review | Steps | What can be tried |
|---|---|---|
| A. Stage 3 finds the vessels | 1 | territories from Stage 2's own portal and hepatic segments |
| B. See the tree | 2–6 | make a tree from a segmentation, look at it, save it, open it again |
| C. Correct and export | 7–9 | fix types, remove false vessels, export the result |
| D. Use the tree | 10–11 | resection distances and territories from the corrected vessels |
| E. Add vessels | 12–13 | extend and connect, go through the list of places |

| # | Step | The test that shows it works |
|---|---|---|
| 1 | Stage 3 recognises segments tagged portal and hepatic | Stage 2's own segments are found; this test is written first and must fail |
| 2 | Core: tree, checks, comparing two trees, undo | undo is exact; a loop is refused; imports without Slicer |
| 3 | Node, display node, storage | save and load give the same tree, also removed parts and unknown arrays |
| 4 | Worker process | an answer for an older tree is dropped; a stopped worker changes nothing |
| 5 | Segmentation to tree | known shapes give the known tree, also in a tilted scan |
| 6 | Surface in 3D and slices; difference view | a straight vessel keeps its radius; a thick vessel without a clear wall is drawn round; after an edit a local refresh equals a full rebuild |
| 7 | First edits: change type, cut | the node changes only on accept; Esc leaves no trace |
| 8 | Remove with an adjustable extent, bring back, "it is a vessel", "not sure" | the same length and limit always select the same part; the length is held at a junction; a vessel close by is unchanged; loose pieces become unidentified; one undo takes it all back; removed parts come back after reopening |
| 9 | Export | voxels away from the edits are identical; unidentified pieces are in their own segment; nothing is left behind after remove or cut |
| 10 | Distances use the model | never larger than the distance to either source |
| 11 | Territories from the tree | same kind of centre-line model as the VMTK path gives |
| 12 | Extend, connect | portal to hepatic needs the second question; a refused extension draws nothing |
| 13 | List of places to check | finishing the list confirms no row |
| 14 | A tool for bulges on thick vessels, only if wanted (Decision 9) | neighbours and centre lines unchanged |

Reviews B to E are larger than the 400 lines that
[ADR-0039](0039-ai-assisted-development-working-agreements.md) aims for.  That
is accepted here, because a single step often shows nothing to try.  Each step
stays a separate group of commits that can be read and tested alone.

After review C the tools are useful on their own: separate, checked portal and
hepatic veins that can be exported.

## Alternatives considered

### Alternative A — Segment Editor effects (ADR-0026)

Familiar buttons and preview for free.  An effect works on one segment, and the
tree would have to live somewhere else anyway.

### Alternative B — part of `LiverSegmentation`

It is the same stage for the user.  But `LiverSegmentation.py` is already the
largest module file, has no C++ classes, and the territories module would have
to depend on all of it.

### Alternative C — part of `VascularTerritories`

It already has centre lines.  But it is Stage 3, and Stage 2 and the resection
distances would then depend on a later stage.

### Alternative D — a stock model node for the tree

It saves, loads and draws without new code.  But any module can change its
points, LayerDM needs a display node type of its own, and nothing would mark it
as the master copy.  That was acceptable for a side product, not for the source.

### Alternative E — a parameter node or a scripted node

A parameter node keeps its values as text inside the scene file, which is slow
and large for thousands of points.  Scene storage and file types need a C++
class (ADR-0004).

### Alternative F — segmentation as the master, tree as a helper

Every edit would be turned into voxels and the tree computed again.  Type,
state and hand-made links would be lost or guessed each time.

### Alternative G — export by redrawing all vessels from the tree

Simpler, and it moves the vessel wall everywhere, also where nobody edited.

### Alternative H — Python threads instead of a worker process

Less copying of data.  But computation in Python threads can still hold up the
interface, and ADR-0034 warns against threads near Qt and MRML.

## Consequences

- Vessels now have a master copy outside the canonical segmentation.  The one
  function of Decision 8 and the "older than the tree" mark keep the two apart.
- A second mask is kept in the scene.  It is cropped to the vessels.
- Turning a mask into centre lines needs a thinning step that neither numpy
  nor scipy has.  scikit-image (BSD) has one and comes with TotalSegmentator,
  but not with Slicer.  The module uses it in the import step only, outside the
  core, and explains what is missing when it is not there.
- There is a second background process, with its own failures to handle.
- The distance to the nearer of two sources can be too careful near removed
  vessels if export leaves voxels behind.  Step 9 comes before step 10 for that
  reason.
- Each step updates the documents that describe what it replaces.  Step 3 adds
  the node to `target-mrml-node-hierarchy.md`.  Step 7 removes Kumar-Oram from
  `ui-stage-2-anatomy-definition.md`, `gui-stage-flow.md` and
  `Resources/Terminology/LabelToSCT/`.

## Conformance

The tests in "Order of work" are added with their steps.  In addition:

- `VesselTreeCore` imports in a Python that has only numpy and scipy.
- `VesselTree` does not import `LiverSegmentation` or `VascularTerritories`.
- No class derives from `AbstractScriptedSegmentEditorEffect`.
- No displayable manager is added (ADR-0013 §5).
- The panel shows the research label.

## References

- R. P. Kumar, F. Albregtsen, M. Reimers, B. Edwin, T. Langø, O. J. Elle,
  "Three-Dimensional Blood Vessel Segmentation and Centerline Extraction based
  on Two-Dimensional Cross-Section Analysis", *Annals of Biomedical
  Engineering*, 2014, doi:10.1007/s10439-014-1184-4.
- R. P. Kumar et al., "Blood Vessel Segmentation and Centerline Tracking Using
  Local Structure Analysis", *IFMBE Proceedings*, 2015,
  doi:10.1007/978-3-319-11128-5_31.
- J. Bloomenthal, K. Shoemake, "Convolution surfaces", *ACM SIGGRAPH Computer
  Graphics*, 1991, doi:10.1145/127719.122757.
- S. Oeltze, B. Preim, "Visualization of vasculature with convolution surfaces:
  method, validation and evaluation", *IEEE Transactions on Medical Imaging*,
  2005, doi:10.1109/tmi.2004.843196.

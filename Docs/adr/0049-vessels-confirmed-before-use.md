# 0049. Later stages use the vessels only after they are confirmed

- **Status:** Accepted
- **Date:** 2027-01-01
- **Deciders:** Rafael Palomar
- **Diagrams:** [target-vessel-tree](../architecture/target-vessel-tree.md)
- **Supersedes (in part):**
  - [ADR-0048](0048-vessel-tools-own-module.md) Decision 4 §"Out", Decision 8
    and the order of work, where this ADR says otherwise;
  - [ADR-0023](0023-unified-gui-stage-workflow.md) §"Distance maps": maps are no
    longer computed by themselves on entering Stage 4.
- **PR:** <filled in on merge>

## Context

ADR-0048 makes the vessel tree the master copy of the vessels.  Stage 3
(territories) and Stage 4 (distances) read the tree, while the segments table
of Stage 2 still shows segments.  Three gaps were found in that design before
anything of it was built:

1. **Vessels added later are ignored.**  The tree is made from the segments
   once.  If the user then paints a missing vessel, imports another
   segmentation or runs the segmentation again, the table shows the new vessel.
   Territories and distances do not have it.
2. **An old distance map can look up to date.**  ADR-0048 lets an edit of the
   tree mark the map as out of date.  It does not say where the mark is saved,
   and no other change sets it.  ADR-0023 lets the map be computed by itself,
   ADR-0048 does not.
3. **The review step is skipped.**  [ADR-0034](0034-stage2-segments-table.md)
   lets later stages use a segment only when the user has set it to
   `Completed`.  With ADR-0048 they read a tree whose rows are still
   `InProgress`.

All three come from the same question: when do tree and segments count as the
same vessels, and who says so?

## Decision

**The user's `Completed` on a vessel row is the moment when tree and segment
agree, and later stages use the vessels only from then on.**

The tree stays the master copy, and Stages 3 and 4 still read it.

### 1. Tree and segment are compared, not assumed equal

The tree node keeps two records for each vessel type, portal and hepatic.  Both
are saved in its `.vtree.vtp` file:

- the **edit number** of the tree at the last export.  Every accepted edit
  gives the tree a new, unique edit number, and undo brings the old one back;
- a **checksum** of the voxels of the rows of that type, taken when they last
  agreed with the tree.

If the edit number differs, the tree has changes that the segment lacks.  If
the checksum differs, the segment was changed outside the tree tools.  It does
not matter how, in which module, or whether the scene was closed in between.
Several rows of one type are compared together.

In both cases the row goes back to `InProgress`, and its tooltip and the panel
say what differs.

### 2. Changes to a segment can be taken into the tree

"Take into the tree" shows what changed in the segment.  Like every edit of
ADR-0048, it is shown first and then accepted or dropped.

| Change in the segment | Becomes |
|---|---|
| new voxels that form a vessel | a new piece of the tree, drawn by hand; joined where it touches one vessel, otherwise a loose piece of the row's type |
| erased voxels around a length of vessel | a proposal to remove that length |
| small changes of the wall | no change of the tree |

The voxels themselves are kept as well, in a **layer of hand changes** (added,
erased) beside the source mask.  The source mask stays unedited.  An export
starts from the source mask, applies the layer, and then the edits of the tree.
Nothing painted by hand is lost, also where it gives no centre line.

Where the tree and the segment changed at the same place, the panel lists the
place and the user chooses.  Accepting also writes the result into the segment,
so that both agree afterwards.

### 3. `Completed` needs agreement

Setting a vessel row to `Completed` while tree and segment differ does not
confirm it.  The row returns to `InProgress`, and the panel shows the
difference with two buttons: "Write into the segment" (the export) and "Take
into the tree".  Once they agree, the user sets `Completed` again.  The module
never sets it by itself (ADR-0034).

This replaces the question that ADR-0048 asks before an export into a segment
edited by hand.  An export into a new segmentation stays possible at any time
and confirms nothing.

### 4. Later stages use confirmed vessels only

The one function of ADR-0048 that answers "which vessels does this case have?"
gives for each type either the confirmed vessels or the reason why there are
none: not confirmed, tree and segment differ, or marked as absent.

| Consumer | Confirmed | Not confirmed |
|---|---|---|
| Territories | centre lines from the tree | the vessel cannot be chosen, and the panel says why |
| Distances | the nearer of the tree's surface and the confirmed segment | the channel is marked as absent; wherever distances are shown, the panel says that this vessel is not in them |

The confirmed segment *is* the source mask with all changes applied, so this is
the same nearer-of-two rule as in ADR-0048.

It never falls back to an earlier version by itself.  The reason is always
shown, because a missing vessel looks the same as a safe distance.

### 5. A distance map knows what it was made from

Out of date is found by comparing, not by setting a mark.  When a map is
computed, these are written into its volume node and saved with the scene:

- for each of the four channels, the checksum of the segment it was made from,
  or "absent";
- for the vessel channels, also the edit number of the tree;
- the checksum of the grid it was computed on, and the version of this record.

Whoever shows distances compares them with the scene.  If anything differs, or
the record is missing, the map is **out of date**: margin colours and the
resectogram are switched off, and the panel says what changed, with a
"Compute" button.  Undo that brings back the same vessels makes the map valid
again, once their rows are confirmed.

A map is computed only when the user asks, with or without a vessel tree.  Maps
are optional: computing takes time and memory, and not every case has the images
for it.  This settles the contradiction between ADR-0023 and ADR-0048.
Today Stage 2 computes one after an import; that stops when the record and the
button are there (step 10).

### 6. Without a tree

The record of Decision 5 is written and compared also without a tree, because
an edited liver or tumour makes a map just as old.  Everything else stays as it
is today.

## Changes to the order of work

The reviews of ADR-0048 stay.  Their steps gain this:

| Review | Step | Added | The test that shows it works |
|---|---|---|---|
| B | 3 | edit number and checksums in the node and its file | after save and load, an unchanged row still agrees; a row painted in between does not |
| B | 5 | layer of hand changes beside the source mask | the source mask is identical before and after |
| C | 9 | "Take into the tree", and the check at `Completed` | a painted vessel arrives in the tree and survives an export; `Completed` is refused while the two differ |
| D | 10 | the record in the map, and the comparison | after reopening a scene, a map made before the last edit is out of date; an unconfirmed vessel is absent and named |
| D | 11 | confirmed vessels only | an edited, unconfirmed vessel cannot be chosen |

## Alternatives considered

### Alternative A — later stages read only the segments

The tree would live only in its own module, and import and export would be the
only connection.  This is simpler, and closes all three gaps.  But Stage 3 would
compute centre lines again from voxels and lose the links and types the user
set, and distances would be as coarse as the voxels.  What the user corrected
would reach the later stages only in part.

### Alternative B — keep tree and segment the same all the time

Every stroke in the Segment Editor would change the tree and every edit of the
tree would change voxels.  A half-painted vessel gives a wrong tree, and the
user would see vessels change that they did not touch.

### Alternative C — later stages use the last confirmed version

The user could go on planning while vessels are being corrected.  But then the
views show vessels that the table no longer shows, and this is the first gap
again.

### Alternative D — a saved "out of date" mark on the map

Less to compute.  But every module that changes a segment would have to set it,
also modules that are not ours.

## Consequences

- One more step for the user: after an edit, the row has to be confirmed again
  before Stages 3 and 4 use the vessel.
- Correcting a vessel in the middle of planning switches the margin colours off
  until the map is computed again.
- Maps in scenes saved earlier have no record and must be computed once more.
- A checksum over the voxels of a segment takes time.  It is computed once per
  change, and not while the user is painting.
- Step 9 becomes larger.  It may be split into two groups of commits.

## Not decided here

Three smaller questions about ADR-0048 are left to the review that needs them:
which branches belong to which territory (D), what happens where portal and
hepatic vessels overlap (C), and what an export does at a cut (C).

Today the distance map also takes segments that are not `Completed`.  ADR-0034
already says that it should not; changing that without a tree is separate work.

## Conformance

The tests in "Changes to the order of work" are added with their steps.  In
addition:

- No consumer reads the tree node or the vessel rows other than through the one
  function of Decision 4.
- No code sets a vessel row to `Completed`.

## References

- [ADR-0031](0031-distance-map-input-on-resection-plan.md): the distance map is
  an input of the resection plan.
- [ADR-0039](0039-ai-assisted-development-working-agreements.md): steps and
  their tests.

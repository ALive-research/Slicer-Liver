# Target: the vessel tree and its module

How the vessel tools of [ADR-0048](../adr/0048-vessel-tools-own-module.md) and
[ADR-0049](../adr/0049-vessels-confirmed-before-use.md) fit together: the three layers, where the vessels come from, and who reads them.
Nothing of this is built yet.

```mermaid
flowchart TB
    subgraph IN["Way in"]
        SEG["Vessel segments<br/>TotalSegmentator, import, manual"]
        IMG["CT image<br/>(Stage 1)"]
    end

    subgraph MOD["VesselTree module"]
        UI["Panel and edit session<br/>preview, accept, undo"]
        PIPE["LayerDM pipelines<br/>3D and slice"]
        WORK["Worker process<br/>runs VesselTreeCore<br/>(numpy, scipy)"]
    end

    subgraph SCENE["MRML scene"]
        TREE["vtkMRMLVesselTreeNode<br/>MASTER COPY<br/>points, links"]
        DISP["vtkMRMLVesselTreeDisplayNode"]
        STORE["vtkMRMLVesselTreeStorageNode<br/>.vtree.vtp"]
        MASK["Source mask<br/>never edited"]
        HAND["Layer of hand changes<br/>added, erased"]
        CANON["Canonical segmentation<br/>(ADR-0024)"]
        CHECK{"Row Completed,<br/>tree and segment agree?"}
    end

    subgraph OUT["Who reads the vessels"]
        TABLE["Segments table<br/>(Stage 2)"]
        TERR["VascularTerritories<br/>(Stage 3)"]
        DIST["Resection distances<br/>(Stage 4)"]
    end

    SEG --> MASK
    MASK --> WORK
    IMG --> WORK
    WORK -. "proposed change" .-> UI
    WORK -. "surface blocks" .-> PIPE
    UI == "accepted edit" ==> TREE
    PIPE -. "clicks" .-> UI
    UI -. "preview" .-> PIPE
    TREE --- DISP
    TREE --- STORE
    TREE -- "refers to" --> MASK
    DISP --> PIPE
    TREE --> WORK
    WORK == "export, on request" ==> CANON
    CANON --> TABLE
    CANON -- "painted by hand" --> HAND
    HAND -. "take into the tree" .-> UI
    HAND --> WORK
    TREE --> CHECK
    CANON --> CHECK
    CHECK -- "yes" --> TERR
    CHECK -- "yes" --> DIST

    classDef master fill:#ffe9a8,stroke:#a06000,stroke-width:3px
    class TREE master
```

## How to read it

- **Yellow box:** the one place where vessels are stored and changed.
- **Thick arrow:** writes data the user keeps.  After the import there are two: an
  accepted edit changes the tree, and an export changes the segmentation.  The worker itself
  never touches the scene.  It sends results back, and the module writes them
  on the main thread.
- **Thin arrow:** reads, or hands data on.
- **Dashed arrow:** short-lived, never saved.
- **Line without an arrow:** belongs to the same node.

Territories read the tree.  The resection distances read the tree and the
confirmed segment on purpose, and the nearer one counts (ADR-0048, Decision 8).
Without a tree, the three readers on the right use the canonical segmentation as
they do today.

## When later stages may use the vessels

Each vessel type, portal and hepatic, is in one of these states (ADR-0049).
Stages 3 and 4 use the vessels only in the state `Completed`.

```mermaid
stateDiagram-v2
    direction LR
    Agree: They agree, not confirmed
    Differ: Tree and segment differ
    Done: Completed

    [*] --> Agree: make the tree
    Agree --> Differ: edit the tree, or change the segment
    Differ --> Agree: write into the segment, or take into the tree
    Agree --> Done: the user sets Completed
    Done --> Differ: edit the tree, or change the segment
```

A distance map keeps a record of the vessels, liver and tumours it was made
from.  If that no longer matches the scene, the map is out of date and not
shown.

## One edit, from click to scene

This holds for every edit except Remove, which is shown below.

```mermaid
sequenceDiagram
    actor User
    participant Pipe as Pipeline
    participant Session as Edit session
    participant Worker
    participant Tree as Tree node

    User->>Pipe: click on a vessel
    Pipe->>Session: position, nearest vessel
    Session->>Worker: request, with tree version
    Worker-->>Session: changed points, surface blocks
    Session->>Pipe: draw the preview
    alt accept
        User->>Session: second click, Enter or button
        Session->>Session: keep the earlier tree for undo
        Session->>Tree: write the new tree
        Tree-->>Pipe: modified: swap in the new blocks
    else drop
        User->>Session: Esc
        Session->>Pipe: remove the preview
    end
```

An answer that names an older tree version is dropped.

## Remove, from mark to new surface

The preview does not wait for the worker, and neither does the removal itself
(ADR-0048, Decision 6).

```mermaid
sequenceDiagram
    actor User
    participant Pipe as Pipeline
    participant Session as Edit session
    participant Worker
    participant Tree as Tree node

    User->>Pipe: click on a vessel
    Pipe->>Session: position, nearest vessel
    Session->>Pipe: mark a length, show the label
    loop as often as needed
        User->>Session: wheel or buttons: length, thickness limit
        Session->>Pipe: mark the new selection, and what would come loose
    end
    alt accept
        User->>Session: Enter or button
        Session->>Session: keep the earlier tree for undo
        Session->>Tree: write the new tree
        Session->>Pipe: old surface without the removed part, "working"
        Session->>Worker: request, with tree version
        Worker-->>Session: surface blocks
        Session->>Pipe: swap in the new blocks
    else drop
        User->>Session: Esc or button
        Session->>Pipe: remove the mark
    end
```

If the user edits or undoes again before the blocks arrive, the unfinished
surface is dropped and one new surface serves all edits so far.

### Controls and start values

All numbers are provisional: they were chosen, not derived from data.

| Setting | Controls | Start | Step | Range |
|---|---|---|---|---|
| Length, in mm along the vessel to each side of the click | wheel; − and + buttons; "To junctions" | 5 mm, or less if the junctions are nearer | 8 %, at least 1 mm | 0.5 mm to all that can go at the present limit |
| Thickness limit, kept as a radius and shown as a diameter | Shift + wheel; − and + buttons | 1.5 × the smoothed radius at the click | 12 %, at least 0.1 mm radius | radius at the click to the largest radius further out ("any") |

- Both settings start anew at each click.
- The label shows the total length that would go, not the length to each side.
- A click counts for a vessel up to 2 mm outside its wall.
- At a junction two notches of the wheel do nothing and the third goes on.  The
  + button does not wait.  The junction point itself stays.
- An open end shorter than 2 mm goes too, instead of being left over.
- A click on another vessel moves the mark there.  A click beside all vessels
  keeps it.
- Undo and redo are buttons.  They get keys only if those are free in Slicer.
- The label starts at the edge of the clicked view, away from the click, with a
  thin line to it.  Once dragged, it stays where the user put it.

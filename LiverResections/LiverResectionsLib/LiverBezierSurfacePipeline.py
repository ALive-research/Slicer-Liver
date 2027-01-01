# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital.  All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.
"""State-aware LayerDM Pipeline for the Bezier-surface concept.

This is the first concrete instantiation of the LayerDM Pipeline
pattern committed by `ADR-0013`_ §4 and the LiverMarkups dissolution
named by `ADR-0014`_ §2.  One Pipeline observes a
``vtkMRMLBezierSurfaceNode`` (data, ADR-0014 §1), its paired
``vtkMRMLParametricSurfaceDisplayNode`` (decoration, ADR-0013 §8) and —
when wired — the orchestrating ``vtkMRMLResectionPlanNode``'s
``State`` / ``InitializationMode`` (per ADR-0013 §4).
The Pipeline owns three Representations keyed on the
``(state, initMode)`` tuple; ``UpdatePipeline()`` activates whichever
Representation matches the current tuple.

Pipeline base class
-------------------
ADR-0013 §5 names ``vtkMRMLLayerDMScriptedPipeline`` (imported as
``from LayerDMLib import vtkMRMLLayerDMScriptedPipeline``) as the
canonical base.  T2.6-LayerDM swapped from the project-local stand-in
to a hard requirement on the upstream LayerDM library.  Unit tests
that previously ran in pure-Python pytest now ``pytest.importorskip
("LayerDMLib")`` at module level — they execute only inside a Slicer
process where LayerDMLib is importable.

Lifecycle (LayerDM-managed)
---------------------------
Per ADR-0013 §5 the Pipeline is created and destroyed by LayerDM's
``vtkMRMLLayerDMPipelineManager``:

1. ``__init__()`` — no-arg constructor (LayerDM contract).  Calls
   ``SetPythonObject(self)`` via the base.  Initialises Representation
   slots to ``None``; Representations are built lazily once the
   display node is attached and a renderer is available.
2. ``SetViewNode(viewNode)`` — assigned by the manager before
   ``SetDisplayNode``; observed for ``ModifiedEvent`` by the base.
3. ``SetDisplayNode(displayNode)`` — assigned by the manager.  The
   override derives ``self._data_node = displayNode.GetDisplayableNode()``,
   wires the observers, and builds Representations the first time it
   runs.
4. ``UpdatePipeline()`` — called by the manager when the display
   node, data node, or view state changes (and on ``ResetDisplay()``).
   Performs the ``(state, initMode)`` dispatch and forwards to the
   active Representation's ``update()``.  Idempotent.
5. ``cleanup()`` — invoked from ``OnRendererRemoved`` (and by direct
   callers in tests).  Detaches observers and tears down
   Representations.

Observer dispatch
-----------------
The Pipeline attaches three ``vtkCommand::ModifiedEvent`` observers:

* On the **data node** — ``vtkMRMLBezierSurfaceNode`` —
  geometry / state-machine mutations.
* On the **display node** — ``vtkMRMLParametricSurfaceDisplayNode`` —
  decoration mutations.
* On the **orchestrating-state node** (optional, when wired) —
  ``vtkMRMLResectionPlanNode`` — coarse-grained workflow state
  changes that some Representations gate on.

All three callbacks route into ``UpdatePipeline()``.  See ADR-0013 §4
for the rationale: the orchestrating-state node's ``State`` /
``InitializationMode`` drive Representation dispatch.

Idempotency
-----------
``UpdatePipeline()`` memoises the (state, initMode, dataMTime,
displayMTime, resectionMTime) tuple it ran against most recently.  A
second call with no intervening node mutation is a no-op — required
by ADR-0013 §3's ``update()`` contract.

Pipeline-creator registration
-----------------------------
The C++ ``qSlicerLiverResectionsModule::setup()`` performs ADR-0013
§5's three-call contract:

* Call 1 — ``vtkMRMLScene::RegisterNodeClass`` for the
  ``BezierSurface{Node,DisplayNode,StorageNode}`` trio (landed by the
  prior T2.6 commit).
* Call 2 — ``vtkMRMLLayerDisplayableManager::RegisterInFactory`` +
  ``RegisterInDefaultViews`` (lands here, in the C++ ``setup()``).
* Call 3 — ``vtkMRMLLayerDMPipelineFactory::GetInstance()->Add
  PipelineCreator(...)`` (lands here, delegated from C++ ``setup()``
  to the Python ``registerPipelineCreator()`` function defined at
  module bottom, via the loadable-module's ``pythonManager()``).

References
----------
* `ADR-0011`_ — SCT terminology dispatch (the ``TerminologyEntry``
  field on the display node is the dispatch key for the Pipeline's
  colour / label / badge decisions when populated).
* `ADR-0013`_ §4, §5 — Pipeline pattern + three registration calls
  (primary spec).
* `ADR-0014`_ §2 — LiverMarkups dissolution (names the three
  Representations and their state-conditional dispatch).
* `ADR-0008`_ — testing strategy (three-tier coverage).

.. _ADR-0011: ../../Docs/adr/0011-sct-terminology-dispatch.md
.. _ADR-0013: ../../Docs/adr/0013-layerdm-pipeline-pattern.md
.. _ADR-0014: ../../Docs/adr/0014-livermarkups-dissolution.md
.. _ADR-0008: ../../Docs/adr/0008-testing-strategy.md
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import vtk

# --------------------------------------------------------------------------- #
# Pipeline base — hard-required on the upstream LayerDM library per ADR-0013
# §5.  Importable from any Slicer process that loaded the
# SlicerLayerDisplayableManager extension (an unconditional
# ``EXTENSION_DEPENDS`` entry of Slicer-Liver).  Tests that exercise this
# module outside Slicer ``pytest.importorskip("LayerDMLib")`` at module
# level — the standalone path that pre-dated T2.6-LayerDM is retired.
# --------------------------------------------------------------------------- #

from LayerDMLib import vtkMRMLLayerDMScriptedPipeline as _PipelineBase

try:
    from .Representations.DistanceMapLayout import distance_map_state
except ImportError:  # staged without the package
    from Representations.DistanceMapLayout import (  # type: ignore[no-redef]
        distance_map_state,
    )

_LOGGER = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Representation slots — keyed strings used both as the dict key in
# ``_representations`` and as the dispatch key in ``_select_representation``.
# Names match ADR-0014 §2.
# --------------------------------------------------------------------------- #

REPRESENTATION_SLICING_PLANE_INIT = "SlicingPlaneInit"
REPRESENTATION_DISTANCE_SPHEROID_INIT = "DistanceSpheroidInit"
REPRESENTATION_BEZIER_PLANNING = "BezierPlanning"
REPRESENTATION_CONFIRMED = "Confirmed"


# --------------------------------------------------------------------------- #
# State / mode integer constants
# --------------------------------------------------------------------------- #
#
# These mirror the C++ enum values pinned on
# ``vtkMRMLBezierSurfaceNode`` (header lines 135-151).  Pinning the
# Python constants explicitly means the Pipeline can read state /
# mode integers off any node-shaped object (real or stub) without a
# hard dependency on the wrapped MRML module being importable — the
# pure-Python unit tests under ``Testing/Python/unit/`` rely on that.
# When the wrapped node IS importable, ``GetState() == STATE_INIT``
# matches the C++ enum ``vtkMRMLBezierSurfaceNode::Init == 0`` and
# the dispatch tables agree.

STATE_INIT = 0
STATE_PLANNING = 1
STATE_CONFIRMED = 2

INIT_MODE_SLICING_PLANE = 0
INIT_MODE_DISTANCE_SPHEROID = 1

#: Display-space pick radius for the Init-handle drag, in pixels (the same
#: ADR-0032 value the control-point drag uses).
INIT_HANDLE_PICK_RADIUS_PX = 20.0

# The v1 COMPOSITE init loop's coordination lives on the resection state
# machine (ADR-0035): this Pipeline translates raw gestures into domain
# events (request()) and reads the phase through the machine's
# accessors -- it never writes the phase attribute itself.
try:  # pragma: no cover - exercised once per import path
    from . import ResectionStateMachine as _machine
except ImportError:  # top-level import path (the unit layer's sys.path setup)
    import ResectionStateMachine as _machine  # type: ignore[no-redef]


class LiverBezierSurfacePipeline(_PipelineBase):
    """State-aware Pipeline for the Bezier-surface concept.

    Constructed by LayerDM's ``vtkMRMLLayerDMPipelineManager`` via the
    creator registered by ``registerPipelineCreator()`` at module
    bottom.  No-arg constructor per the LayerDM contract.

    Direct instantiation is supported for tests that run inside a
    Slicer process (i.e. with LayerDMLib importable); those tests
    perform the same wiring the manager would:

    .. code-block:: python

        pipeline = LiverBezierSurfacePipeline()
        pipeline.SetDisplayNode(display_node)  # derives data_node

    The Pipeline owns three Representation slots keyed on the
    ``(state, initMode)`` tuple; ``UpdatePipeline()`` activates
    whichever Representation matches the current tuple.

    Idempotency
    -----------
    ``UpdatePipeline()`` is idempotent: the Pipeline records the
    ``(state, initMode, dataMTime, displayMTime, resectionMTime)``
    tuple it last ran against and short-circuits when nothing has
    changed.
    """

    def __init__(self) -> None:
        super().__init__()

        # Node handles — populated when the manager calls the
        # corresponding setters.  ``SetDisplayNode`` derives
        # ``_data_node`` from ``displayNode.GetDisplayableNode()``.
        self._data_node: Any | None = None
        self._display_node: Any | None = None
        self._resection_node: Any | None = None
        # The plan's distance-map volume, see ``_watch_distance_map``.
        self._distance_map_volume: Any | None = None

        # Scene ``MTime`` the last plan reverse-resolution scan ran against
        # (ADR-0031).  The scan (``GetNodesByClass``) is gated on this so a
        # bare surface with no owning plan does not full-scene-scan on every
        # ``UpdatePipeline`` tick; it re-scans only when the scene structure
        # changes (a plan added later).  ``None`` forces a scan on the next
        # dispatch (reset when the display/data node changes).
        self._last_resection_scan_mtime: int | None = None

        # The cross-view locator node (ADR-0025), reverse-resolved from the
        # scene (v2.0 has exactly one).  Observed so its picked-point changes
        # re-dispatch; threaded onto the active Representation's consumer seam.
        # Discovery is gated on the scene ``MTime`` (like the plan scan) so a
        # position update to an already-resolved locator rides its own observer
        # rather than a per-tick class scan.
        self._locator_node: Any | None = None
        self._last_locator_scan_mtime: int | None = None

        # Observer tags so ``cleanup()`` can detach precisely.  Index
        # by ``id(node)`` because ``vtkObject`` subclasses are not
        # universally hashable on identity.
        self._observer_tags: dict[int, list[int]] = {}
        # Parallel strong-ref list so ``cleanup()`` can iterate
        # observed nodes by reference (not by id) when calling
        # ``RemoveObserver``.
        self._observed_node_refs: list[Any] = []

        # Memoised dispatch input — see ``UpdatePipeline`` for the
        # invariant.
        self._last_update_key: tuple | None = None

        # Last (state, initMode, geometry-digest) a render was requested
        # for — the observer callback's render-request gate (see
        # ``_on_node_modified``).
        self._last_render_key: tuple | None = None

        # SlicingPlane Init-placement progress (ADR-0032 slice 3a): how many
        # of the fixed two slicing-plane init points have been placed on the
        # current carrier.  The node has no on-node placed-count (the array is
        # a fixed 2 slots), so the Pipeline owns it; reset when the carrier
        # changes (SetDisplayNode).
        self._slicing_plane_points_placed: int = 0
        # Re-entrancy latch: auto-seeding mutates the carrier, whose
        # ModifiedEvent re-enters _reconcile -> the hook.  Without the latch
        # the nested calls re-seed before the counter increments (the
        # observer-mutation recursion of the LayerDM gotcha triad).
        self._auto_seeding = False

        # DistanceSpheroid Init-placement progress (ADR-0032 slice 3b): how many
        # distance-spheroid init points have been placed on the current carrier.
        # Unlike SlicingPlane (a fixed two slots), the spheroid capacity is
        # DYNAMIC (``GetNumberOfDistanceSpheroidInitPoints`` — default 0, sized
        # while in Init), and the node still exposes no on-node placed-count, so
        # the Pipeline owns it; reset when the carrier changes (SetDisplayNode).
        self._distance_spheroid_points_placed: int = 0

        # Counter that workflow tests assert idempotency against:
        # advances only on dispatch work, not on short-circuits.
        self._update_count: int = 0

        # Representation slots.  Keys match ADR-0014 §2 names.
        # Populated lazily by ``_ensure_representations()`` once a
        # renderer is available (see ``OnRendererAdded`` / first
        # ``UpdatePipeline``).
        self._representations: dict[str, Any | None] = {
            REPRESENTATION_SLICING_PLANE_INIT: None,
            REPRESENTATION_DISTANCE_SPHEROID_INIT: None,
            REPRESENTATION_BEZIER_PLANNING: None,
            REPRESENTATION_CONFIRMED: None,
        }

        # Whether Representations have been constructed yet — guards
        # ``_ensure_representations`` so it runs exactly once.
        self._representations_initialised = False

        # The Representation that ``UpdatePipeline`` last activated.
        # ``None`` before the first ``UpdatePipeline``.
        self._current_representation_name: str | None = None

        # Exceptions already logged at the C++ boundary, keyed by
        # (method, type, message), so a failure that repeats on every
        # dispatch reaches the log once instead of flooding it.
        self._reported_boundary_errors: set[tuple[str, str, str]] = set()

    def _log_boundary_error(self, where: str) -> None:
        """Log the exception being handled at a C++ boundary, once.

        The VTK/LayerDM boundary methods must not raise, but swallowing
        silently hid real failures: a missing wrapped mapper class left a
        resection plan node with nothing drawn and no trace in the error
        log.  Call only from inside an ``except`` block.
        """
        exc = sys.exc_info()[1]
        key = (where, type(exc).__name__, str(exc))
        if key in self._reported_boundary_errors:
            return
        self._reported_boundary_errors.add(key)
        _LOGGER.exception("LiverBezierSurfacePipeline.%s failed", where)

    # ------------------------------------------------------------------ #
    # LayerDM lifecycle overrides
    # ------------------------------------------------------------------ #

    def SetDisplayNode(self, displayNode: Any) -> None:  # noqa: N802 - VTK verb
        """Attach the display node, derive the data node, wire observers.

        Per ADR-0013 §5 the manager calls this once after creating
        the Pipeline.  Re-entrant: replacing an already-attached
        display node detaches the old observer and re-derives the
        data node.
        """
        # Drop the old observers (if any) before swapping the
        # ref — the Pipeline's identity is stable across the
        # display-node swap.
        if self._display_node is not None:
            self._detach_observer(self._display_node)
        if self._data_node is not None:
            self._detach_observer(self._data_node)

        # Delegate to the base for the ``GetDisplayNode()`` /
        # ``GetDisplayableNode()`` machinery.
        super().SetDisplayNode(displayNode)

        self._display_node = displayNode
        self._data_node = None
        if displayNode is not None:
            # The data node lives on the display node's
            # ``GetDisplayableNode()`` accessor — the conventional
            # MRML back-reference.
            self._data_node = displayNode.GetDisplayableNode()
            self._attach_observer(displayNode)
            if self._data_node is not None:
                self._attach_observer(self._data_node)
                # A stale in-flight phase (a scene saved mid-drag)
                # collapses to its resting origin on adoption -- a drag
                # can never span carrier adoption (ADR-0035).
                _machine.normalize(self._data_node)

        # Invalidate the memoised dispatch key — the next
        # ``UpdatePipeline`` picks up the new node set.
        self._last_update_key = None
        # Force a fresh plan reverse-resolution for the new data node.
        self._last_resection_scan_mtime = None
        # Force a fresh locator re-resolution too (ADR-0025).
        self._last_locator_scan_mtime = None
        # Restart SlicingPlane init-placement for the new carrier (slice 3a).
        self._slicing_plane_points_placed = 0
        # Index of the Init handle currently grabbed by the press/move/
        # release gesture -- None when no drag is in flight.
        self._init_drag_index: int | None = None
        # Index of the Init handle currently hovered (the glow-halo cue)
        # -- None when the cursor is away from every handle.
        self._init_hover_index: int | None = None
        # Restart DistanceSpheroid init-placement for the new carrier (slice 3b).
        self._distance_spheroid_points_placed = 0

    def OnReferenceToDisplayNodeAdded(self, fromNode: Any, role: Any = None) -> None:  # noqa: N802 - VTK verb
        """Adopt the displayable when it links to our display node late.

        The production creation ordering (``CreateDefaultDisplayNodes``) adds
        the display node to the scene -- firing the LayerDM creator and
        ``SetDisplayNode`` -- BEFORE ``SetAndObserveDisplayNodeID`` links it
        to the carrier, so the data node derived as ``None``.  The LayerDM
        manager calls this hook at the exact link moment with ``fromNode`` ==
        the referencing displayable (the carrier); adopt it and re-dispatch.
        Without this the Pipeline stays permanently data-node-less (no
        observers, no dispatch, the default unit patch renders).
        """
        try:
            if self._data_node is None and fromNode is not None and fromNode is not self._display_node:
                self._data_node = fromNode
                self._attach_observer(fromNode)
                self._last_update_key = None
                self._last_resection_scan_mtime = None
                self._last_locator_scan_mtime = None
            self.UpdatePipeline()
        except Exception:  # pragma: no cover - C++ boundary must never raise
            self._log_boundary_error("OnReferenceToDisplayNodeAdded")

    def UpdatePipeline(self) -> None:  # noqa: N802 - VTK verb
        """Dispatch the active Representation by ``(state, initMode)``.

        Idempotent: a second call with no intervening node mutation
        is a no-op observationally — the memoised key short-circuits
        the work.

        Per ADR-0013 §5 this is the entry point the LayerDM manager
        invokes when the display node, data node, or view state
        changes (and on ``ResetDisplay()``).
        """
        try:
            self._reconcile()
        except Exception:  # pragma: no cover - C++ boundary must never raise
            self._log_boundary_error("UpdatePipeline")

    def _reconcile(self) -> None:
        """``UpdatePipeline``'s body — plain attribute access throughout."""
        self._ensure_representations()

        # Late-bind the data node (the production creation ordering):
        # ``CreateDefaultDisplayNodes`` adds the display node to the scene --
        # firing the LayerDM creator and this Pipeline's ``SetDisplayNode`` --
        # BEFORE ``SetAndObserveDisplayNodeID`` links it to the carrier, so
        # ``GetDisplayableNode()`` was None at derivation time.  Re-derive
        # here; adopting also attaches the carrier observer so subsequent
        # control-grid edits re-dispatch.
        if self._data_node is None and self._display_node is not None:
            displayable = self._display_node.GetDisplayableNode()
            if displayable is not None:
                self._data_node = displayable
                self._attach_observer(displayable)
                self._last_update_key = None
                self._last_resection_scan_mtime = None
                self._last_locator_scan_mtime = None

        # Reverse-resolve the orchestrating wrapper when no explicit one was
        # set (ADR-0031).  The LayerDM creator hands the Pipeline only the
        # display node (it matches on vtkMRMLParametricSurfaceDisplayNode), so
        # nothing sets _resection_node in the live render path; discover the
        # vtkMRMLResectionPlanNode whose geometry reference is our data node
        # and adopt it, so the plan's distance-map + margins reach the mapper
        # with no external SetResectionNode caller.  Re-attempted while unset
        # (the plan's geometry ref may be wired after the display node lands).
        # Gate the scan on the scene's MTime so a bare surface with no owning
        # plan does not full-scene-scan every tick (every interaction frame):
        # re-scan only when the scene structure changed since the last scan
        # (which is when a plan could have appeared).
        if self._resection_node is None and self._data_node is not None:
            scene = self._data_node.GetScene()
            scene_mtime = scene.GetMTime() if scene is not None else 0
            if scene_mtime != self._last_resection_scan_mtime:
                self._last_resection_scan_mtime = scene_mtime
                resolved = self._resolve_resection_node()
                if resolved is not None:
                    self.SetResectionNode(resolved)

        # Reverse-resolve the cross-view locator node (ADR-0025) — the scene's
        # single ``vtkMRMLLocatorNode`` — and re-target its observer when it
        # appears / disappears, so its picked-point changes re-dispatch.  Gated
        # on the scene MTime like the plan scan: a picked-point update to an
        # already-resolved locator arrives via its observer + the locator MTime
        # in the key below, not a per-tick class scan.
        if self._data_node is not None:
            scene = self._data_node.GetScene()
            scene_mtime = scene.GetMTime() if scene is not None else 0
            if scene_mtime != self._last_locator_scan_mtime:
                self._last_locator_scan_mtime = scene_mtime
                found = (
                    scene.GetFirstNodeByClass("vtkMRMLLocatorNode")
                    if scene is not None
                    else None
                )
                if found is not self._locator_node:
                    if self._locator_node is not None:
                        self._detach_observer(self._locator_node)
                    self._locator_node = found
                    if found is not None:
                        self._attach_observer(found)

        # Build the dispatch key.  Falls back to ``0`` MTime for nodes
        # whose ``GetMTime`` is unavailable (defensive — stub nodes in
        # tests may not implement it).
        state = _safe_get_state(self._data_node)
        init_mode = _safe_get_init_mode(self._data_node)
        data_mtime = _safe_get_mtime(self._data_node)
        display_mtime = _safe_get_mtime(self._display_node)
        resection_mtime = _safe_get_mtime(self._resection_node)
        locator_mtime = _safe_get_mtime(self._locator_node)

        key = (
            state, init_mode, data_mtime, display_mtime, resection_mtime, locator_mtime,
            self._watch_distance_map(),
        )
        if key == self._last_update_key:
            return  # idempotent short-circuit
        self._last_update_key = key

        active_name = self._select_representation(state, init_mode)
        self._current_representation_name = active_name

        # Entering (or sitting in) Init+SlicingPlane with a target mesh and
        # no points yet: pre-seed the two handles across the target along
        # the camera's right axis (one-shot; cheap no-op afterwards).
        if active_name == REPRESENTATION_SLICING_PLANE_INIT:
            self._auto_seed_slicing_plane(self._camera_right())

        active = self._representations.get(active_name) if active_name else None

        # The v1 COMPOSITE: in Init+SlicingPlane with the candidate ready
        # (release re-fit ran, no plane drag in flight) the BezierPlanning
        # Representation renders ALONGSIDE the init handles + contour --
        # v1's two coordinated widgets.  The candidate surface is the
        # manipulable output of every handle drop; its first grab (on
        # ControlPolygonPipeline) is the Init -> Planning commit.
        composite = None
        if (
            active_name == REPRESENTATION_SLICING_PLANE_INIT
            and _machine.candidate_active(self._data_node)
        ):
            composite = self._representations.get(REPRESENTATION_BEZIER_PLANNING)

        # Only the ACTIVE (+ composite) Representations' actors may sit on
        # the renderer.  All four are constructed against the renderer, so
        # without this the inactive ones linger -- most visibly the
        # SlicingPlaneInit plane + marker spheres surviving the Init ->
        # Planning switch as a stray second surface (ADR-0013 §6:
        # constructed once, reused; but only the dispatched ones render).
        # SetRenderer(None) detaches idempotently; re-attach only when a
        # rep lost its renderer (avoids duplicate AddActor calls).
        renderer = self._safe_get_renderer()
        for rep in self._representations.values():
            if rep is None or rep is active or rep is composite:
                continue
            if rep._renderer is not None:
                rep.SetRenderer(None)
        if active is not None and renderer is not None and active._renderer is not renderer:
            active.SetRenderer(renderer)
        if (
            composite is not None
            and renderer is not None
            and composite._renderer is not renderer
        ):
            composite.SetRenderer(renderer)

        if active is not None:
            # Thread the orchestrating wrapper to Representations that consume
            # its path-specific inputs (the Planning surface reads the
            # distance-map volume + margins off it, ADR-0031).  Only the
            # BezierPlanningRepresentation implements this; others ignore it.
            if hasattr(active, "SetResectionPlanNode"):
                active.SetResectionPlanNode(self._resection_node)
            # Thread the resolved locator node to the consumer seam (ADR-0025);
            # only BezierPlanningRepresentation implements it, others ignore.
            if hasattr(active, "SetLocatorNode"):
                active.SetLocatorNode(self._locator_node)
            active.update(self._display_node, self._data_node)

        if composite is not None:
            if hasattr(composite, "SetResectionPlanNode"):
                composite.SetResectionPlanNode(self._resection_node)
            if hasattr(composite, "SetLocatorNode"):
                composite.SetLocatorNode(self._locator_node)
            composite.update(self._display_node, self._data_node)

        self._update_count += 1

    def OnRendererAdded(self, renderer: Any) -> None:  # noqa: N802 - VTK verb
        """Build Representations once a renderer is attached.

        Per ADR-0013 §5 the renderer is supplied by the manager; the
        Pipeline cannot construct its actor-bearing Representations
        until ``GetRenderer()`` returns a non-None value.
        """
        del renderer  # accessed via self.GetRenderer() inside the helper
        try:
            self._ensure_representations()
            # Re-emit a dispatch so the active Representation re-attaches
            # its actors against the new renderer.
            self._last_update_key = None
            self.UpdatePipeline()
        except Exception:  # pragma: no cover - C++ boundary must never raise
            self._log_boundary_error("OnRendererAdded")

    def OnRendererRemoved(self, renderer: Any) -> None:  # noqa: N802 - VTK verb
        """Tear down Representations when the renderer goes away."""
        del renderer
        try:
            self.cleanup()
        except Exception:  # pragma: no cover - C++ boundary must never raise
            self._log_boundary_error("OnRendererRemoved")

    # ------------------------------------------------------------------ #
    # Public extras (orchestrating-state node + introspection)
    # ------------------------------------------------------------------ #

    def SetResectionNode(self, resectionNode: Any) -> None:  # noqa: N802 - VTK verb
        """Attach the orchestrating-state node (``vtkMRMLResectionPlanNode``).

        Per ADR-0013 §4 the Pipeline's observation set is not limited
        to its own display node — when the displayed concept's
        behaviour depends on a state machine carried by another MRML
        node, the Pipeline observes that node too.
        """
        if self._resection_node is not None:
            self._detach_observer(self._resection_node)
        self._resection_node = resectionNode
        if resectionNode is not None:
            self._attach_observer(resectionNode)
        self._last_update_key = None

    def _resolve_target_model(self) -> Any | None:
        """Return the weakref'd target organ model node (ADR-0014 §1).

        Reads ``GetTargetModelNode()`` off the data node — the canonical
        weak ``target`` reference on ``vtkMRMLBezierSurfaceNode``.  The
        ``TODO(T2-target-mesh-weakref)`` consume sites in the Init
        Representations feed the extractor FROM here, not a hard-coded
        path or a silent ``None`` no-op.
        """
        if self._data_node is None:
            return None
        return self._data_node.GetTargetModelNode()

    def _resolve_resection_node(self) -> Any | None:
        """Reverse-resolve the ``vtkMRMLResectionPlanNode`` wrapper.

        The plan wrapper references the surface carrier via the ``geometry``
        role (ADR-0014 §"Fourth layer"); the Pipeline reverse-walks that to
        adopt the wrapper, so it can thread the plan's distance-map + margins
        (ADR-0031) onto the Representation without an external caller.  Scans
        the scene for the plan whose ``GetGeometryNode()`` is our data node.
        Returns ``None`` when no plan owns this data node (a bare surface — the
        no-distance-map fallback).
        """
        data_node = self._data_node
        if data_node is None:
            return None
        scene = data_node.GetScene()
        if scene is None:
            return None
        plans = scene.GetNodesByClass("vtkMRMLResectionPlanNode")
        if plans is None:
            return None
        plans.InitTraversal()
        item = plans.GetNextItemAsObject()
        while item is not None:
            if item.GetGeometryNode() is data_node:
                return item
            item = plans.GetNextItemAsObject()
        return None

    def _run_ring_extraction(self, target_model: Any | None = None) -> None:
        """Run the discrete ring extraction against ``target_model``.

        Named, test-observable extraction entry point the commit boundary
        routes through (Constraint 3).  Forwards the weakref'd target
        mesh to the active Init Representation's ``run_ring_extraction``
        (the ``TODO(T2-target-mesh-weakref)`` consume site), which owns
        the concrete ``vtkLiver{Plane,Spheroid}RingExtractor`` wiring.

        No-op when no target mesh is reachable — extraction needs a mesh
        to cut (ADR-0014 §1).
        """
        if target_model is None:
            return
        name = self._current_representation_name
        active = self._representations.get(name) if name else None
        runner = getattr(active, "run_ring_extraction", None) if active is not None else None
        if runner is not None:
            runner(target_model)

    def GetResectionNode(self) -> Any | None:
        return self._resection_node

    def GetDataNode(self) -> Any | None:
        return self._data_node

    # ------------------------------------------------------------------ #
    # Interaction — the LayerDM Pipeline seam (ADR-0032; no standalone
    # widget, no custom DisplayableManager).  The manager's interaction
    # logic calls CanProcessInteractionEvent on every pipeline then
    # ProcessInteractionEvent on the winner (SlicerLayerDisplayableManager
    # vtkMRMLLayerDMInteractionLogic).  Control-grid editing is gated on the
    # Planning state (ADR-0019).
    # ------------------------------------------------------------------ #

    #: Pick radius (display pixels) within which a click grabs a control point.
    def CanProcessInteractionEvent(self, eventData: Any):  # noqa: N802 - VTK verb
        """Claim only the Init-handle grab; decline everything else.

        ADR-0033 re-sited the Planning per-point drag onto the control
        polygon's own Pipeline; OUTSIDE ``Init`` this Pipeline still
        declines unconditionally.  IN ``Init`` + ``SlicingPlane`` the two
        auto-seeded handles are drag-editable with the same grammar as
        the control points (the ADR-0033 grab pattern): a LEFT PRESS
        within ``INIT_HANDLE_PICK_RADIUS_PX`` of a handle is claimed with
        the real squared display distance (LayerDM arbitration); while
        grabbed, moves and the ending release are claimed
        unconditionally.  Bare hover moves stay unclaimed -- camera
        interaction is untouched -- but raise the glow halo on the
        handle under the cursor as a side effect of the arbitration
        call (the control-point hover grammar).
        """

        try:
            carrier = self._data_node
            if (
                _safe_get_state(carrier) != STATE_INIT
                or _safe_get_init_mode(carrier) != INIT_MODE_SLICING_PLANE
            ):
                self._init_drag_index = None  # a state flip drops the grab
                self._set_hovered_handle(None)  # ...and the stale halo
                return False, sys.float_info.max
            renderer = self._safe_get_renderer()
            if renderer is None:
                self._init_drag_index = None
                return False, sys.float_info.max

            etype = _event_type(eventData)
            if self._init_drag_index is not None:
                if etype in (
                    vtk.vtkCommand.MouseMoveEvent,
                    vtk.vtkCommand.LeftButtonReleaseEvent,
                ):
                    return True, 0.0
                return False, sys.float_info.max

            if etype == vtk.vtkCommand.MouseMoveEvent:
                # Bare hover: raise the glow halo as a SIDE EFFECT of the
                # arbitration call and decline -- camera moves stay
                # unclaimed (the control-point hover grammar).
                index, distance2 = self._nearest_init_handle_in_display(
                    renderer, eventData
                )
                within = (
                    index is not None
                    and distance2
                    <= INIT_HANDLE_PICK_RADIUS_PX * INIT_HANDLE_PICK_RADIUS_PX
                )
                self._set_hovered_handle(index if within else None)
                return False, sys.float_info.max
            if etype != vtk.vtkCommand.LeftButtonPressEvent:
                return False, sys.float_info.max
            _, distance2 = self._nearest_init_handle_in_display(renderer, eventData)
            if distance2 <= INIT_HANDLE_PICK_RADIUS_PX * INIT_HANDLE_PICK_RADIUS_PX:
                return True, distance2
            return False, sys.float_info.max
        except Exception:  # pragma: no cover - C++ boundary must never raise
            self._log_boundary_error("CanProcessInteractionEvent")
            return False, sys.float_info.max

    def ProcessInteractionEvent(self, eventData: Any) -> bool:  # noqa: N802 - VTK verb
        """Route the interaction by resection state (ADR-0032).

        * ``Init`` + ``SlicingPlane`` — PLACE the next slicing-plane init point
          at the cursor's world position (back-projected onto the focal plane,
          since there is no picked point yet to supply depth).
        * ``Planning`` — no-op here: the per-point edit lives on
          ``ControlPolygonPipeline`` (ADR-0033).

        Returns True iff geometry changed (the interaction logic keeps focus on
        a pipeline that returns True).
        """
        try:
            renderer = self._safe_get_renderer()
            if renderer is None:
                return False
            carrier = self._data_node
            state = _safe_get_state(carrier)

            if state == STATE_INIT and _safe_get_init_mode(carrier) == INIT_MODE_SLICING_PLANE:
                etype = _event_type(eventData)

                # The handle GRAB (press/move/release, the ADR-0033 grammar).
                if self._init_drag_index is not None:
                    if etype == vtk.vtkCommand.MouseMoveEvent:
                        # Back-project at the GRABBED HANDLE's depth (the
                        # control-point drag's model) -- the focal plane
                        # would make the handle jump in depth on grab.
                        world = self._event_world_at_init_point(
                            renderer, eventData, self._init_drag_index
                        )
                        if world is None:
                            return True  # keep the grab alive
                        # ONE Modified per move (the control-point drag's
                        # cost profile): the point write + the plane
                        # re-derivation batch under StartModify, so the
                        # observers -- including the Stage-4 widget's
                        # per-Modified strip render -- fire once, not
                        # three times.
                        was_modifying = carrier.StartModify()
                        try:
                            carrier.SetSlicingPlaneInitPoint(
                                self._init_drag_index,
                                [float(world[0]), float(world[1]), float(world[2])],
                            )
                            self._derive_slicing_plane()
                        finally:
                            carrier.EndModify(was_modifying)
                        return True
                    if etype == vtk.vtkCommand.LeftButtonReleaseEvent:
                        self._init_drag_index = None
                        # The v1 loop: the DROP re-fits the 4x4 grid and
                        # raises the candidate surface (dropping the
                        # handle GENERATES the manipulable candidate).
                        # The machine batches the re-fit + phase write
                        # into ONE Modified (ADR-0035).
                        _machine.request(
                            carrier,
                            _machine.EVENT_PLANE_HANDLE_DROPPED,
                            refit=self._refit_grid_from_plane,
                        )
                        self._set_grabbed_handle(None)
                        self._set_hovered_handle(None)
                        return False
                    return False
                if etype == vtk.vtkCommand.LeftButtonPressEvent:
                    index, distance2 = self._nearest_init_handle_in_display(
                        renderer, eventData
                    )
                    if (
                        index is not None
                        and distance2
                        <= INIT_HANDLE_PICK_RADIUS_PX * INIT_HANDLE_PICK_RADIUS_PX
                        and self._slicing_plane_points_placed >= 2
                    ):
                        self._init_drag_index = index
                        # The candidate surface hides for the whole drag
                        # (v1: adjusting the plane shows contour only).
                        _machine.request(
                            carrier, _machine.EVENT_PLANE_HANDLE_GRABBED
                        )
                        self._set_grabbed_handle(index)
                        # The halo jumps to (and rides with) the grabbed
                        # handle for the whole drag.
                        self._set_hovered_handle(index)
                        return True

                # Legacy fill-placement (the no-auto-seed fallback: no target
                # model, so both slots are still empty).
                world = self._event_world_on_focal_plane(renderer, eventData)
                if world is None:
                    return False
                return self._place_slicing_plane_init_point(world) is not None

            if state == STATE_INIT and _safe_get_init_mode(carrier) == INIT_MODE_DISTANCE_SPHEROID:
                world = self._event_world_on_focal_plane(renderer, eventData)
                if world is None:
                    return False
                return self._place_distance_spheroid_init_point(world) is not None

            # The Planning per-point drag lives on ControlPolygonPipeline
            # (ADR-0033); this Pipeline handles only the Init placements above.
            return False
        except Exception:  # pragma: no cover - C++ boundary must never raise
            self._log_boundary_error("ProcessInteractionEvent")
            return False

    def _place_slicing_plane_init_point(self, world: Any) -> int | None:
        """Place the next slicing-plane init point at RAS ``world``.

        The GL-free Init-placement kernel (ADR-0032 slice 3a): when the carrier
        is in ``Init`` + ``SlicingPlane`` mode and fewer than the fixed two
        slicing-plane init points have been placed, writes the next point (slot
        0 then 1) via ``SetSlicingPlaneInitPoint`` and returns its index.  Fill
        order (not nearest-selection — that is the Planning edit path).  A
        no-op returning ``None`` when: no carrier, not ``Init`` state, not
        ``SlicingPlane`` mode, or both slots already placed (the array is full
        — the next step is ``commit()`` to fit the surface, ADR-0019).
        """
        carrier = self._data_node
        if carrier is None:
            return None
        if _safe_get_state(carrier) != STATE_INIT:
            return None
        if _safe_get_init_mode(carrier) != INIT_MODE_SLICING_PLANE:
            return None
        if self._slicing_plane_points_placed >= 2:
            return None
        index = self._slicing_plane_points_placed
        # Claim the slot BEFORE the node write: SetSlicingPlaneInitPoint
        # fires Modified synchronously, and the observer-driven reconcile
        # re-enters _auto_seed_slicing_plane, whose node-side adoption
        # would otherwise double-count the point we are mid-placing.
        self._slicing_plane_points_placed += 1
        placed = carrier.SetSlicingPlaneInitPoint(
            index, [float(world[0]), float(world[1]), float(world[2])]
        )
        if placed is False:  # the node's Init-only guard rejected it
            self._slicing_plane_points_placed -= 1
            return None
        # Both points down -> the plane is now defined; derive it (and
        # re-derive on every subsequent placement-kernel call, the drag
        # path's re-entry).
        if self._slicing_plane_points_placed >= 2:
            self._derive_slicing_plane()
        return index

    def _derive_slicing_plane(self) -> bool:
        """Write the carrier's slicing plane from its two init points.

        v1 parity (the NorMIT-Plan bisector): ``origin = midpoint(p1, p2)``,
        ``normal = unit(p2 - p1)`` — the perpendicular-bisector plane of the
        two handles.  The camera does NOT enter the plane math; it only
        orients the auto-seeded initial placement.  A no-op returning
        ``False`` when fewer than two points are placed or the points are
        coincident (a degenerate normal must not overwrite the stored
        plane).
        """
        carrier = self._data_node
        if carrier is None or self._slicing_plane_points_placed < 2:
            return False
        p1 = carrier.GetSlicingPlaneInitPoint(0)
        p2 = carrier.GetSlicingPlaneInitPoint(1)
        if p1 is None or p2 is None:
            return False
        delta = [float(p2[i]) - float(p1[i]) for i in range(3)]
        length = (delta[0] ** 2 + delta[1] ** 2 + delta[2] ** 2) ** 0.5
        if length <= 0.0:
            return False
        carrier.SetSlicingPlaneOrigin(
            (float(p1[0]) + float(p2[0])) / 2.0,
            (float(p1[1]) + float(p2[1])) / 2.0,
            (float(p1[2]) + float(p2[2])) / 2.0,
        )
        carrier.SetSlicingPlaneNormal(
            delta[0] / length, delta[1] / length, delta[2] / length
        )
        return True

    def _nearest_init_handle_in_display(self, renderer: Any, eventData: Any):
        """``(index, distance2)`` of the Init handle nearest the event pixel."""

        carrier = self._data_node
        if carrier is None:
            return None, sys.float_info.max
        ex, ey = eventData.GetDisplayPosition()
        best_index = None
        best_d2 = sys.float_info.max
        for index in range(2):
            point = carrier.GetSlicingPlaneInitPoint(index)
            if point is None:
                continue
            renderer.SetWorldPoint(point[0], point[1], point[2], 1.0)
            renderer.WorldToDisplay()
            dx, dy, _dz = renderer.GetDisplayPoint()
            d2 = (dx - ex) ** 2 + (dy - ey) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best_index = index
        return best_index, best_d2

    def _event_world_at_init_point(self, renderer: Any, eventData: Any, index: int):
        """Back-project the event pixel onto init handle ``index``'s depth.

        Mirrors the control-point drag's depth model: the grabbed handle
        keeps its own depth instead of jumping to the camera focal plane.
        The try/except is FLOW: a move that fails to resolve returns
        ``None`` so the caller keeps the grab alive.
        """
        carrier = self._data_node
        if carrier is None:
            return None
        try:
            point = carrier.GetSlicingPlaneInitPoint(index)
            ex, ey = eventData.GetDisplayPosition()
            renderer.SetWorldPoint(point[0], point[1], point[2], 1.0)
            renderer.WorldToDisplay()
            _dx, _dy, dz = renderer.GetDisplayPoint()
            renderer.SetDisplayPoint(float(ex), float(ey), dz)
            renderer.DisplayToWorld()
            wx, wy, wz, ww = renderer.GetWorldPoint()
        except Exception:  # pragma: no cover - defensive
            return None
        if ww == 0.0:
            return None
        return (wx / ww, wy / ww, wz / ww)

    def _auto_seed_slicing_plane(self, view_right: Any | None = None) -> bool:
        """Pre-seed the two Init handles across the target's bounds.

        v1 parity, camera-aware: v1 pre-seeded the two points across the
        liver bounds (there is no click-to-place; the surgeon DRAGS the
        pre-placed handles).  The seed axis is the CAMERA's right vector
        when available -- the initial bisector plane then cuts vertically
        through the surgeon's view and the handles sit left/right on
        screen -- falling back to the world x axis (v1's default) when no
        camera is available (headless).  One-shot: a no-op once any point
        has been placed, when not in Init+SlicingPlane, or without a
        target mesh (ADR-0014 §1) to span.
        """
        carrier = self._data_node
        if carrier is None:
            return False
        if _safe_get_state(carrier) != STATE_INIT:
            return False
        if _safe_get_init_mode(carrier) != INIT_MODE_SLICING_PLANE:
            return False
        if self._auto_seeding or self._slicing_plane_points_placed > 0:
            return False
        # Node-side evidence beats the pipeline-local counter: a LOADED
        # Init carrier already carries its (persisted) handle positions,
        # and re-seeding on adoption would clobber the surgeon's
        # adjustments while the phase + grid survive.  Unplaced slots
        # read as the zero vector, so a non-zero point means placed --
        # adopt PER SLOT (a half-placed fill sequence must keep filling,
        # not read as complete) and never re-seed over any of them.
        p0 = tuple(carrier.GetSlicingPlaneInitPoint(0))
        p1 = tuple(carrier.GetSlicingPlaneInitPoint(1))
        placed_on_node = sum(
            1 for point in (p0, p1) if any(abs(v) > 0.0 for v in point)
        )
        if placed_on_node:
            self._slicing_plane_points_placed = max(
                self._slicing_plane_points_placed, placed_on_node
            )
            return False
        target = self._resolve_target_model()
        polydata = target.GetPolyData() if target is not None else None
        if polydata is None or polydata.GetNumberOfPoints() == 0:
            return False

        direction = [1.0, 0.0, 0.0]
        if view_right is not None:
            length = (
                float(view_right[0]) ** 2
                + float(view_right[1]) ** 2
                + float(view_right[2]) ** 2
            ) ** 0.5
            if length > 0.0:
                direction = [float(view_right[i]) / length for i in range(3)]

        bounds = polydata.GetBounds()
        centre = [
            (bounds[0] + bounds[1]) / 2.0,
            (bounds[2] + bounds[3]) / 2.0,
            (bounds[4] + bounds[5]) / 2.0,
        ]
        # Half-extent of the bounds box projected onto the seed axis.
        half = (
            abs(direction[0]) * (bounds[1] - bounds[0])
            + abs(direction[1]) * (bounds[3] - bounds[2])
            + abs(direction[2]) * (bounds[5] - bounds[4])
        ) / 2.0
        if half <= 0.0:
            return False

        self._auto_seeding = True
        try:
            for index, sign in ((0, -1.0), (1, 1.0)):
                self._place_slicing_plane_init_point(
                    [centre[i] + sign * half * direction[i] for i in range(3)]
                )
        finally:
            self._auto_seeding = False
        return self._slicing_plane_points_placed >= 2

    def _camera_right(self) -> Any | None:
        """The active camera's RIGHT vector (viewUp x viewPlaneNormal).

        ``None`` when no renderer/camera is realized (headless) -- the
        auto-seed then falls back to the world x axis (v1 parity).  The
        cross product mirrors the v1 placement heuristic's cross_view.
        """
        try:
            renderer = self._safe_get_renderer()
            if renderer is None:
                return None
            camera = renderer.GetActiveCamera()
            if camera is None:
                return None
            up = camera.GetViewUp()
            normal = camera.GetViewPlaneNormal()
            return (
                up[1] * normal[2] - up[2] * normal[1],
                up[2] * normal[0] - up[0] * normal[2],
                up[0] * normal[1] - up[1] * normal[0],
            )
        except Exception:  # pragma: no cover - camera probing must not raise
            return None

    def _set_grabbed_handle(self, index: int | None) -> None:
        """Colour the grabbed Init handle (the control-point grab cue).

        Requests a render itself: the grab green must appear ON THE
        CLICK.  The press changes no node geometry (the digest-gated
        observer render stays silent) and the handle is already hovered
        on approach (the hover setter's change gate stays silent too) --
        without this request the recolor only showed at the first drag
        move's plane-digest render.
        """
        name = self._current_representation_name
        active = self._representations.get(name) if name else None
        setter = getattr(active, "SetGrabbedHandle", None)
        if setter is not None:
            setter(index)
            self.RequestRender()

    def _set_hovered_handle(self, index: int | None) -> None:
        """Raise/clear the glow halo on an Init handle (the control-point
        hover cue).

        Idempotent per hover change; a real change repaints via
        ``RequestRender`` — hover is Pipeline-local state, not on the
        node, so the digest-gated observer render never covers it.
        """
        if index == self._init_hover_index:
            return
        self._init_hover_index = index
        name = self._current_representation_name
        active = self._representations.get(name) if name else None
        setter = getattr(active, "SetHoveredHandle", None)
        if setter is not None:
            setter(index)
            self.RequestRender()

    def _refit_grid_from_plane(self) -> bool:
        """Re-fit the 4x4 grid from the current plane/liver cut (v1 loop).

        Runs the discrete ring extraction against the weakref'd target
        mesh and seeds the control grid from the ring's PCA rectangle --
        v1's ``UpdateBezierWidgetOnInitialization`` (NorMIT-Plan): the
        rectangle spans 4*sqrt(eigenvalue) along the two dominant
        in-plane eigenvectors, centred on the ring's centre of mass, and
        a 4x4 lattice over it becomes the control grid.  A graceful
        ``False`` when there is nothing to fit (no target / no ring).
        """
        carrier = self._data_node
        if carrier is None or _safe_get_state(carrier) != STATE_INIT:
            return False
        if _safe_get_init_mode(carrier) != INIT_MODE_SLICING_PLANE:
            return False
        target = self._resolve_target_model()
        if target is None:
            return False
        self._run_ring_extraction(target)
        name = self._current_representation_name
        active = self._representations.get(name) if name else None
        ring = (
            getattr(active, "GetRingPolyData", lambda: None)()
            if active is not None
            else None
        )
        if ring is None or ring.GetNumberOfPoints() < 3:
            return False
        return self._seed_grid_from_ring(ring)

    def _seed_grid_from_ring(self, ring: Any) -> bool:
        """Seed the carrier's 4x4 grid from a ring's PCA rectangle."""
        import numpy as np

        carrier = self._data_node
        if carrier is None:
            return False
        count = ring.GetNumberOfPoints()
        if count < 3:
            return False
        points = np.array([ring.GetPoint(i) for i in range(count)])
        centre = points.mean(axis=0)
        eigenvalues, eigenvectors = np.linalg.eigh(np.cov((points - centre).T))
        # Ascending order: the two DOMINANT axes are the in-plane pair.
        axis_u = eigenvectors[:, 2]
        axis_v = eigenvectors[:, 1]
        length_u = 4.0 * float(np.sqrt(max(float(eigenvalues[2]), 0.0)))
        length_v = 4.0 * float(np.sqrt(max(float(eigenvalues[1]), 0.0)))
        if length_u <= 0.0 or length_v <= 0.0:
            return False
        corner = centre - axis_u * (length_u / 2.0) - axis_v * (length_v / 2.0)

        # ONE Modified for the 16 writes (the drag-latency lesson).
        was_modifying = carrier.StartModify()
        try:
            for row in range(4):
                for col in range(4):
                    point = (
                        corner
                        + axis_u * (length_u * col / 3.0)
                        + axis_v * (length_v * row / 3.0)
                    )
                    carrier.SetControlPoint(
                        row, col, float(point[0]), float(point[1]), float(point[2])
                    )
        finally:
            carrier.EndModify(was_modifying)
        return True

    def _place_distance_spheroid_init_point(self, world: Any) -> int | None:
        """Place the next distance-spheroid init point at RAS ``world``.

        The GL-free Init-placement kernel (ADR-0032 slice 3b): when the carrier
        is in ``Init`` + ``DistanceSpheroid`` mode and fewer than the carrier's
        DYNAMIC capacity (``GetNumberOfDistanceSpheroidInitPoints``, sized while
        in Init) have been placed, writes the next point via
        ``SetDistanceSpheroidInitPoint`` and returns its index.  Fill order (not
        nearest-selection — that is the Planning edit path).  A no-op returning
        ``None`` when: no carrier, not ``Init`` state, not ``DistanceSpheroid``
        mode, capacity unset/zero, or all points already placed (the next step
        is ``commit()`` to fit the surface, ADR-0019).
        """
        carrier = self._data_node
        if carrier is None:
            return None
        if _safe_get_state(carrier) != STATE_INIT:
            return None
        if _safe_get_init_mode(carrier) != INIT_MODE_DISTANCE_SPHEROID:
            return None
        capacity = int(carrier.GetNumberOfDistanceSpheroidInitPoints())
        if self._distance_spheroid_points_placed >= capacity:
            return None
        index = self._distance_spheroid_points_placed
        placed = carrier.SetDistanceSpheroidInitPoint(
            index, [float(world[0]), float(world[1]), float(world[2])]
        )
        if placed is False:  # the node's Init-only guard rejected it
            return None
        self._distance_spheroid_points_placed += 1
        return index

    def _event_world_on_focal_plane(self, renderer: Any, eventData: Any):
        """Back-project the cursor's display position onto the camera focal
        plane, returning RAS ``(x, y, z)``.

        Used to place init points, which have no existing picked point to
        supply a depth; the focal plane is the conventional placement depth.
        ``None`` on failure.
        """
        try:
            ex, ey = eventData.GetDisplayPosition()
            camera = renderer.GetActiveCamera()
            fp = camera.GetFocalPoint()
            renderer.SetWorldPoint(fp[0], fp[1], fp[2], 1.0)
            renderer.WorldToDisplay()
            _fx, _fy, fz = renderer.GetDisplayPoint()
            renderer.SetDisplayPoint(float(ex), float(ey), fz)
            renderer.DisplayToWorld()
            wx, wy, wz, ww = renderer.GetWorldPoint()
        except Exception:  # pragma: no cover - defensive
            return None
        if ww == 0.0:
            return None
        return (wx / ww, wy / ww, wz / ww)

    def GetRepresentation(self, name: str) -> Any | None:
        """Return the Representation registered under ``name`` (or None)."""
        return self._representations.get(name)

    def GetCurrentRepresentationName(self) -> str | None:
        """Name of the Representation activated by the last
        ``UpdatePipeline()`` — or ``None`` if it has not run yet."""
        return self._current_representation_name

    def GetUpdateCount(self) -> int:
        """Total number of ``UpdatePipeline()`` calls that did real
        work (short-circuits do not count).  Tests use this to
        assert idempotency."""
        return self._update_count

    def cleanup(self) -> None:
        """Detach observers and tear down Representations.

        Safe to call multiple times.  Per ADR-0013 §5, normally
        invoked from ``OnRendererRemoved`` when the display node
        leaves the scene.
        """
        for node in list(self._observed_node_refs):
            self._detach_observer(node)
        self._observer_tags.clear()
        self._observed_node_refs.clear()

        for rep in self._representations.values():
            if rep is not None:
                try:
                    rep.cleanup()
                except Exception:  # pragma: no cover - defensive
                    pass

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #

    def _ensure_representations(self) -> None:
        """Build Representations once, on first dispatch.

        Lazy construction lets the Pipeline survive the LayerDM
        lifecycle ordering (``SetDisplayNode`` may fire before
        ``OnRendererAdded``).  Per ADR-0013 §6, Representations are
        constructed once and reused across state transitions.
        """
        if self._representations_initialised:
            return

        renderer = self._safe_get_renderer()

        # Local imports to avoid a circular import when the
        # Representations package grows.  Two import paths supported:
        #
        # * Package-relative — used when this module is imported as
        #   ``LiverResectionsLib.LiverBezierSurfacePipeline`` from a
        #   Slicer-installed loadable module.
        # * Top-level — used when the directory containing this file
        #   has been prepended to ``sys.path`` directly (the
        #   convention adopted by the unit-layer tests under
        #   ``Testing/Python/unit/``).
        try:  # pragma: no cover - exercised once per import path
            from .Representations.BezierPlanningRepresentation import (
                BezierPlanningRepresentation,
            )
            from .Representations.ConfirmedRepresentation import (
                ConfirmedRepresentation,
            )
            from .Representations.DistanceSpheroidInitRepresentation import (
                DistanceSpheroidInitRepresentation,
            )
            from .Representations.SlicingPlaneInitRepresentation import (
                SlicingPlaneInitRepresentation,
            )
        except ImportError:
            from Representations.BezierPlanningRepresentation import (  # type: ignore[no-redef]
                BezierPlanningRepresentation,
            )
            from Representations.ConfirmedRepresentation import (  # type: ignore[no-redef]
                ConfirmedRepresentation,
            )
            from Representations.DistanceSpheroidInitRepresentation import (  # type: ignore[no-redef]
                DistanceSpheroidInitRepresentation,
            )
            from Representations.SlicingPlaneInitRepresentation import (  # type: ignore[no-redef]
                SlicingPlaneInitRepresentation,
            )

        self._representations[REPRESENTATION_BEZIER_PLANNING] = (
            BezierPlanningRepresentation(renderer=renderer)
        )
        self._representations[REPRESENTATION_SLICING_PLANE_INIT] = (
            SlicingPlaneInitRepresentation(renderer=renderer)
        )
        self._representations[REPRESENTATION_DISTANCE_SPHEROID_INIT] = (
            DistanceSpheroidInitRepresentation(renderer=renderer)
        )
        self._representations[REPRESENTATION_CONFIRMED] = (
            ConfirmedRepresentation(renderer=renderer)
        )

        self._representations_initialised = True

    def _safe_get_renderer(self) -> Any | None:
        """Return ``self.GetRenderer()`` (``None`` until the manager
        attaches a renderer).

        Kept as a named seam: interaction tests monkeypatch it to stand
        in a live renderer without a GL context.
        """
        return self.GetRenderer()

    def _select_representation(
        self, state: int | None, init_mode: int | None
    ) -> str | None:
        """Map ``(state, initMode)`` → Representation key per ADR-0014 §2
        and ADR-0019 §"Pipeline dispatch".

        Returns ``None`` when no Representation matches (e.g. an
        unrecognised state value).
        """
        if state == STATE_CONFIRMED:
            return REPRESENTATION_CONFIRMED
        if state == STATE_PLANNING:
            return REPRESENTATION_BEZIER_PLANNING
        if state == STATE_INIT:
            if init_mode == INIT_MODE_SLICING_PLANE:
                return REPRESENTATION_SLICING_PLANE_INIT
            if init_mode == INIT_MODE_DISTANCE_SPHEROID:
                return REPRESENTATION_DISTANCE_SPHEROID_INIT
        return None

    def _watch_distance_map(self) -> tuple | None:
        """Observe the plan's distance-map volume; return the state of its map.

        Stage 2 computes a new map into the same volume node, which leaves the
        plan unmodified.
        """
        getter = getattr(self._resection_node, "GetDistanceMapVolumeNode", None)
        volume = getter() if getter is not None else None
        if volume is not self._distance_map_volume:
            self._detach_observer(self._distance_map_volume)
            self._distance_map_volume = volume
        if volume is not None and volume not in self._observed_node_refs:
            self._attach_observer(volume)
        return distance_map_state(volume)

    def _attach_observer(self, node: Any) -> None:
        """Add a ``vtkCommand::ModifiedEvent`` observer to ``node``.

        Routes the callback into ``UpdatePipeline()``.  Stores the
        observer tag so ``cleanup()`` / ``_detach_observer`` can
        detach precisely.
        """
        if node is None or not hasattr(node, "AddObserver"):
            return

        tag = node.AddObserver("ModifiedEvent", self._on_node_modified)
        self._observer_tags.setdefault(id(node), []).append(tag)
        image_event = getattr(node, "ImageDataModifiedEvent", None)
        if image_event is not None:  # a distance-map volume
            self._observer_tags[id(node)].append(
                node.AddObserver(image_event, self._on_node_modified)
            )
        if node not in self._observed_node_refs:
            self._observed_node_refs.append(node)

    def _detach_observer(self, node: Any) -> None:
        if node is None:
            return
        tags = self._observer_tags.pop(id(node), [])
        for tag in tags:
            try:
                node.RemoveObserver(tag)
            except Exception:  # pragma: no cover - defensive
                pass
        try:
            self._observed_node_refs.remove(node)
        except ValueError:
            pass

    def _on_node_modified(self, caller: Any, event: str) -> None:
        """VTK observer callback — re-runs ``UpdatePipeline()`` + repaints.

        Signature matches what VTK passes ``AddObserver`` callbacks:
        ``(caller, event_name_or_id)``.  Both arguments are unused —
        ``UpdatePipeline()`` re-reads node state directly.

        Requests a render when the VISIBLE dispatch inputs — the
        ``(state, initMode)`` tuple, the control-point geometry digest, and
        the locator's picked world position (the ``uLocatorPosition`` marker
        uniform, ADR-0025 §Rendering) — actually changed (the
        ResectogramPipeline pattern): without the request, a Planning drag
        mutates the surface polydata (and a resectogram pick moves the
        marker) while the 3D view stays frozen until an unrelated render
        (e.g. a camera orbit) repaints it.  Gating on positions rather than
        ``GetMTime`` keeps a render-induced ``Modified`` at fixed geometry
        from re-requesting — the render feedback-loop guard.
        """
        del caller, event  # observers route uniformly into UpdatePipeline()
        try:
            self.UpdatePipeline()

            render_key = (
                _safe_get_state(self._data_node),
                _safe_get_init_mode(self._data_node),
                _control_points_digest(self._data_node),
                # The Init handle drag mutates the slicing-plane fields,
                # not the control grid -- without them here the contour
                # never repainted DURING a drag (only the release re-fit,
                # which changes the grid, triggered a render).
                _slicing_plane_digest(self._data_node),
                # A phase flip (candidate raised/hidden) must repaint even
                # when no LOCAL gesture requested a render -- a failed
                # re-fit, undo/redo, or another view's request (ADR-0035).
                _machine.phase_token(self._data_node),
                _safe_get_picked_position(self._locator_node),
                _safe_get_locator_visibility(self._locator_node),
                # Margin scalars + band style are visible dispatch inputs
                # too: a spinbox edit re-threads the mapper uniforms via the
                # MTime-keyed reconcile above, but without these VALUE
                # components the view stayed stale until an unrelated
                # repaint (a camera orbit).  Values, never MTimes -- same
                # feedback-loop guard as every other component.
                _safe_get_plan_margins(self._resection_node),
                _safe_get_band_style(self._display_node),
                distance_map_state(self._distance_map_volume),
            )
            if render_key == self._last_render_key:
                return
            self._last_render_key = render_key

            self.RequestRender()
        except Exception:  # pragma: no cover - C++ boundary must never raise
            self._log_boundary_error("_on_node_modified")


# --------------------------------------------------------------------------- #
# Safe accessors — a ``None`` NODE is a real state (mid-teardown, not yet
# linked); the accessors themselves are always-present carrier / locator API
# and are called directly.
# --------------------------------------------------------------------------- #


def _event_type(eventData: Any) -> int:  # noqa: N803 - VTK arg name
    """The VTK event-type id off ``eventData`` (never-raise callers only)."""
    return int(eventData.GetType())


def _safe_get_state(node: Any) -> int | None:
    """``GetState()`` as an int; ``None`` when no node is attached."""
    if node is None:
        return None
    return int(node.GetState())


def _safe_get_init_mode(node: Any) -> int | None:
    """``GetInitMode()`` as an int; ``None`` when no node is attached."""
    if node is None:
        return None
    return int(node.GetInitMode())


def _safe_get_mtime(node: Any) -> int:
    """``GetMTime()`` as an int; 0 when no node is attached."""
    if node is None:
        return 0
    return int(node.GetMTime())


def _safe_get_plan_margins(node: Any) -> tuple | None:
    """The plan wrapper's ``(SafetyMargin, RiskMargin)``; None sans node.

    A render-key VALUE component: a margin edit changes it (one coalesced
    repaint), render-induced ``Modified`` churn does not.
    """
    if node is None:
        return None
    try:
        return (float(node.GetSafetyMargin()), float(node.GetRiskMargin()))
    except Exception:  # pragma: no cover - defensive (stub plans)
        return None


def _safe_get_band_style(node: Any) -> tuple | None:
    """The display node's ``(marginRGB, uncertaintyRGB, interpolated)``.

    ``None`` sans node; a render-key VALUE component like the margins.
    """
    if node is None:
        return None
    try:
        return (
            tuple(float(c) for c in node.GetResectionMarginColor()),
            tuple(float(c) for c in node.GetUncertaintyMarginColor()),
            bool(node.GetInterpolatedMargins()),
        )
    except Exception:  # pragma: no cover - defensive (stub displays)
        return None


def _safe_get_locator_visibility(node: Any) -> bool | None:
    """The locator display's Visibility (the marker switch); None sans node."""
    if node is None:
        return None
    display = node.GetDisplayNode()
    if display is None:
        return None
    return bool(display.GetVisibility())


def _safe_get_picked_position(node: Any) -> tuple | None:
    """The locator's ``PickedPositionWorld`` as a tuple; ``None`` sans node.

    Part of the render-request gate: a pick CHANGE repaints the marker, a
    render-churned ``Modified`` at an unchanged pick does not.
    """
    if node is None:
        return None
    return tuple(float(v) for v in node.GetPickedPositionWorld())


def _slicing_plane_digest(node: Any) -> tuple:
    """Digest of the slicing-plane fields (the Init drag's render gate)."""
    if node is None:
        return ()
    try:
        p0 = tuple(node.GetSlicingPlaneInitPoint(0))
        p1 = tuple(node.GetSlicingPlaneInitPoint(1))
        origin = tuple(node.GetSlicingPlaneOrigin())
        normal = tuple(node.GetSlicingPlaneNormal())
    except Exception:  # stub nodes without the plane fields
        return ()
    return (p0, p1, origin, normal)


def _control_points_digest(node: Any) -> tuple:
    """Digest of the carrier's control-point positions (render-request gate).

    Mirrors the ResectogramPipeline's memo digest: a control-point edit
    changes the digest, a render-induced ``Modified`` at fixed geometry does
    not — the discrimination that keeps drags repainting live while blocking
    a render feedback loop.  Empty tuple when no carrier is attached.
    """
    if node is None:
        return ()
    grid = node.GetControlGridVector()
    usable = len(grid) - (len(grid) % 3)
    return tuple(
        (grid[base], grid[base + 1], grid[base + 2])
        for base in range(0, usable, 3)
    )


# --------------------------------------------------------------------------- #
# Pipeline-creator registration — ADR-0013 §5 call 3
# --------------------------------------------------------------------------- #


_REGISTERED = False


def _is_resectogram_view(viewNode: Any) -> bool:  # noqa: N803 - VTK arg name
    """Whether ``viewNode`` is the dedicated resectogram singleton view.

    That view is owned solely by the ``ResectogramPipeline`` (the
    flattened strip + locator click seam, ADR-0023 §Stage-4); the
    surface-family creators must decline it, or the deformable 3D
    surface pipeline is instantiated INSIDE the flattened 2D strip.
    Recognised by the MRML ``SingletonTag`` the view manager mints the
    view with; defensively False for anything lacking the accessor.
    """
    tag_getter = getattr(viewNode, "GetSingletonTag", None)
    if tag_getter is None:
        return False
    try:
        from .ResectogramViewManager import RESECTOGRAM_VIEW_SINGLETON_TAG
    except ImportError:  # pragma: no cover - top-level import path
        from ResectogramViewManager import (  # type: ignore[no-redef]
            RESECTOGRAM_VIEW_SINGLETON_TAG,
        )
    try:
        return tag_getter() == RESECTOGRAM_VIEW_SINGLETON_TAG
    except Exception:  # pragma: no cover - defensive
        return False


def registerPipelineCreator() -> None:
    """Register the ``LiverBezierSurfacePipeline`` creator with LayerDM.

    Idempotent via the module-level ``_REGISTERED`` flag.  The
    upstream ``vtkMRMLLayerDMPipelineFactory::ContainsPipelineCreator``
    compares creators by smart-pointer identity, and every call to
    this function constructs a *fresh*
    ``vtkMRMLLayerDMPipelineScriptedCreator``; without a guard, a
    second ``setup()`` invocation (module reload, Slicer restart in
    embedded contexts) would append a duplicate creator.  The flag
    keeps the public contract — "safe to call from
    ``qSlicerLiverResectionsModule::setup()`` on every module load" —
    intact at the Python layer.

    The creator returns a fresh ``LiverBezierSurfacePipeline``
    instance only when the (viewNode, node) pair matches
    ``(vtkMRMLViewNode, vtkMRMLParametricSurfaceDisplayNode)``.  Other
    combinations short-circuit to ``None`` so subsequent registered
    creators get a chance to handle them.
    """
    global _REGISTERED
    if _REGISTERED:
        return

    # Imports deferred so this module remains importable in plain
    # Python (tests use ``pytest.importorskip("LayerDMLib")`` already;
    # the additional ``slicer``-prefixed symbols below are only
    # reachable inside a Slicer process).
    from slicer import (  # type: ignore[import-not-found]
        vtkMRMLParametricSurfaceDisplayNode,
        vtkMRMLLayerDMPipelineFactory,
        vtkMRMLLayerDMPipelineScriptedCreator,
        vtkMRMLViewNode,
    )

    def tryCreate(viewNode, node):
        # 3D-only gating per the Path-B scoping in T2 (slice-view
        # rendering of vtkMRMLBezierSurfaceNode is deferred — the
        # Bezier surface intersected with a slice plane is a contour,
        # not a surface; that representation lives on its own task
        # (T2.6-DM-2D follow-up, paired with T2.3 slice-aware widget
        # work).  ``vtkMRMLLayerDisplayableManager::RegisterInDefaultViews``
        # registers in both 3D and slice factories, so this creator is
        # invoked for slice-view nodes too — we short-circuit to None
        # there so other registered creators (or no creator at all)
        # handle the slice path.
        if not isinstance(viewNode, vtkMRMLViewNode):
            return None
        # The resectogram singleton view is the ResectogramPipeline's
        # alone (ADR-0023 §Stage-4) — decline it so the deformable 3D
        # surface never renders inside the flattened strip.
        if _is_resectogram_view(viewNode):
            return None
        if not isinstance(node, vtkMRMLParametricSurfaceDisplayNode):
            return None
        return LiverBezierSurfacePipeline()

    creator = vtkMRMLLayerDMPipelineScriptedCreator()
    creator.SetPythonCallback(tryCreate)
    vtkMRMLLayerDMPipelineFactory.GetInstance().AddPipelineCreator(creator)
    _REGISTERED = True

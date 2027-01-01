# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital.  All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.
"""LayerDM Pipeline for the resectogram concept.

The resectogram is the flattened 2D image of the Bezier ``(u, v)``
parameter domain (`ADR-0025`_ §Context).  Per `ADR-0013`_ §1 there is
exactly ONE Pipeline per display-node TYPE: the 3D Bezier-surface
Pipeline already owns ``vtkMRMLParametricSurfaceDisplayNode``, so the
resectogram gets its own dedicated ``vtkMRMLResectogramDisplayNode``
and the ``ResectogramPipeline`` is keyed on THAT type.  Keying a second
Pipeline on the shared parametric-surface display node would violate
§1; the dedicated display node is the maintainer's resolution of that
fork.

This Pipeline is the v2.0 LayerDM-bound home of the resectogram render
path that the v1 monolith ``vtkSlicerBezierSurfaceRepresentation3D``
currently drives.  It composes two Representations (`ADR-0013`_ §6):

* ``FlattenedSurfaceRepresentation`` — the flattened-quad source, the
  2D resection mapper + actor, the private overlay camera, the
  distance-map texture binding, and the anisotropic ``MatRatio``
  scaling routed through the ``vtkLiverResectogramAspectRatio`` /
  ``vtkLiverResectogramPixelMapping`` Algorithm helpers (`ADR-0015`_
  §1) — no re-derivation of the v1 math.
* ``VascularContourRepresentation`` — the distance- and
  slicing-contour overlays the surgeon reads vessel proximity from.

Unlike the Bezier Pipeline there is no ``(state, initMode)`` dispatch:
the resectogram is a single composite render path.  ``UpdatePipeline()``
forwards the current display + data nodes to BOTH Representations and
short-circuits when nothing has changed (`ADR-0013`_ §3 idempotency
contract).

Pipeline base class
-------------------
`ADR-0013`_ §5 names ``vtkMRMLLayerDMScriptedPipeline`` (imported as
``from LayerDMLib import vtkMRMLLayerDMScriptedPipeline``) as the
canonical base.  This module ``pytest.importorskip("LayerDMLib")`` at
import time — it executes only inside a Slicer process where LayerDMLib
is importable (the launched-harness path, gated on issue #460 for CI).

Lifecycle (LayerDM-managed)
---------------------------
Mirrors the Bezier Pipeline lifecycle (`ADR-0013`_ §5): no-arg
``__init__``; ``SetViewNode`` / ``SetDisplayNode`` assigned by the
manager; ``UpdatePipeline()`` reconciles the Representations;
``OnRendererAdded`` builds the Representations once a renderer is
available; ``OnRendererRemoved`` / ``cleanup`` tear them down.

Pipeline-creator registration
-----------------------------
``registerResectogramPipelineCreator()`` (module bottom) performs
`ADR-0013`_ §5 call 3 — ``vtkMRMLLayerDMPipelineFactory::GetInstance()
->AddPipelineCreator(...)`` keyed on ``vtkMRMLResectogramDisplayNode``.
``qSlicerLiverResectionsModule::setup()`` delegates to it via the
loadable module's ``pythonManager()->executeString(...)``, alongside
the Bezier creator's ``registerPipelineCreator()``.

References
----------
* `ADR-0013`_ §1, §3, §5, §6 — Pipeline pattern, idempotency, the three
  registration calls, Representations as composable VTK pipelines.
* `ADR-0015`_ §1 — Algorithm-library pure-VTK helpers.
* `ADR-0025`_ §Context — the resectogram as a 1:1 image of the Bezier
  ``(u, v)`` parameter domain.

.. _ADR-0013: ../../Docs/adr/0013-layerdm-pipeline-pattern.md
.. _ADR-0015: ../../Docs/adr/0015-cpp-algorithm-library.md
.. _ADR-0025: ../../Docs/adr/0025-locator-architecture.md
.. _ADR-0032: ../../Docs/adr/0032-v2-interaction-via-layerdm-pipeline-seam.md
"""

from __future__ import annotations

from typing import Any

# --------------------------------------------------------------------------- #
# Pipeline base — hard-required on the upstream LayerDM library per ADR-0013
# §5.  Importable from any Slicer process that loaded the
# SlicerLayerDisplayableManager extension.  Tests that exercise this module
# outside Slicer ``pytest.importorskip("LayerDMLib")`` at module level.
# --------------------------------------------------------------------------- #

from LayerDMLib import vtkMRMLLayerDMScriptedPipeline as _PipelineBase

try:
    from .Representations.DistanceMapLayout import distance_map_state
except ImportError:  # staged without the package
    from Representations.DistanceMapLayout import (  # type: ignore[no-redef]
        distance_map_state,
    )


class ResectogramPipeline(_PipelineBase):
    """Composite Pipeline for the resectogram concept.

    Constructed by LayerDM's ``vtkMRMLLayerDMPipelineManager`` via the
    creator registered by ``registerResectogramPipelineCreator()`` at
    module bottom.  No-arg constructor per the LayerDM contract.

    Owns two Representations (the flattened surface + the vascular
    contours).  ``UpdatePipeline()`` forwards the current display + data
    nodes to both and is idempotent: it records the
    ``(dataMTime, displayMTime)`` tuple it last ran against and
    short-circuits when nothing has changed.
    """

    def __init__(self) -> None:
        super().__init__()

        # Node handles — populated when the manager calls the setters.
        # ``SetDisplayNode`` derives ``_data_node`` from the display
        # node's ``GetDisplayableNode()`` back-reference.
        self._data_node: Any | None = None
        self._display_node: Any | None = None

        # Observer tags so ``cleanup()`` can detach precisely.  Index by
        # ``id(node)`` because ``vtkObject`` subclasses are not
        # universally hashable on identity.
        self._observer_tags: dict[int, list[int]] = {}
        self._observed_node_refs: list[Any] = []

        # Memoised dispatch input — see ``UpdatePipeline``.
        self._last_update_key: tuple | None = None

        # Counter workflow tests assert idempotency against: advances
        # only on real reconciliation work, not on short-circuits.
        self._update_count: int = 0

        # Composed Representations.  Built lazily by
        # ``_ensure_representations()`` once a renderer is available.
        self._flattened_surface: Any | None = None
        self._vascular_contour: Any | None = None
        self._representations_initialised = False

        # The orchestrating ``vtkMRMLResectionPlanNode`` wrapper, reverse-
        # resolved from the data node's ``geometry`` back-reference (ADR-0031;
        # ADR-0014 §"Fourth layer"), so the flattened strip reads its distance-
        # shading input set (distance map + margins) off the wrapper.  Mirrors
        # LiverBezierSurfacePipeline.  The scan (``GetNodesByClass``) is gated on
        # the scene MTime so a bare surface (no owning plan) does not re-scan on
        # every render.
        self._resection_node: Any | None = None
        # The plan's distance-map volume, see ``_watch_distance_map``.
        self._distance_map_volume: Any | None = None
        self._last_resection_scan_mtime: int | None = None

        # The carrier's sibling ``vtkMRMLParametricSurfaceDisplayNode`` -- the
        # band-style source shared with the 3D path.  Re-resolved every
        # reconcile (a walk over the data node's own display-node list, no
        # scene scan), so it carries no cache-invalidation obligations.
        self._surface_display_node: Any | None = None

        # Whether a press-grabbed drag-reslice gesture is in flight: a
        # left-button press starts it, mouse moves keep producing picks
        # while it holds, the release ends it (see
        # ``CanProcessInteractionEvent``).
        self._reslicing: bool = False

    # ------------------------------------------------------------------ #
    # LayerDM lifecycle overrides
    # ------------------------------------------------------------------ #

    def SetDisplayNode(self, displayNode: Any) -> None:  # noqa: N802 - VTK verb
        """Attach the display node, derive the data node, wire observers.

        Per `ADR-0013`_ §5 the manager calls this once after creating
        the Pipeline.  Re-entrant: replacing an already-attached display
        node detaches the old observers and re-derives the data node.
        """
        super().SetDisplayNode(displayNode)

        self._display_node = displayNode
        self._reattach_node_observers()

        self._last_update_key = None
        # Re-resolve the owning plan wrapper for the new data node (ADR-0031).
        self._resection_node = None
        self._last_resection_scan_mtime = None

    def UpdatePipeline(self) -> None:  # noqa: N802 - VTK verb
        """Reconcile both Representations against the current node set.

        Idempotent: a second call with no intervening control-point mutation
        is a no-op observationally — the memoised key short-circuits the work
        (`ADR-0013`_ §3).

        The key is ``(control-point geometry digest, band-state digest,
        display-state digest, distance-map state)`` -- all VALUE digests.  It
        deliberately does NOT fold in ``GetMTime`` of any node (the distance-map
        state uses that of the map's image, which renders leave alone):
        a maximize binds the resectogram view node to two live qMRMLThreeDViews
        whose renders re-``Modified()`` the surface AND the resectogram display
        node every frame, advancing those MTimes WITHOUT any geometry change.
        Keying on them would make every render-churned MTime a fresh key →
        re-feed + RequestRender on every render → the maximize render storm
        (continuous ~47 renders/s).  A control-point DRAG changes the geometry
        digest (so edit-reactivity is preserved), but render-induced MTime
        churn at fixed geometry leaves the digest unchanged → short-circuit →
        the loop is broken.  A markups control-point DRAG also advances only
        the control-point structure, not the node ``GetMTime``, so the digest
        is the correct reactivity signal on both counts.  The band-state half
        extends the same discipline to the plan's margins and the shared
        display node's colours / InterpolatedMargins: an EDIT changes the
        digested values (re-thread + repaint), churn does not.
        """
        try:
            self._reconcile()
        except Exception:  # pragma: no cover - C++ boundary must never raise
            pass

    def _reconcile(self) -> None:
        """``UpdatePipeline``'s body — plain attribute access throughout."""
        self._ensure_representations()

        # Reverse-resolve the owning plan wrapper (scene-MTime-gated so a bare
        # surface does not re-scan every render) and thread it into the
        # flattened strip BEFORE the memo-key short-circuit, so the strip always
        # holds the current wrapper reference (ADR-0031; mirror
        # LiverBezierSurfacePipeline).  ``update()`` below then reads the
        # distance-shading set off it when the geometry digest changes.
        if self._resection_node is None and self._data_node is not None:
            scene_mtime = _safe_get_scene_mtime(self._data_node)
            if scene_mtime != self._last_resection_scan_mtime:
                self._last_resection_scan_mtime = scene_mtime
                self._resection_node = self._resolve_resection_node()
        # Resolve the carrier's SIBLING parametric-surface display node -- the
        # band-style source (margin colours + InterpolatedMargins) shared with
        # the 3D path.  Resolved every reconcile: the walk is over the data
        # node's own display-node list (no scene scan), so it is cheap and
        # needs no cache invalidation.  Resolved BEFORE the memo key so the
        # band-state digest below always sees the current node.
        self._surface_display_node = self._resolve_surface_display_node()

        # Observe the resolved STATE nodes (ADR-0013 §4: the observation set
        # includes nodes the displayed concept depends on) so a margin or
        # band-style edit reaches ``UpdatePipeline`` with no external caller.
        # Membership-guarded: ``_reattach_node_observers`` drains the set on
        # renderer churn and the next reconcile re-attaches exactly once.
        for state_node in (self._resection_node, self._surface_display_node):
            if state_node is not None and state_node not in self._observed_node_refs:
                self._attach_observer(state_node)

        if self._flattened_surface is not None:
            self._flattened_surface.SetResectionPlanNode(self._resection_node)
            self._flattened_surface.SetSurfaceDisplayNode(
                self._surface_display_node
            )
            # Thread the cross-view locator (ADR-0025) so the strip's 2D
            # mapper paints the 1:1 correspondence marker.
            self._flattened_surface.SetLocatorNode(
                self._resolve_locator_node(self._data_node)
            )

        key = (
            _safe_get_control_points_digest(self._data_node),
            _safe_get_band_state_digest(
                self._resection_node, self._surface_display_node
            ),
            _safe_get_display_state_digest(self._display_node),
            self._watch_distance_map(),
        )
        if key == self._last_update_key:
            return  # idempotent short-circuit
        self._last_update_key = key

        if self._flattened_surface is not None:
            self._flattened_surface.update(self._display_node, self._data_node)
        if self._vascular_contour is not None:
            self._vascular_contour.update(self._display_node, self._data_node)

        self._update_count += 1

    def OnReferenceToDisplayNodeAdded(self, fromNode: Any, role: Any = None) -> None:  # noqa: N802 - VTK verb
        """Adopt the displayable when it links to our display node late.

        The production ordering (the Stage-4 drawer's
        ``AddNewNodeByClass`` -> ``AddAndObserveDisplayNodeID``) adds the
        display node to the scene -- firing the LayerDM creator and
        ``SetDisplayNode`` -- BEFORE the carrier link exists, so the data
        node derived as ``None`` and the Pipeline stayed permanently
        data-node-less: no BSPoints, no plan resolution, no texture, and a
        constant memo key that swallowed every later update (the
        place-then-empty defect).  Mirrors
        ``LiverBezierSurfacePipeline.OnReferenceToDisplayNodeAdded``.
        """
        del role
        try:
            if (
                self._data_node is None
                and fromNode is not None
                and fromNode is not self._display_node
            ):
                self._reattach_node_observers()
                self._last_update_key = None
                self._resection_node = None
                self._last_resection_scan_mtime = None
            self.UpdatePipeline()
        except Exception:  # pragma: no cover - C++ boundary must never raise
            pass

    def OnRendererAdded(self, renderer: Any) -> None:  # noqa: N802 - VTK verb
        """Build Representations once a renderer is attached.

        Per `ADR-0013`_ §5 the renderer is supplied by the manager; the
        Pipeline cannot construct its actor-bearing Representations until
        ``GetRenderer()`` returns a non-None value.
        """
        del renderer  # accessed via self.GetRenderer() inside the helper
        try:
            self._on_renderer_added()
        except Exception:  # pragma: no cover - C++ boundary must never raise
            pass

    def _on_renderer_added(self) -> None:
        """``OnRendererAdded``'s body — plain attribute access throughout."""
        self._ensure_representations()
        # ``OnRendererRemoved`` -> ``cleanup()`` detaches the node observers
        # (they are bundled with the renderer-scoped Representation teardown),
        # so re-establish them here.  Without this the observed set is empty
        # after the manager's initial renderer churn (SetDisplayNode attaches,
        # OnRendererRemoved detaches, OnRendererAdded historically did NOT
        # re-attach) and a control-point DRAG never reaches ``UpdatePipeline``
        # — the dragging-changes-nothing failure mode.  Also re-derives the
        # data node, covering the lifecycle where ``GetDisplayableNode()`` is
        # not yet resolvable at ``SetDisplayNode`` time.
        self._reattach_node_observers()
        # Re-emit a dispatch so the Representations re-attach their actors
        # against the new renderer.
        self._last_update_key = None
        self.UpdatePipeline()

    def OnRendererRemoved(self, renderer: Any) -> None:  # noqa: N802 - VTK verb
        """Tear down Representations when the renderer goes away."""
        del renderer
        try:
            self.cleanup()
        except Exception:  # pragma: no cover - C++ boundary must never raise
            pass

    # ------------------------------------------------------------------ #
    # Introspection — used by the workflow / unit tests
    # ------------------------------------------------------------------ #

    def GetDataNode(self) -> Any | None:
        return self._data_node

    def GetResectionNode(self) -> Any | None:  # noqa: N802 - VTK verb
        """Return the reverse-resolved ``vtkMRMLResectionPlanNode`` wrapper.

        ``None`` for a bare surface with no owning plan (the no-distance-map
        fallback).  Resolved lazily in ``UpdatePipeline`` (ADR-0031).
        """
        return self._resection_node

    def GetFlattenedSurfaceRepresentation(self) -> Any | None:
        return self._flattened_surface

    def GetVascularContourRepresentation(self) -> Any | None:
        return self._vascular_contour

    # ------------------------------------------------------------------ #
    # Locator interaction seam (`ADR-0032`_ seam; `ADR-0025`_ §Producer)
    # ------------------------------------------------------------------ #

    def CanProcessInteractionEvent(self, eventData: Any):  # noqa: N802 - VTK verb
        """Claim resectogram-view interaction when a surface is displayed.

        The flattened strip IS the (u, v) parameter-domain image, so every
        in-view pixel maps to a surface point -- the Pipeline can process a
        click anywhere it has a data node.  ``distance2`` is 0: the strip owns
        its standalone embedded view, so no other interactive Pipeline competes
        for focus (`ADR-0025`_ §Click-to-reslice).

        The constant-zero ``distance2`` is sound ONLY while the resectogram
        singleton view hosts a single interactive Pipeline: a zero distance
        unconditionally wins the LayerDM focus arbitration, so a second
        interactive Pipeline registered into this view (e.g. the v2.1
        cross-module producers `ADR-0025`_ anticipates) would be starved.  If
        that day comes, arbitrate by real display distance here.
        """
        import sys

        try:
            if self._data_node is None:
                return False, sys.float_info.max
            # The reslice is a press/drag/release GESTURE: a left-button press
            # starts it, moves are claimed only WHILE it holds (the continuous
            # drag-reslice), and the ending release closes it.  A bare hover
            # move is still declined: claiming ungrabbed moves made the marker
            # track the cursor and park at the (0, 0) corner on the spurious
            # move fired when the cursor left the view (`ADR-0025`_
            # §Click-to-reslice).
            if self._reslicing:
                import vtk

                if self._event_type(eventData) in (
                    vtk.vtkCommand.MouseMoveEvent,
                    vtk.vtkCommand.LeftButtonReleaseEvent,
                ):
                    return True, 0.0
                return False, sys.float_info.max
            if not self._is_commit_event(eventData):
                return False, sys.float_info.max
            return True, 0.0
        except Exception:  # pragma: no cover - C++ boundary must never raise
            return False, sys.float_info.max

    @staticmethod
    def _event_type(eventData: Any) -> int:  # noqa: N803 - VTK arg name
        """The VTK event-type id off ``eventData``.

        Called only inside the never-raise interaction boundaries, so plain
        attribute access is fine here.
        """
        return int(eventData.GetType())

    @staticmethod
    def _is_commit_event(eventData: Any) -> bool:  # noqa: N803 - VTK arg name
        """True iff ``eventData`` is a left-button press.

        The press is the only event that can START the reslice gesture; a
        move/hover without a gesture in flight leaves the marker where it
        was.
        """
        import vtk

        return eventData.GetType() == vtk.vtkCommand.LeftButtonPressEvent

    def ProcessInteractionEvent(self, eventData: Any) -> bool:  # noqa: N802 - VTK verb
        """Drive the press/drag/release reslice gesture.

        Reads the VTK display-space pixel from
        ``eventData.GetDisplayPosition()`` (bottom-left origin -- no Qt
        y-flip) and composes the producer via
        ``_produce_from_display_position``.  A press writes the first pick
        and opens the gesture; moves while it holds keep writing (the slice
        follows the drag continuously); the release closes the gesture and
        returns ``False``, releasing the interaction focus.  A bare hover
        move can never write the locator even if dispatched directly.
        """
        try:
            if self._reslicing:
                import vtk

                if self._event_type(eventData) == vtk.vtkCommand.LeftButtonReleaseEvent:
                    self._reslicing = False
                    self._set_locator_marker_visible(False)
                    return False  # gesture over -- release the focus
                if self._event_type(eventData) == vtk.vtkCommand.MouseMoveEvent:
                    position = eventData.GetDisplayPosition()
                    if self._produce_from_display_position(position) is not None:
                        self._refresh_locator_marker()
                    return True  # keep the gesture even on a degenerate move
                return False

            if not self._is_commit_event(eventData):
                return False
            produced = (
                self._produce_from_display_position(eventData.GetDisplayPosition())
                is not None
            )
            if produced:
                self._reslicing = True
                self._set_locator_marker_visible(True)
                self._refresh_locator_marker()
            return produced
        except Exception:  # pragma: no cover - C++ boundary must never raise
            return False

    def _set_locator_marker_visible(self, visible: bool) -> None:
        """Flip the marker switch: the locator DISPLAY node's Visibility.

        Gesture-scoped semantics (the locator is a transient probe, not an
        annotation): the opening press shows the marker, the closing release
        hides it.  All consumers -- the 3D shader disc, the strip disc, the
        slice dot model -- gate on this field.  ``locator.Modified()`` kicks
        the consumers observing the locator node itself.
        """
        locator = self._resolve_locator_node(self._data_node)
        if locator is None:
            return
        display = locator.GetDisplayNode()
        if display is None:
            return
        display.SetVisibility(bool(visible))
        locator.Modified()
        # Re-push the strip's own uniforms + repaint: the strip pipeline's
        # reconciliation keys on geometry, which a visibility flip does not
        # touch, and the produce path only runs on picks -- not on release.
        self._refresh_locator_marker()

    def _refresh_locator_marker(self) -> None:
        """Re-push the locator uniforms on the strip + request a repaint.

        A pick writes the locator node but does NOT change the control-point
        geometry digest ``UpdatePipeline`` memoises on, so the strip's own
        marker (ADR-0025 1:1 correspondence) is refreshed directly here.
        """
        representation = self._flattened_surface
        if representation is None:
            return
        try:
            representation.SetLocatorNode(self._resolve_locator_node(self._data_node))
            representation._apply_locator()
        except Exception:  # pragma: no cover - defensive (stub reps)
            return
        self.RequestRender()

    def _produce_from_display_position(self, display_xy: Any) -> tuple | None:
        """Map a resectogram display pixel to a locator pick (`ADR-0025`_ §Producer).

        The GL-free seam core: resolve the four producer inputs off the live
        Pipeline state -- the surface carrier (``GetDataNode()``), the scene's
        single ``vtkMRMLLocatorNode`` (`ADR-0025`_ §Consumer), the ``mat_ratio``
        (``GetFlattenedSurfaceRepresentation().GetMatRatioApplied()``, the
        anisotropic scaling last applied to the strip, `ADR-0025`_ §Context) and
        the strip renderer's render-window size -- then compose
        ``ResectogramLocatorProducer`` (the exact 1:1 (u, v) mapping, no picker).

        ``display_xy`` is a VTK display pixel (bottom-left origin).  Returns the
        world point (also written onto the locator's ``PickedPositionWorld``),
        or ``None`` on any degenerate input (no surface / no locator /
        unresolved MatRatio / non-positive viewport) -- a no-op leaving the
        locator untouched.
        """
        surface = self.GetDataNode()
        if surface is None:
            return None
        locator = self._resolve_locator_node(surface)
        if locator is None:
            return None
        representation = self.GetFlattenedSurfaceRepresentation()
        if representation is None:
            return None
        mat_ratio = representation.GetMatRatioApplied()
        if mat_ratio is None:
            return None
        renderer = representation.GetRenderer()
        render_window = renderer.GetRenderWindow() if renderer is not None else None
        if render_window is None:
            return None
        # The render-window size is the pixel-mapping viewport because the strip
        # owns a standalone single-renderer embedded view (window == viewport);
        # this equivalence would break only under a sub-unit renderer viewport.
        viewport_size = render_window.GetSize()

        from LiverResectionsLib.ResectogramLocatorProducer import (
            ResectogramLocatorProducer,
        )

        producer = ResectogramLocatorProducer(surface, locator)
        # Prefer the CAMERA-exact inversion: the window-fraction PixelToUV
        # assumes the quad fills the viewport edge-to-edge (the v1
        # sub-viewport), which the standalone view's parallel-camera framing
        # (margins + aspect letterboxing) does not satisfy -- the marker
        # landed offset from the cursor.  Falls back to the fraction path on
        # stub renderers (the GL-free seam tests).
        # The producer writes BOTH the world point AND the picked (u, v)
        # onto the locator node (ADR-0025: the node is the locator-state
        # carrier); the strip Representation reads the (u, v) back off the
        # locator to place its circle marker.
        uv = self._display_to_uv(display_xy, renderer, mat_ratio, representation)
        if uv is not None:
            return producer.produce_from_uv(uv[0], uv[1])
        return producer.produce(display_xy, viewport_size, mat_ratio)

    @staticmethod
    def _display_to_uv(
        display_xy: Any, renderer: Any, mat_ratio: Any, representation: Any
    ) -> tuple[float, float] | None:
        """Invert a display pixel to the strip's ``(u, v)`` via the camera.

        The mapper scales the quad in CLIP space about the window centre
        (``gl_Position = matRatio * MCDC * vertexMC``), so the inverse undoes
        the MatRatio about the window centre in display space, runs the
        renderer's ``DisplayToWorld`` (exact under the strip's parallel
        camera regardless of depth) and normalises against the flattened
        quad's actual bounds.  ``None`` on stub renderers / degenerate input
        (the caller then uses the window-fraction fallback).
        """
        set_display = getattr(renderer, "SetDisplayPoint", None)
        to_world = getattr(renderer, "DisplayToWorld", None)
        get_world = getattr(renderer, "GetWorldPoint", None)
        if None in (set_display, to_world, get_world):
            return None
        try:
            window = renderer.GetRenderWindow()
            width, height = window.GetSize()
            if width <= 0 or height <= 0:
                return None
            rx = float(mat_ratio[0]) or 1.0
            ry = float(mat_ratio[1]) or 1.0
            px = width / 2.0 + (float(display_xy[0]) - width / 2.0) / rx
            py = height / 2.0 + (float(display_xy[1]) - height / 2.0) / ry
            set_display(px, py, 0.5)
            to_world()
            world = get_world()
            w = world[3] if len(world) > 3 and world[3] not in (0.0,) else 1.0
            wx, wy = world[0] / w, world[1] / w
            plane = representation.GetBezierPlane()
            if plane is None:
                return None
            plane.Update()
            bounds = plane.GetOutput().GetBounds()
            if bounds[1] <= bounds[0] or bounds[3] <= bounds[2]:
                return None
            u = (wx - bounds[0]) / (bounds[1] - bounds[0])
            v = (wy - bounds[2]) / (bounds[3] - bounds[2])
            return (u, v)
        except Exception:  # pragma: no cover - defensive (stub renderers)
            return None

    def _resolve_surface_display_node(self) -> Any | None:
        """The carrier's sibling ``vtkMRMLParametricSurfaceDisplayNode``.

        The carrier holds two display aspects -- the resectogram display node
        (ours) and the parametric-surface display node the 3D path renders
        from.  The latter carries the band STYLE (margin colours +
        InterpolatedMargins -- Docs/architecture/target-mrml-node-hierarchy.md
        keeps margin colours on the display node, scalars on the plan), so the
        strip must read it too for the 2D and 3D bands to match.  Returns the
        first parametric aspect on the data node, or ``None`` (compiled-in
        mapper defaults then stand).  Same walk as the Stage-4 widget's
        display-node resolution.
        """
        data_node = self._data_node
        if data_node is None:
            return None
        try:
            count = data_node.GetNumberOfDisplayNodes()
            for i in range(count):
                candidate = data_node.GetNthDisplayNode(i)
                if candidate is not None and candidate.IsA(
                    "vtkMRMLParametricSurfaceDisplayNode"
                ):
                    return candidate
        except Exception:  # pragma: no cover - defensive (stub data nodes)
            return None
        return None

    @staticmethod
    def _resolve_locator_node(surface: Any) -> Any | None:
        """The scene's single cross-view ``vtkMRMLLocatorNode`` (`ADR-0025`_ §Consumer)."""
        scene = surface.GetScene() if surface is not None else None
        if scene is None:
            return None
        return scene.GetFirstNodeByClass("vtkMRMLLocatorNode")

    def GetUpdateCount(self) -> int:
        """Total ``UpdatePipeline()`` calls that did real work
        (short-circuits do not count).  Tests assert idempotency
        against this."""
        return self._update_count

    def cleanup(self) -> None:
        """Detach observers and tear down Representations.

        Safe to call multiple times.  Per `ADR-0013`_ §5, normally
        invoked from ``OnRendererRemoved`` when the display node leaves
        the scene.
        """
        for node in list(self._observed_node_refs):
            self._detach_observer(node)
        self._observer_tags.clear()
        self._observed_node_refs.clear()
        self._reslicing = False

        for rep in (self._flattened_surface, self._vascular_contour):
            if rep is not None:
                try:
                    rep.cleanup()
                except Exception:  # pragma: no cover - defensive
                    pass

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #

    def _ensure_representations(self) -> None:
        """Build the two Representations once, on first dispatch.

        Lazy construction lets the Pipeline survive the LayerDM
        lifecycle ordering (``SetDisplayNode`` may fire before
        ``OnRendererAdded``).  Per `ADR-0013`_ §6, Representations are
        constructed once and reused.
        """
        if self._representations_initialised:
            return

        renderer = self.GetRenderer()

        # Local imports to avoid a circular import.  Two import paths
        # supported, mirroring the Bezier Pipeline:
        #
        # * Package-relative — when imported as
        #   ``LiverResectionsLib.ResectogramPipeline`` from a
        #   Slicer-installed loadable module.
        # * Top-level — when the directory containing this file is on
        #   ``sys.path`` directly (the unit-layer test convention).
        try:  # pragma: no cover - exercised once per import path
            from .Representations.FlattenedSurfaceRepresentation import (
                FlattenedSurfaceRepresentation,
            )
            from .Representations.VascularContourRepresentation import (
                VascularContourRepresentation,
            )
        except ImportError:
            from Representations.FlattenedSurfaceRepresentation import (  # type: ignore[no-redef]
                FlattenedSurfaceRepresentation,
            )
            from Representations.VascularContourRepresentation import (  # type: ignore[no-redef]
                VascularContourRepresentation,
            )

        self._flattened_surface = FlattenedSurfaceRepresentation(renderer=renderer)
        self._vascular_contour = VascularContourRepresentation(renderer=renderer)

        self._representations_initialised = True

    def _resolve_resection_node(self) -> Any | None:
        """Reverse-resolve the ``vtkMRMLResectionPlanNode`` wrapper.

        The plan wrapper references the surface carrier via the ``geometry``
        role (ADR-0014 §"Fourth layer"); the Pipeline reverse-walks that to
        adopt the wrapper, so it can thread the plan's distance-map + margins
        (ADR-0031) onto the flattened strip without an external caller.  Scans
        the scene for the plan whose ``GetGeometryNode()`` is our data node.
        Returns ``None`` when no plan owns this data node (a bare surface — the
        no-distance-map fallback).  Mirrors LiverBezierSurfacePipeline.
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

    def _reattach_node_observers(self) -> None:
        """(Re-)wire the display + data node observers, idempotently.

        The observed set is logically tied to the display/data node, NOT the
        renderer — but ``OnRendererRemoved`` -> ``cleanup()`` detaches every
        observer to release the renderer-scoped Representations, so the
        observers must be re-established whenever the display node is set or a
        renderer is (re-)attached, or the resectogram silently stops tracking
        control-point edits (the dragging-changes-nothing failure mode).

        Detaches any stale observers first so repeated calls never stack
        duplicate observers.  Re-derives ``self._data_node`` from the display
        node's ``GetDisplayableNode()`` each time, which also covers the
        lifecycle where the back-reference is not yet resolvable at
        ``SetDisplayNode`` time but is by ``OnRendererAdded``.
        """
        for node in list(self._observed_node_refs):
            self._detach_observer(node)

        self._data_node = None
        if self._display_node is None:
            return

        self._data_node = self._display_node.GetDisplayableNode()
        self._attach_observer(self._display_node)
        if self._data_node is not None:
            self._attach_observer(self._data_node)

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
        """Observe the node's modification events, routed to ``UpdatePipeline()``.

        The v2 ``vtkMRMLBezierSurfaceNode`` carrier's ``SetControlPoint``
        fires ``ModifiedEvent`` (ADR-0014 §"Fourth layer"), so observing it
        carries a control-point edit to the resectogram; the geometry digest
        (``_safe_get_control_points_digest``) then discriminates a real edit
        from render-induced MTime churn.  The additional
        ``PointModifiedEvent`` / ``PointPositionDefinedEvent`` observers are
        defensive no-ops on the v2 carrier (those event ids do not exist on
        it) — the v1 markups control-point path is retired (ADR-0014
        §"Dissolution"; ADR-0032 §"Consequences").  Stores every observer tag
        so ``cleanup()`` / ``_detach_observer`` can detach precisely.
        """
        if node is None or not hasattr(node, "AddObserver"):
            return

        tags = self._observer_tags.setdefault(id(node), [])
        tags.append(node.AddObserver("ModifiedEvent", self._on_node_modified))
        for event_name in (
            "PointModifiedEvent",
            "PointPositionDefinedEvent",
            "ImageDataModifiedEvent",  # a distance-map volume
        ):
            event = getattr(node, event_name, None)
            if event is not None:
                tags.append(node.AddObserver(event, self._on_node_modified))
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
        """VTK observer callback — re-runs ``UpdatePipeline()``.

        Does NOT invalidate the memoised key: ``UpdatePipeline`` keys on the
        control-point geometry digest, which a real control-point edit changes
        on its own (so the edit is picked up) but a render-induced ``Modified``
        at fixed geometry does NOT.  Resetting the key here would defeat that
        short-circuit and re-open the maximize render storm.

        Requests a render ONLY when ``UpdatePipeline`` actually did work — the
        ``_update_count`` advanced.  A render-churned ``Modified`` at unchanged
        geometry short-circuits (no count advance) → no render requested →
        the feedback loop is broken.  A real control-point DRAG advances the
        digest → real work → exactly one coalesced render through the base
        Pipeline's ``RequestRender`` (delegates to
        ``vtkMRMLLayerDMPipelineManager::RequestRender``), so the panel
        repaints live without the framework's own display-node event path.
        """
        del caller, event  # observers route uniformly into UpdatePipeline()
        try:
            before = self._update_count
            self.UpdatePipeline()
            if self._update_count == before:
                return  # short-circuited: no geometry change, no render

            self.RequestRender()
        except Exception:  # pragma: no cover - C++ boundary must never raise
            pass


# --------------------------------------------------------------------------- #
# Safe accessors — a ``None`` node (or a node outside any scene) is a real
# state; the accessors themselves are always-present MRML API.
# --------------------------------------------------------------------------- #


def _safe_get_scene_mtime(node: Any) -> int | None:
    """Return the MTime of ``node``'s scene, or ``None`` if unreachable.

    Gates the plan reverse-resolution scan (``GetNodesByClass``) so a bare
    surface with no owning plan does not re-scan on every render — the scan
    re-runs only when the scene has changed since the last miss.
    """
    scene = node.GetScene() if node is not None else None
    if scene is None:
        return None
    return int(scene.GetMTime())


def _safe_get_display_state_digest(display: Any) -> tuple:
    """VALUE digest of the resectogram display flags the reps consume.

    Third leg of the memo key: a ``ShowResection2D`` flip (the drawer's
    solo-active-strip rule) or a blur/mirror/flexible-boundary edit must
    re-apply through the short-circuit; render churn does not change these
    VALUES, so the storm guard holds.
    """
    if display is None:
        return ()
    digest = []
    for getter_name in (
        "GetShowResection2D",
        "GetShowTransectionContour",
        "GetMirrorDisplay",
        "GetEnableFlexibleBoundary",
        "GetTextureNumComps",
        "GetBlurEnabled",
        "GetBlurRadius",
    ):
        getter = getattr(display, getter_name, None)
        if getter is None:
            continue
        try:
            digest.append(getter())
        except Exception:  # pragma: no cover - defensive (stub displays)
            pass
    return tuple(digest)


def _safe_get_band_state_digest(plan: Any, surface_display: Any) -> tuple:
    """Return a VALUE digest of the margin band state.

    The second half of ``UpdatePipeline``'s memo key: the plan wrapper's
    margin scalars and the shared parametric-surface display node's band
    style.  VALUES, never MTimes — render-induced ``Modified`` churn at
    fixed state leaves the digest unchanged (the render-storm guard extends
    over the band state), while a real margin / colour / interpolation edit
    changes it and re-threads the mappers.  ``None`` nodes contribute
    nothing, so a bare surface digests to a constant.
    """
    digest = []
    if plan is not None:
        try:
            digest.append(
                (
                    float(plan.GetSafetyMargin()),
                    float(plan.GetRiskMargin()),
                )
            )
        except Exception:  # pragma: no cover - defensive (stub plans)
            pass
    if surface_display is not None:
        try:
            digest.append(
                (
                    tuple(float(c) for c in surface_display.GetResectionMarginColor()),
                    tuple(
                        float(c)
                        for c in surface_display.GetUncertaintyMarginColor()
                    ),
                    bool(surface_display.GetInterpolatedMargins()),
                )
            )
        except Exception:  # pragma: no cover - defensive (stub displays)
            pass
    return tuple(digest)


def _safe_get_control_points_digest(node: Any) -> tuple:
    """Return a digest of the data node's control-point positions.

    The geometry half of ``UpdatePipeline``'s memo key (paired with
    ``_safe_get_band_state_digest``; neither folds in ``GetMTime``): a
    control-point edit changes the digest, while
    a render-induced ``Modified`` at fixed geometry does not, which is exactly
    the discrimination that keeps edits reactive while breaking the maximize
    render storm.  A control-point edit advances the geometry digest (so
    edit-reactivity is preserved), while render-induced MTime churn at fixed
    geometry leaves it unchanged.

    The v2 resection surface carrier ``vtkMRMLBezierSurfaceNode`` stores its
    control polygon in a flat row-major grid read via ``GetControlGridVector``
    (ADR-0014 §"Fourth layer"); the v1 markups control-point API is retired
    (ADR-0014 §"Dissolution"; ADR-0032 §"Consequences").  Returns an empty
    tuple when no data node is attached — the key is then a constant, so a
    node-less pipeline reconciles exactly once.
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


def registerResectogramPipelineCreator() -> None:
    """Register the ``ResectogramPipeline`` creator with LayerDM.

    Performs `ADR-0013`_ §5 call 3 keyed on
    ``vtkMRMLResectogramDisplayNode`` — the dedicated display-node type
    that resolves the §1 one-Pipeline-per-type fork (a second creator on
    the shared ``vtkMRMLParametricSurfaceDisplayNode`` the Bezier
    Pipeline owns would violate §1).

    Idempotent via the module-level ``_REGISTERED`` flag.  The upstream
    ``vtkMRMLLayerDMPipelineFactory::ContainsPipelineCreator`` compares
    creators by smart-pointer identity, and every call to this function
    constructs a *fresh* ``vtkMRMLLayerDMPipelineScriptedCreator``;
    without the guard a second ``setup()`` invocation (module reload,
    Slicer restart in embedded contexts) would append a duplicate.

    The creator returns a fresh ``ResectogramPipeline`` only when the
    ``node`` is a ``vtkMRMLResectogramDisplayNode`` AND the ``viewNode`` is
    the DEDICATED resectogram view — the one carrying
    ``SetSingletonTag(RESECTOGRAM_VIEW_SINGLETON_TAG)`` (`ADR-0023`_
    §Stage-4).  Every other ``(viewNode, node)`` combination — slice views,
    the shared 3D anatomy view, the Bezier parametric-surface display node —
    short-circuits to ``None`` so the Bezier creator (and any other
    registered creator) gets a chance to handle them, and the flattened
    strip never bleeds into the shared anatomy renderer (`ADR-0013`_ §1
    disjoint keying; `ADR-0023`_ §Stage-4).
    """
    global _REGISTERED
    if _REGISTERED:
        return

    # Imports deferred so this module stays importable in plain Python
    # (tests ``pytest.importorskip("LayerDMLib")`` already; the
    # ``slicer``-prefixed symbols below are only reachable inside a
    # Slicer process).
    from slicer import (  # type: ignore[import-not-found]
        vtkMRMLLayerDMPipelineFactory,
        vtkMRMLLayerDMPipelineScriptedCreator,
        vtkMRMLResectogramDisplayNode,
        vtkMRMLViewNode,
    )

    # Imported here (not at module top) because the tag constant lives in a
    # sibling module that itself defers its ``slicer`` import; the local
    # import keeps this module importable in plain Python.
    try:  # pragma: no cover - exercised once per import path
        from .ResectogramViewManager import RESECTOGRAM_VIEW_SINGLETON_TAG
    except ImportError:
        from ResectogramViewManager import (  # type: ignore[no-redef]
            RESECTOGRAM_VIEW_SINGLETON_TAG,
        )

    def tryCreate(viewNode, node):
        # Dedicated-view gating (ADR-0023 §Stage-4): the resectogram renders
        # ONLY into its dedicated view — the one carrying the resectogram
        # singleton tag.  ``RegisterInDefaultViews`` registers the generic
        # LayerDM DM in every 3D and slice factory, so this creator is
        # invoked for the shared anatomy view and slice views too; gating on
        # the singleton tag keeps the flattened strip out of the shared
        # anatomy renderer (ADR-0013 §1 disjoint keying).
        if not isinstance(viewNode, vtkMRMLViewNode):
            return None
        if viewNode.GetSingletonTag() != RESECTOGRAM_VIEW_SINGLETON_TAG:
            return None
        if not isinstance(node, vtkMRMLResectogramDisplayNode):
            return None
        return ResectogramPipeline()

    creator = vtkMRMLLayerDMPipelineScriptedCreator()
    creator.SetPythonCallback(tryCreate)
    vtkMRMLLayerDMPipelineFactory.GetInstance().AddPipelineCreator(creator)
    _REGISTERED = True

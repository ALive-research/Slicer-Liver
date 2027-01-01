# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital.  All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.
"""Representation that owns the resectogram's flattened-surface assembly.

The resectogram is the flattened 2D image of the Bezier ``(u, v)``
parameter domain (ADR-0025 §Context).  In the v1 monolith
``vtkSlicerBezierSurfaceRepresentation3D`` this assembly is the 2D path:
a ``BezierPlane`` source feeding the
``vtkOpenGLResection2DPolyDataMapper`` (relocated home
``LiverResections/VTKWidgets/``), rendered through a private
``ResectogramCamera`` into a dedicated overlay renderer, with the
distance-map texture bound to the mapper and the anisotropic
``MatRatio`` scaling applied.

This Representation is the v2.0 LayerDM-bound home of that assembly per
ADR-0013 §6 (Representations are composable VTK pipelines).  It owns:

* the ``BezierPlane`` flattened-quad source,
* the 2D resection mapper + actor,
* the ``ResectogramCamera``,
* the distance-map texture binding, and
* the ``MatRatio`` aspect-ratio scaling, computed via the pure-VTK
  ``vtkLiverResectogramAspectRatio`` helper (Algorithm library,
  ADR-0015 §1) rather than re-deriving the v1 ``Ratio(bool)`` math.

Gaussian-blur post-pass (net-new, v2.0)
---------------------------------------
The resectogram display node carries a ``BlurEnabled`` on/off flag (no
legacy counterpart).  When it is true this Representation moves the
resectogram actor onto a PRIVATE overlay ``vtkRenderer`` it owns and sets
a ``vtkGaussianBlurPass`` on that renderer; when false it detaches the
pass and overlay, leaving the non-blur path byte-identical to the
pre-blur appearance.  The overlay renderer (rather than the dedicated
resectogram view's main renderer) carries the pass because
``qMRMLThreeDView`` resets ``SetPass(nullptr)`` on every view-node
ModifiedEvent and would clobber a pass set on the main renderer.  The
blur is a GPU render-pass on a renderer the Representation owns — NOT
pure-VTK math — so it lives here and not in the ADR-0015 §1 Algorithm
library.  The toggle is live: it reconciles on every ``update()`` (the
Pipeline's display-node MTime path), so a ``BlurEnabled`` change engages
or disengages the pass without rebuilding the assembly (ADR-0013 §6).

Scope
-----
This Representation COMPOSES the assembly, wires the display-node fields
it consumes, and binds the distance-map 3D texture + ras/ijk matrices on
the 2D mapper so the flattened ``(u, v)`` quad samples the distance field
and paints the projected margin band (ADR-0025 §Context).  The
aspect-ratio math is routed through the extracted Algorithm helper.

The flattened quad fed to the 2D mapper as its INPUT geometry is the
fixed planar ``(u, v)`` domain — that defines the OUTPUT rectangle.  The
real surface enters as the mapper's ``"BSPoints"`` point-data array (the
``vertexMCBS`` shader attribute): the data node's evaluated Bezier
surface ``S(u, v)`` positions, sampled at the quad's resolution so the
arrays align vertex-for-vertex.  The mapper transforms ``BSPoints``
through ras→ijk→texture to sample the distance field at the REAL surface
position, so the flattened image is coherent with the 3D surface and
re-renders when the control points move (ADR-0025 §Context; the v1
``BezierPlane->GetPointData()->AddArray(BezierSurfaceSourcePoints)``
feed).  Without ``BSPoints`` the mapper falls back to the flat quad's own
vertices and paints the distance field on a fixed plane — the
non-coherent / non-reactive fixed-quad failure mode.

The relocated 2D mapper (``vtkOpenGLResection2DPolyDataMapper``) is a
custom wrapped-C++ class reachable only inside a Slicer process; it is
injected, not silently discovered (ADR-0014 §3).  In production the
``resection_mapper_2d`` constructor argument is ``None`` and this
Representation resolves the real wrapped class (raising if it is off the
path — a real misconfiguration must not degrade to a shader-less generic
mapper); the bare-VTK unit layer (ADR-0008 §2) injects a generic
``vtkPolyDataMapper`` instance.  The flattened-quad SOURCE is NOT custom:
``vtkBezierSurfaceSource`` is preferred but degrades to base VTK's
``vtkPlaneSource`` (always present), and the distance-map texture /
aspect-ratio helpers stay behind soft import guards.

References
----------
* `ADR-0013`_ §6 — Representations as composable VTK pipelines.
* `ADR-0015`_ §1 — Algorithm-library pure-VTK helpers
  (``vtkLiverResectogramAspectRatio``).
* `ADR-0025`_ §Context — the resectogram is a 1:1 image of the Bezier
  ``(u, v)`` parameter domain.

.. _ADR-0013: ../../../Docs/adr/0013-layerdm-pipeline-pattern.md
.. _ADR-0015: ../../../Docs/adr/0015-cpp-algorithm-library.md
.. _ADR-0025: ../../../Docs/adr/0025-locator-architecture.md
"""

from __future__ import annotations

from typing import Any

import vtk

from .DistanceMapLayout import distance_map_state, has_outdated_layout


# --------------------------------------------------------------------------- #
# Overlay-renderer layer for the resectogram (matches the v1 monolith's
# RENDERER_LAYER for the 2D co-renderer).
# --------------------------------------------------------------------------- #

RESECTOGRAM_RENDERER_LAYER = 1

# Flattened-quad geometry for the resectogram domain.  The resectogram is
# the flattened 2D image of the Bezier ``(u, v)`` parameter domain
# (ADR-0025 §Context); the strip is drawn on a FIXED flat quad — the same
# planar 4x4 control grid + 20x20 tessellation the v1 monolith
# ``vtkSlicerBezierSurfaceRepresentation3D`` poses its ``BezierPlane`` from
# — NOT the data node's 3D surface.  The data node feeds the distance-map
# texture and the ``MatRatio`` squeeze, not this quad's vertices.
_FLATTENED_QUAD_RESOLUTION = (20, 20)
_FLATTENED_QUAD_CONTROL_GRID = tuple(
    (x, row * 40.0, 0.0)
    for row in range(4)
    for x in (-60.0, -20.0, 20.0, 60.0)
)

# Strip marker radius as a fraction of the locator display radius: the
# strip is a dense 2D readout and a full-size disc dominates it, so the
# circle draws smaller than the 3D/slice markers.
_MARKER_RADIUS_FACTOR = 0.6


class FlattenedSurfaceRepresentation:
    """VTK assembly for the resectogram's flattened surface.

    Constructor
    -----------
    ``FlattenedSurfaceRepresentation(renderer=None, *, resection_mapper_2d=None)``

    * ``renderer`` — the ``vtkRenderer`` the resectogram actor is added
      to.  Optional; ``None`` is supported for unit tests (the actor
      exists but is unrendered).
    * ``resection_mapper_2d`` — the custom 2D-mapper INSTANCE (dependency
      injection, ADR-0014 §3).  ``None`` (production) resolves the real
      ``vtkOpenGLResection2DPolyDataMapper``, raising if it is off the
      path.  An injected instance (bare-VTK unit layer, ADR-0008 §2) is
      used as-is.  The flattened-quad source is not affected.

    Public methods
    --------------
    * ``update(display_node, data_node)`` — reads decoration from the
      display node (``ShowResection2D`` / ``MirrorDisplay`` /
      ``EnableFlexibleBoundary`` / ``TextureNumComps`` / ``BlurEnabled``),
      geometry from the data node, recomputes ``MatRatio`` through the
      Algorithm helper, reconciles the resectogram actor, and engages /
      disengages the Gaussian-blur post-pass.  Tolerant of ``None``
      arguments.
    * ``cleanup()`` — detaches the actor from the renderer and releases
      the VTK pipeline.

    Introspection (used by unit tests)
    ----------------------------------
    * ``GetResectionMapper2D()`` / ``GetResectionActor2D()`` — the 2D
      mapper + actor pair, or ``None`` when VTK is absent.
    * ``GetResectogramCamera()`` — the private overlay camera.
    * ``GetMatRatioApplied()`` — last ``MatRatio`` pushed onto the 2D
      mapper, or ``None`` before the first ``update()`` / when the
      mapper does not expose ``SetMatRatio``.
    * ``GetBlurPass()`` / ``GetBlurOverlayRenderer()`` /
      ``IsBlurPassAttached()`` — the Gaussian-blur post-pass, the private
      overlay renderer hosting it, and whether blur is currently engaged.
    """

    def __init__(
        self,
        renderer: Any | None = None,
        *,
        resection_mapper_2d: Any | None = None,
    ) -> None:
        self._renderer: Any | None = None

        self._bezier_plane: Any | None = None
        self._resection_mapper_2d: Any | None = None
        self._resection_actor_2d: Any | None = None
        self._resectogram_camera: Any | None = None

        # Gaussian-blur post-pass (net-new v2.0, on/off toggle, ADR-0013 §6).
        # The blur is a GPU render-pass set DIRECTLY on the resectogram view's
        # renderer (the one this Representation drew the strip into) — it blurs
        # the already-correct flattened image.  An earlier private-overlay-
        # renderer variant (to dodge ``qMRMLThreeDView`` resetting
        # ``SetPass(nullptr)`` on view-node ModifiedEvent) mis-rendered: the 2D
        # mapper's distance-map texture + shader did not survive being
        # relocated onto a second renderer, so only the grid/border drew.  The
        # dedicated resectogram view has a FIXED camera (no orbit), so its view
        # node is not modified during steady-state display; ``_reconcile_blur_pass``
        # re-sets the pass on every ``update()`` (data/display edit) right
        # before the render, so the clobber does not bite in practice.  Blur-off
        # clears the pass, leaving the non-blur appearance unchanged.
        self._blur_pass: Any | None = None
        self._blur_attached: bool = False

        # The distance-map volume node the bound texture was built from, and
        # the state of its map at that time.  ``None`` until the first
        # ``update()`` with a distance map binds one; used purely as the
        # idempotency key so the texture is rebuilt only when the volume or
        # the map in it changes.  The texture OBJECT itself is owned
        # SOLELY by the 2D mapper's ``vtkSmartPointer`` (C++) — this
        # Representation deliberately keeps NO Python reference to it, so it
        # dies with the mapper at view teardown rather than outliving the
        # C++ pipeline on the Python heap (a vtkDebugLeaks trip).
        self._distance_map_volume: Any | None = None
        self._distance_map_state: tuple | None = None

        # The effective texture component count derived at bind time (the
        # display node's ``TextureNumComps`` when set, else the image's own
        # component count).  ``_apply_display_node`` runs on EVERY update,
        # BEFORE the texture path, and the display field defaults to 0
        # (unset); without this record it would push that 0 over the value
        # the bind derived, and the already-bound short-circuit would never
        # re-push it — comps 0 disables the shader's margin-band branch, so
        # the strip goes grid-only from the second reconcile onwards.
        self._effective_texture_num_comps: int = 0

        # The orchestrating ``vtkMRMLResectionPlanNode`` wrapper, set by the
        # ResectogramPipeline via ``SetResectionPlanNode`` (ADR-0031).  It
        # carries the distance-shading input set the flattened strip reads --
        # the distance-map volume AND the safety / risk margins -- none of
        # which live on the carrier (ADR-0014 §"Fourth layer").
        self._resection_plan_node: Any | None = None

        # Deferred texture-bind retry: a one-shot render-window EndEvent
        # observer re-runs the bind right after a completed render, when the
        # GL context provably exists.  Update()-driven retries alone cannot
        # work -- the render-storm fixes removed the churn dispatches that
        # would have carried them.
        self._texture_retry_window: Any | None = None
        self._texture_retry_tag: Any | None = None
        self._last_update_nodes: tuple = (None, None)
        # Optional callable (the Pipeline's RequestRender) fired after a
        # successful late bind so the freshly textured strip paints without
        # waiting for the next external render.
        self._render_requester: Any | None = None

        # The SHARED ``vtkMRMLParametricSurfaceDisplayNode`` -- the carrier's
        # sibling display aspect carrying the band STYLE (margin colours +
        # InterpolatedMargins).  One source of truth with the 3D surface
        # (Docs/architecture/target-mrml-node-hierarchy.md: the display node
        # carries margin COLORS only; the scalars stay on the plan wrapper).
        self._surface_display_node: Any | None = None

        # The cross-view ``vtkMRMLLocatorNode`` (ADR-0025), threaded by the
        # ResectogramPipeline like the plan node; drives the 2D mapper's
        # uLocatorPosition / uLocatorRadius marker uniforms.
        self._locator_node: Any | None = None

        # Last MatRatio pushed onto the 2D mapper.  ``None`` until the
        # first ``update()`` runs OR the mapper does not expose
        # ``SetMatRatio`` (generic-mapper fallback path).
        self._mat_ratio_applied: tuple[float, float] | None = None

        # Memoised input — same idempotency strategy as
        # ConfirmedRepresentation.
        self._last_surface_signature: tuple | None = None
        self._input_refresh_count: int = 0

        self._build_vtk_pipeline(resection_mapper_2d)

        if renderer is not None:
            self.SetRenderer(renderer)

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def SetRenderer(self, renderer: Any | None) -> None:
        """Attach the resectogram actor to ``renderer``."""
        if self._renderer is not None and self._renderer is not renderer:
            self._detach_blur_pass(self._renderer)
            self._detach_actors(self._renderer)
        self._renderer = renderer
        if renderer is not None:
            self._attach_actors(renderer)

    def GetRenderer(self) -> Any | None:
        return self._renderer

    def SetResectionPlanNode(self, plan_node: Any | None) -> None:  # noqa: N802 - VTK verb
        """Attach the orchestrating ``vtkMRMLResectionPlanNode`` wrapper.

        The ResectogramPipeline calls this before ``update()`` so the flattened
        strip can read its distance-shading input set -- the distance-map volume
        AND the safety / risk margins -- off the wrapper (ADR-0031), mirroring
        the 3D ``BezierPlanningRepresentation``.  ``None`` clears it (the
        no-distance-map fallback).
        """
        self._resection_plan_node = plan_node

    def SetSurfaceDisplayNode(self, display_node: Any | None) -> None:  # noqa: N802 - VTK verb
        """Attach the shared ``vtkMRMLParametricSurfaceDisplayNode``.

        The ResectogramPipeline resolves the carrier's parametric-surface
        display aspect and threads it here so the strip's band STYLE (margin
        colours + InterpolatedMargins) reads from the SAME node the 3D
        ``BezierPlanningRepresentation`` reads -- 2D and 3D bands can never
        diverge.  ``None`` clears it; the 2D mapper's compiled-in defaults
        then stand untouched.
        """
        self._surface_display_node = display_node

    def SetRenderRequester(self, requester: Any | None) -> None:  # noqa: N802 - VTK verb
        """Coalesced-render callback fired after a successful late texture bind."""
        self._render_requester = requester

    def SetLocatorNode(self, locator_node: Any | None) -> None:  # noqa: N802 - VTK verb
        """Attach the cross-view locator node (ADR-0025); ``None`` clears."""
        self._locator_node = locator_node

    def _apply_locator(self) -> None:
        """Drive the strip's circle marker from the locator state.

        The SHADER disc is kept OFF for the strip (radius 0 on the 2D
        mapper): it tests the REAL 3D surface positions, so the (u, v)
        flattening rendered it distorted.  Instead a world-space circle
        actor sits at the picked (u, v) on the flat quad -- round by
        construction, rescaled by the camera on zoom/pan, with the
        MatRatio squeeze applied to its centre about the camera focal
        point (the ratio scales clip-space offsets).  Visibility follows
        the locator display's gesture-scoped switch.

        BOTH marker inputs live on the locator node (ADR-0025: the node
        is the locator-state carrier): the gesture-scoped display
        Visibility AND the picked ``(u, v)`` (``GetPickedUV``; any
        negative component is the "no pick yet" sentinel).
        """
        mapper = self._resection_mapper_2d
        if mapper is not None:
            set_radius = getattr(mapper, "SetLocatorRadius", None)
            if set_radius is not None:
                set_radius(0.0)  # the distorted shader disc stays off

        node = self._locator_node
        display_node = node.GetDisplayNode() if node is not None else None
        visible = (
            bool(display_node.GetVisibility()) if display_node is not None else False
        )
        uv = None
        if node is not None:
            picked = node.GetPickedUV()
            if picked is not None and picked[0] >= 0.0 and picked[1] >= 0.0:
                uv = (float(picked[0]), float(picked[1]))
        if not visible or uv is None or self._bezier_plane is None:
            if self._marker_actor is not None:
                self._marker_actor.SetVisibility(False)
            return
        try:
            self._bezier_plane.Update()
            bounds = self._bezier_plane.GetOutput().GetBounds()
            cx = bounds[0] + (bounds[1] - bounds[0]) * uv[0]
            cy = bounds[2] + (bounds[3] - bounds[2]) * uv[1]
            ratio = self._mat_ratio_applied or (1.0, 1.0)
            camera = self._resectogram_camera
            focal = camera.GetFocalPoint() if camera is not None else (0.0, 0.0, 0.0)
            cx = focal[0] + (cx - focal[0]) * float(ratio[0])
            cy = focal[1] + (cy - focal[1]) * float(ratio[1])
            radius = display_node.GetRadius() if display_node is not None else 2.0
            self._marker_source.SetRadius(float(radius) * _MARKER_RADIUS_FACTOR)
            # Slightly proud of the quad so the circle wins the z-fight.
            self._marker_source.SetCenter(cx, cy, 0.5)
            self._marker_actor.SetVisibility(True)
        except Exception:  # pragma: no cover - defensive
            self._marker_actor.SetVisibility(False)

    def update(self, display_node: Any | None, data_node: Any | None) -> None:
        """Reconcile the resectogram against the current display + data nodes.

        Tolerant of ``None`` arguments — when either node is missing the
        actor falls back to invisible / default state.
        """
        self._last_update_nodes = (display_node, data_node)
        self._apply_display_node(display_node)
        self._apply_data_node(display_node, data_node)
        self._apply_locator()
        self._pose_overlay_camera(display_node)
        self._reconcile_blur_pass(display_node)

    def cleanup(self) -> None:
        """Detach actors from the renderer and drop the VTK pipeline."""
        # Drop the distance-map texture off the mapper so the mapper's
        # vtkSmartPointer (the texture's sole owner) releases it (the v1
        # clear-on-teardown discipline; avoids a stale sampler3D bind).
        mapper = self._resection_mapper_2d
        if mapper is not None:
            unbind = getattr(mapper, "SetDistanceMapTextureObject", None)
            if unbind is not None:
                try:
                    unbind(None)
                except Exception:  # pragma: no cover - defensive
                    pass
        self._disarm_texture_retry()
        self._render_requester = None
        self._distance_map_volume = None
        self._distance_map_state = None
        self._effective_texture_num_comps = 0
        self._locator_node = None
        self._surface_display_node = None

        # Detach BEFORE dropping the actor handles: nulling the marker actor
        # first would make _detach_actors skip it and leak it into the
        # renderer on every teardown.
        if self._renderer is not None:
            self._detach_blur_pass(self._renderer)
            self._detach_actors(self._renderer)
            self._renderer = None
        self._marker_actor = None
        self._marker_mapper = None
        self._marker_source = None
        self._bezier_plane = None
        self._resection_mapper_2d = None
        self._resection_actor_2d = None
        self._resectogram_camera = None

        # ``_detach_blur_pass`` above already cleared the pass off the renderer
        # when blur was engaged; drop the pass object too.
        self._blur_pass = None
        self._blur_attached = False

    # ------------------------------------------------------------------ #
    # Introspection — used by the unit-layer tests
    # ------------------------------------------------------------------ #

    def _arm_texture_retry(self) -> None:
        """Observe the render window's EndEvent once to retry the bind."""
        if self._texture_retry_tag is not None:
            return
        render_window = self._render_window()
        if render_window is None or not hasattr(render_window, "AddObserver"):
            return
        self._texture_retry_window = render_window
        self._texture_retry_tag = render_window.AddObserver(
            "EndEvent", self._on_render_window_end
        )

    def _disarm_texture_retry(self) -> None:
        if self._texture_retry_window is not None and self._texture_retry_tag is not None:
            try:
                self._texture_retry_window.RemoveObserver(self._texture_retry_tag)
            except Exception:  # pragma: no cover - defensive
                pass
        self._texture_retry_window = None
        self._texture_retry_tag = None

    def _on_render_window_end(self, caller: Any, event: Any) -> None:
        """Post-render retry: the context is current, so the upload can run.

        One-shot per arm: disarm first, retry the bind with the last update's
        nodes, re-arm only if still pending (each subsequent render retries
        until the bind lands).  After a successful bind, fire the Pipeline's
        coalesced RequestRender so the textured strip paints immediately.
        """
        del caller, event
        self._disarm_texture_retry()
        display_node, data_node = self._last_update_nodes
        try:
            self._apply_distance_map_texture(display_node, data_node)
        except Exception:  # pragma: no cover - defensive
            return
        if self.IsDistanceMapTexturePending():
            self._arm_texture_retry()
            return
        if self._render_requester is not None:
            try:
                self._render_requester()
            except Exception:  # pragma: no cover - defensive
                pass

    def IsDistanceMapTexturePending(self) -> bool:  # noqa: N802 - VTK verb
        """True while the distance-map texture bind is deferred on GL.

        A resolved wrapper volume with no texture on the mapper means
        ``_apply_distance_map_texture`` hit the not-yet-realized-GL path
        (``_create_distance_map_texture`` returned ``None``).  The Pipeline
        reads this to keep its memo key OPEN so later dispatches retry the
        bind until the render window is live -- otherwise the strip stays
        border-only forever when the view realizes after the last
        key-changing update (the populate-while-collapsed drawer case).
        """
        mapper = self._resection_mapper_2d
        if mapper is None or self._distance_map_volume is None:
            return False
        if getattr(mapper, "SetDistanceMapImageData", None) is not None:
            return False  # C++ render-time upload: the mapper owns readiness
        if getattr(mapper, "SetDistanceMapTextureObject", None) is None:
            return False  # generic-mapper fallback: no texture path at all
        return not self._mapper_has_distance_map_texture(mapper)

    def GetResectionMapper2D(self) -> Any | None:
        return self._resection_mapper_2d

    def GetResectionActor2D(self) -> Any | None:
        return self._resection_actor_2d

    def GetResectogramCamera(self) -> Any | None:
        return self._resectogram_camera

    def GetBezierPlane(self) -> Any | None:
        return self._bezier_plane

    def GetMatRatioApplied(self) -> tuple[float, float] | None:
        return self._mat_ratio_applied

    def GetInputRefreshCount(self) -> int:
        return self._input_refresh_count

    def GetBlurPass(self) -> Any | None:
        """The ``vtkGaussianBlurPass``, or ``None`` before it is built."""
        return self._blur_pass

    def IsBlurPassAttached(self) -> bool:
        """Whether the blur pass is currently set on the renderer.

        The blur invariant the arena + unit layers pin: blur is engaged when
        ``BlurEnabled`` is true and disengaged when false.
        """
        return self._blur_attached

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #

    def _build_vtk_pipeline(self, resection_mapper_2d: Any | None) -> None:
        """Construct the flattened-quad source, 2D mapper, actor + camera.

        The 2D mapper is injected, not silently discovered (ADR-0014 §3): a
        ``None`` argument (production) resolves the real relocated
        ``vtkOpenGLResection2DPolyDataMapper``, raising if it is off the path;
        an injected instance (bare-VTK unit layer, ADR-0008 §2) is used as-is.

        The flattened-quad source is NOT custom: ``vtkBezierSurfaceSource`` is
        preferred but degrades to base VTK's ``vtkPlaneSource`` (always
        present), so it keeps its resolve-or-fallback shape.
        """
        self._bezier_plane = _make_flattened_quad_source()
        _initialise_flattened_quad(self._bezier_plane)

        mapper = (
            resection_mapper_2d
            if resection_mapper_2d is not None
            else _make_resection_mapper_2d()
        )
        if self._bezier_plane is not None and hasattr(mapper, "SetInputConnection"):
            mapper.SetInputConnection(self._bezier_plane.GetOutputPort())
        self._resection_mapper_2d = mapper

        self._resection_actor_2d = vtk.vtkActor()
        self._resection_actor_2d.SetMapper(self._resection_mapper_2d)
        self._resection_actor_2d.SetVisibility(False)

        self._resectogram_camera = vtk.vtkCamera()

        # Locator marker: a WORLD-SPACE circle on the flat quad (replaces
        # the shader disc for the strip -- the disc is round on the 3D
        # surface, so the (u, v) flattening rendered it distorted).  A
        # world actor rides the camera, so zoom/pan rescale it with the
        # strip; the MatRatio squeeze is applied to its CENTER about the
        # camera focal point (the ratio scales clip-space offsets).
        self._marker_source = vtk.vtkRegularPolygonSource()
        self._marker_source.SetNumberOfSides(32)
        self._marker_source.SetNormal(0.0, 0.0, 1.0)
        self._marker_source.SetRadius(2.0)
        # OUTLINE circle, not filled: the marker must not occlude the
        # distance-shading content it points at.
        self._marker_source.GeneratePolygonOff()
        self._marker_source.GeneratePolylineOn()
        self._marker_mapper = vtk.vtkPolyDataMapper()
        self._marker_mapper.SetInputConnection(self._marker_source.GetOutputPort())
        self._marker_actor = vtk.vtkActor()
        self._marker_actor.SetMapper(self._marker_mapper)
        self._marker_actor.GetProperty().SetColor(1.0, 0.0, 0.0)
        self._marker_actor.GetProperty().SetLineWidth(2.0)
        self._marker_actor.SetVisibility(False)

    def _attach_actors(self, renderer: Any) -> None:
        if self._resection_actor_2d is not None and hasattr(renderer, "AddActor"):
            renderer.AddActor(self._resection_actor_2d)
        if self._marker_actor is not None and hasattr(renderer, "AddActor"):
            renderer.AddActor(self._marker_actor)

    def _detach_actors(self, renderer: Any) -> None:
        if self._resection_actor_2d is not None and hasattr(renderer, "RemoveActor"):
            try:
                renderer.RemoveActor(self._resection_actor_2d)
            except Exception:  # pragma: no cover - defensive
                pass
        if self._marker_actor is not None and hasattr(renderer, "RemoveActor"):
            try:
                renderer.RemoveActor(self._marker_actor)
            except Exception:  # pragma: no cover - defensive
                pass

    def _apply_display_node(self, display_node: Any | None) -> None:
        """Push resectogram decoration fields onto the 2D mapper + actor."""
        show_2d = _safe_get_bool(display_node, "GetShowResection2D", default=False)
        texture_num_comps = _safe_get_int(
            display_node, "GetTextureNumComps", default=0
        )
        if texture_num_comps <= 0:
            # Display field unset (the default): fall back to the effective
            # count derived at bind time so a routine reconcile does not
            # clobber it (see ``_effective_texture_num_comps``).
            texture_num_comps = self._effective_texture_num_comps

        if self._resection_actor_2d is not None:
            self._resection_actor_2d.SetVisibility(bool(show_2d))

        mapper = self._resection_mapper_2d
        if mapper is not None:
            setter = getattr(mapper, "SetTextureNumComps", None)
            if setter is not None:
                setter(texture_num_comps)
            # The transection contour (the black parenchyma-boundary
            # iso-line) is informational, not a margin -- surgeon-toggled
            # via the display node so the strip shows exactly the two
            # configured margin bands when it is off.
            set_transection = getattr(mapper, "SetShowTransectionContour", None)
            if set_transection is not None:
                set_transection(
                    _safe_get_bool(
                        display_node, "GetShowTransectionContour", default=True
                    )
                )

    def _apply_data_node(
        self, display_node: Any | None, data_node: Any | None
    ) -> None:
        """Push the real surface onto the 2D mapper, then recompute the
        anisotropic ``MatRatio`` via the Algorithm helper.

        The data node's evaluated Bezier surface ``S(u, v)`` is pushed onto
        the 2D mapper's input as the ``"BSPoints"`` point-data array (the
        ``vertexMCBS`` shader attribute), so the flattened image samples the
        distance field at the REAL surface position — coherent with the 3D
        view and reactive to control-point edits (ADR-0025 §Context).  When
        the data node exposes only an explicit sampled-surface points object
        (the unit-test stub path), that is used directly.

        The ``MatRatio`` math is NOT re-derived here — it is routed
        through the extracted pure-VTK ``vtkLiverResectogramAspectRatio``
        helper (ADR-0015 §1), with ``flexibleBoundary`` taken from the
        display node's ``EnableFlexibleBoundary`` field.
        """
        flexible = _safe_get_bool(
            display_node, "GetEnableFlexibleBoundary", default=False
        )

        # Prefer an explicit sampled-surface points object (unit-test stub);
        # otherwise evaluate S(u, v) from the data node's Bezier control
        # points (the real markups-node path inside Slicer).
        sampled = _safe_get_sampled_surface(data_node)
        if sampled is None:
            sampled = self._evaluate_surface_points(data_node)

        signature = _surface_signature(sampled, flexible)
        if signature != self._last_surface_signature:
            self._last_surface_signature = signature
            self._input_refresh_count += 1

        self._push_surface_onto_mapper_input(sampled)
        self._apply_mat_ratio(sampled, flexible)
        self._apply_distance_map_texture(display_node, data_node)

    def _evaluate_surface_points(self, data_node: Any | None) -> Any | None:
        """Return the data node's evaluated Bezier surface ``S(u, v)`` points.

        Reads the markups node's 16 control points and feeds a
        ``vtkBezierSurfaceSource`` at the flattened quad's resolution so the
        evaluated grid aligns vertex-for-vertex with the quad the 2D mapper
        renders (the v1 ``BezierSurfaceSource`` feed).  Returns ``None`` when
        VTK / the source is unavailable, the data node carries no control
        points, or the legacy 16-point grid is not yet complete — the caller
        then degrades to the prior fixed-quad fallback (no crash).
        """
        if data_node is None:
            return None

        control_points = _read_control_points(data_node)
        if control_points is None:
            return None

        source = _make_flattened_quad_source()
        set_resolution = getattr(source, "SetResolution", None)
        set_control_points = getattr(source, "SetControlPoints", None)
        if set_resolution is None or set_control_points is None:
            return None  # generic vtkPlaneSource fallback — no Bezier eval
        try:
            set_resolution(*_FLATTENED_QUAD_RESOLUTION)
            set_control_points(control_points)
            source.Update()
            output = source.GetOutput()
            points = output.GetPoints()
        except Exception:  # pragma: no cover - defensive
            return None
        if points is None or points.GetNumberOfPoints() == 0:
            return None
        return points

    def _push_surface_onto_mapper_input(self, sampled: Any | None) -> None:
        """Push ``sampled`` onto the 2D mapper input as the ``"BSPoints"`` array.

        Adds (or replaces) the ``"BSPoints"`` point-data array on the
        flattened quad's output — the mapper's optional ``vertexMCBS``
        attribute (the REAL surface ``S(u, v)`` positions).  The mapper
        transforms these through ras→ijk→texture to sample the distance
        field at the real surface, making the flattened image coherent with
        the 3D surface (the v1
        ``BezierPlane->GetPointData()->AddArray(BezierSurfaceSourcePoints)``
        feed).  No-op when the quad source, the sampled surface, or the
        point-data array (the bare-VTK stub-points path) is unavailable — the
        mapper then falls back to the flat quad's own vertices.
        """
        plane = self._bezier_plane
        if plane is None or sampled is None:
            return
        get_data = getattr(sampled, "GetData", None)
        if get_data is None:
            return  # stub points object (unit tests) — no vtkPoints array
        try:
            if hasattr(plane, "Update"):
                plane.Update()
            output = plane.GetOutput()
            point_data = output.GetPointData()
            surface_array = get_data()
        except Exception:  # pragma: no cover - defensive
            return
        if point_data is None or surface_array is None:
            return
        # ``AddArray`` replaces an existing same-named array, so naming the
        # surface array "BSPoints" and adding it both installs and refreshes
        # the mapper's optional vertexMCBS attribute on every update.
        surface_array.SetName("BSPoints")
        point_data.AddArray(surface_array)

    def _apply_mat_ratio(self, sampled: Any | None, flexible: bool) -> None:
        """Compute + push the resectogram aspect-ratio scaling.

        Delegates the arc-length math to
        ``vtkLiverResectogramAspectRatio::ComputeAspectRatio`` (Algorithm
        library) — the skeleton must not re-derive the v1 ``Ratio(bool)``
        computation.  When the helper or the sampled surface is
        unavailable (bare-VTK pytest path), falls back to the isotropic
        ``{1, 1}`` so the actor still has a defined scaling.
        """
        mapper = self._resection_mapper_2d
        if mapper is None:
            return
        setter = getattr(mapper, "SetMatRatio", None)
        if setter is None:
            return

        ratio = self._compute_aspect_ratio(sampled, flexible)
        if ratio is None:
            return
        setter(list(ratio))
        self._mat_ratio_applied = (float(ratio[0]), float(ratio[1]))

    def _apply_resection_margins(self, mapper: Any) -> None:
        """Thread the wrapper's resection / uncertainty margins onto the mapper.

        Per ADR-0031 the safety + risk margins are path-specific inputs carried
        by the ``vtkMRMLResectionPlanNode`` wrapper, alongside the distance-map
        volume, as one distance-shading input set.  Ports the margin block of
        the 3D ``BezierPlanningRepresentation._apply_resection_plan``: push
        ``GetSafetyMargin`` -> ``SetResectionMargin`` and ``GetRiskMargin``
        -> ``SetUncertaintyMargin``.  A no-op when no plan is wired or on the
        generic fallback mapper (the getattr guards).
        """
        plan = self._resection_plan_node
        if plan is None:
            return
        safety = getattr(plan, "GetSafetyMargin", None)
        risk = getattr(plan, "GetRiskMargin", None)
        set_resection = getattr(mapper, "SetResectionMargin", None)
        set_uncertainty = getattr(mapper, "SetUncertaintyMargin", None)
        if safety is not None and set_resection is not None:
            set_resection(float(safety()))
        if risk is not None and set_uncertainty is not None:
            set_uncertainty(float(risk()))

    def _apply_band_style(self, mapper: Any) -> None:
        """Thread the shared display node's band STYLE onto the 2D mapper.

        Margin COLOURS + the InterpolatedMargins flag live on the carrier's
        ``vtkMRMLParametricSurfaceDisplayNode`` -- the same node the 3D
        ``BezierPlanningRepresentation`` reads -- so both views classify their
        bands with identical style from one source of truth
        (Docs/architecture/target-mrml-node-hierarchy.md).  A no-op when no
        display node is wired: the mapper's compiled-in defaults stand, so
        carriers without the parametric aspect keep the historic appearance.
        """
        display = self._surface_display_node
        if display is None:
            return
        _push_color3(
            mapper,
            "SetResectionMarginColor",
            getattr(display, "GetResectionMarginColor", None),
        )
        _push_color3(
            mapper,
            "SetUncertaintyMarginColor",
            getattr(display, "GetUncertaintyMarginColor", None),
        )
        _push_bool(
            mapper,
            "SetInterpolatedMargins",
            getattr(display, "GetInterpolatedMargins", None),
        )

    def _apply_distance_map_texture(
        self, display_node: Any | None, data_node: Any | None
    ) -> None:
        """Bind the distance-map 3D texture + ras/ijk matrices on the mapper.

        Ports the v1 monolith
        ``vtkSlicerBezierSurfaceRepresentation3D::CreateAndTransferDistanceMapTexture``
        and the ras/ijk matrix feed (severed by the T3-e rewrite): the
        flattened ``(u, v)`` quad samples the distance field through the
        mapper's ``sampler3D`` to paint the projected margin band
        (ADR-0025 §Context).  Without this only the wireframe grid +
        coloured border draw.

        Re-binds only when the distance-map volume changes (idempotent
        per ADR-0013 §3) and degrades safely: no distance map, no mapper
        ``SetDistanceMapTextureObject``, no renderer/GL context, or no
        ``TextureObject`` helper all leave the grid/border render intact
        and drop any stale texture from the mapper rather than sampling a
        volume that is gone.
        """
        mapper = self._resection_mapper_2d
        if mapper is None:
            return

        # Thread the wrapper's resection / uncertainty margins onto the 2D
        # mapper FIRST (ADR-0031): they are valid plan state independent of the
        # distance-map texture (the shader simply has no band to draw until a
        # texture is bound), so they must be set even on the no-distance-map /
        # deferred-GL paths below.  Mirrors BezierPlanningRepresentation.
        self._apply_resection_margins(mapper)
        # Band STYLE (colours + interpolation) rides the same early slot for
        # the same reason: display state, valid without any texture bound.
        self._apply_band_style(mapper)

        bind = getattr(mapper, "SetDistanceMapTextureObject", None)
        if bind is None:
            return  # generic-mapper fallback (bare-VTK path) — no sampler3D

        already_bound = self._mapper_has_distance_map_texture(mapper)
        # Source the distance-map volume from the WRAPPER (ADR-0031), NOT the
        # data node / carrier — the distance map is a wrapper-owned input of
        # the resection plan (ADR-0014 §"Fourth layer").  A ``None`` plan (no
        # owning wrapper) or a ``None`` volume is a real state — the
        # no-distance-map fallback.
        volume = (
            self._resection_plan_node.GetDistanceMapVolumeNode()
            if self._resection_plan_node is not None
            else None
        )
        if has_outdated_layout(volume):
            volume = None
        state = distance_map_state(volume)
        if (
            volume is self._distance_map_volume
            and state == self._distance_map_state
            and already_bound
        ):
            return  # unchanged + already bound — idempotent (ADR-0013 §3)

        image_data = volume.GetImageData() if volume is not None else None
        if image_data is None:
            # No distance map (or no image data): drop any stale texture so
            # the mapper falls back to its no-distance-map path instead of
            # sampling a volume that is gone (the v1 warning branch).
            clear_image = getattr(mapper, "SetDistanceMapImageData", None)
            if clear_image is not None:
                clear_image(None)
            bind(None)
            self._distance_map_volume = volume
            self._effective_texture_num_comps = 0
            return

        # The display node's TextureNumComps defaults to 0 (unset); fall back
        # to the image's own component count so both the upload and the
        # shader's uTextureNumComps branch (>2 selects the multi-channel
        # margin-band path) see the real value.
        num_comps = _safe_get_int(display_node, "GetTextureNumComps", default=0)
        if num_comps <= 0:
            num_comps = image_data.GetNumberOfScalarComponents()

        # PREFERRED PATH: hand the mapper the IMAGE DATA and let it build the
        # texture in C++ inside the render pass (BuildBufferObjects), where
        # the GL context is current by construction -- the
        # vtkOpenGLBezierResectionPolyDataMapper discipline.  Every
        # Python-side upload probe is unreliable (Qt-owned contexts) and the
        # raw upload itself is not Python-expressible, so this path makes the
        # deferral machinery below unnecessary whenever the real mapper is in
        # play.
        set_image = getattr(mapper, "SetDistanceMapImageData", None)
        if set_image is not None:
            set_image(image_data)
            if state != self._distance_map_state:
                # The mapper uploads the texture only when it is modified
                # itself, and does not notice new values in the same image.
                mapper.Modified()
            self._distance_map_volume = volume
            self._distance_map_state = state
            self._effective_texture_num_comps = int(num_comps)
            set_comps = getattr(mapper, "SetTextureNumComps", None)
            if set_comps is not None:
                set_comps(int(num_comps))
            self._apply_distance_map_matrices(volume, image_data)
            return

        texture = self._create_distance_map_texture(image_data, num_comps)
        if texture is None:
            # The GL render window is not live yet (texture build deferred):
            # record the SOURCED (wrapper) volume so the sourced layer is
            # observable, leave the texture unbound, and arm a one-shot
            # render-window EndEvent retry -- the only moment a context
            # provably exists (update-driven retries have no dispatch
            # vehicle since the render-churn storm fixes).
            bind(None)
            self._distance_map_volume = volume
            self._effective_texture_num_comps = 0
            self._arm_texture_retry()
            return

        # Hand the texture to the mapper's vtkSmartPointer and drop the
        # local reference: the mapper is now its sole owner (no Python
        # attribute survives to outlive the C++ teardown).
        self._distance_map_volume = volume
        self._distance_map_state = state
        bind(texture)
        # Record the effective count so ``_apply_display_node`` (which runs
        # first on every later update, off the display's unset-0 default)
        # does not clobber it once the already-bound short-circuit engages.
        self._effective_texture_num_comps = int(num_comps)
        set_comps = getattr(mapper, "SetTextureNumComps", None)
        if set_comps is not None:
            set_comps(int(num_comps))
        self._apply_distance_map_matrices(volume, image_data)
        del texture

    def _mapper_has_distance_map_texture(self, mapper: Any) -> bool:
        """Whether the mapper currently holds a distance-map texture object.

        The idempotency probe: the texture object is owned solely by the
        mapper, so "already bound" is read off the mapper rather than a
        Python attribute (which is deliberately not retained).  Tolerant of
        the generic-mapper fallback that lacks the accessor.
        """
        getter = getattr(mapper, "GetDistanceMapTextureObject", None)
        if getter is None:
            return False
        try:
            return getter() is not None
        except Exception:  # pragma: no cover - defensive
            return False

    def _create_distance_map_texture(
        self, image_data: Any, num_comps: int
    ) -> Any | None:
        """Build the 3D distance-map texture object from ``image_data``.

        Mirrors the v1 ``CreateAndTransferDistanceMapTexture`` body: a
        ``vtkMultiTextureObjectHelper`` contexted on the renderer's
        OpenGL render window, clamp-to-border wrapping, linear filtering,
        and ``CreateSeq3DFromRaw`` from the volume's scalar pointer with
        the display node's ``TextureNumComps`` component count.  Returns
        ``None`` (caller drops the texture) when the helper class or the
        render window is unavailable.
        """
        helper_factory = _import_texture_object_helper()
        if helper_factory is None:
            return None
        render_window = self._render_window()
        if render_window is None:
            return None
        # This bind runs OUTSIDE the render pass (Representation.update()), so
        # the GL context must be made current explicitly -- and before the
        # window's first render there is no usable context at all (the
        # vtkOpenGLState texture-format table is empty, so the upload fails
        # noisily).  Realization gate: ``GetNeverRendered()`` -- true until
        # the window's first real render pass, after which a context exists.
        # NEITHER GetInitialized() NOR IsCurrent() is a usable gate here: a
        # Qt-managed vtkGenericOpenGLRenderWindow never sets the former and
        # reports the latter False even with a live Qt-owned context (Qt6),
        # so both defer FOREVER on a realized window.
        never_rendered = getattr(render_window, "GetNeverRendered", None)
        if never_rendered is not None and never_rendered():
            return None
        make_current = getattr(render_window, "MakeCurrent", None)
        if make_current is not None:
            try:
                make_current()
            except Exception:  # pragma: no cover - defensive
                return None
        # The display node's TextureNumComps defaults to 0 (unset) and the
        # workflow never writes it; a 0-component upload fails format
        # resolution deterministically.  The image knows its own count.
        if int(num_comps) <= 0:
            num_comps = image_data.GetNumberOfScalarComponents()
        try:
            texture = helper_factory()
            texture.SetContext(render_window)
            clamp = getattr(texture, "ClampToBorder", None)
            linear = getattr(texture, "Linear", None)
            if clamp is not None:
                texture.SetWrapS(clamp)
                texture.SetWrapT(clamp)
                texture.SetWrapR(clamp)
            if linear is not None:
                texture.SetMinificationFilter(linear)
                texture.SetMagnificationFilter(linear)
            texture.SetBorderColor(1000.0, 1000.0, 0.0, 0.0)
            dimensions = image_data.GetDimensions()
            # A VTK upload failure is NOT a Python exception: check the
            # boolean result.  Handing a failed texture to the caller binds
            # it, and the already-bound idempotency guard then blocks every
            # retry -- the resectogram stays white for the session.
            if not texture.CreateSeq3DFromRaw(
                dimensions[0],
                dimensions[1],
                dimensions[2],
                int(num_comps),
                vtk.VTK_FLOAT,
                image_data.GetScalarPointer(),
                0,
            ):
                return None
        except Exception:  # pragma: no cover - defensive
            return None
        return texture

    def _apply_distance_map_matrices(self, volume: Any, image_data: Any) -> None:
        """Push the ras→ijk + ijk→texture transposed matrices on the mapper.

        The v1 feed: the volume's RAS→IJK matrix (transposed for the
        shader's column-major uniform) maps the flattened quad's RAS
        position into the distance-map voxel grid, and a per-dimension
        ``1/N`` scale (transposed) normalises voxel indices into the
        ``[0, 1]`` texture domain the ``sampler3D`` reads.  No-op when the
        mapper lacks the transposed-matrix setters.
        """
        mapper = self._resection_mapper_2d
        set_ras = getattr(mapper, "SetRasToIjkMatrixT", None)
        set_ijk = getattr(mapper, "SetIjkToTextureMatrixT", None)
        if set_ras is None or set_ijk is None:
            return
        try:
            ras_to_ijk_t = vtk.vtkMatrix4x4()
            volume.GetRASToIJKMatrix(ras_to_ijk_t)
            ras_to_ijk_t.Transpose()

            dimensions = image_data.GetDimensions()
            scaling = vtk.vtkTransform()
            scaling.Scale(
                1.0 / dimensions[0], 1.0 / dimensions[1], 1.0 / dimensions[2]
            )
            ijk_to_texture_t = vtk.vtkMatrix4x4()
            scaling.GetTranspose(ijk_to_texture_t)
        except Exception:  # pragma: no cover - defensive
            return
        set_ras(ras_to_ijk_t)
        set_ijk(ijk_to_texture_t)

    def _render_window(self) -> Any | None:
        """Return the renderer's OpenGL render window, or ``None``.

        The ``vtkMultiTextureObjectHelper`` must be contexted on a live
        GL render window before ``CreateSeq3DFromRaw`` allocates the GPU
        texture.  Returns ``None`` (no renderer, or the renderer has no
        window yet) so the texture build is skipped until a window exists.
        """
        renderer = self._renderer
        if renderer is None or not hasattr(renderer, "GetRenderWindow"):
            return None
        try:
            return renderer.GetRenderWindow()
        except Exception:  # pragma: no cover - defensive
            return None

    def _compute_aspect_ratio(
        self, sampled: Any | None, flexible: bool
    ) -> tuple[float, float] | None:
        """Return ``{su, sv}`` via the Algorithm helper, or ``{1, 1}``.

        Not-flexible (or missing sampled surface) short-circuits to the
        isotropic ``{1, 1}`` — matching the v1 ``Ratio`` else-branch — so
        no ``vtkPoints`` is required for that path.
        """
        if not flexible or sampled is None:
            return (1.0, 1.0)

        helper = _import_aspect_ratio_helper()
        if helper is None:
            return (1.0, 1.0)

        samples_u, samples_v = _sampled_surface_resolution(sampled)
        ratio_out = [0.0, 0.0]
        try:
            helper.ComputeAspectRatio(sampled, samples_u, samples_v, True, ratio_out)
        except Exception:  # pragma: no cover - defensive
            return (1.0, 1.0)
        return (float(ratio_out[0]), float(ratio_out[1]))

    def _pose_overlay_camera(self, display_node: Any | None) -> None:
        """Pose the resectogram's private overlay camera.

        Reproduces the v1 ``ResectogramPlaneCenter`` pose: looks straight
        down the flattened quad from its centre, with ``MirrorDisplay``
        flipping the camera's z sign so the resectogram can be presented
        mirrored to a partner display (ADR-0025 §Context).  No-op when the
        camera or the quad source is unavailable (bare-VTK pytest path).
        """
        camera = self._resectogram_camera
        plane = self._bezier_plane
        if camera is None or plane is None:
            return
        if not hasattr(camera, "SetPosition"):
            return

        bounds = _quad_source_bounds(plane)
        if bounds is None:
            return

        mirror = _safe_get_bool(display_node, "GetMirrorDisplay", default=False)
        z_sign = 1.0 if mirror else -1.0

        center_x = (bounds[0] + bounds[1]) / 2.0
        center_y = (bounds[2] + bounds[3]) / 2.0
        center_z = z_sign * 100.0

        camera.SetPosition(center_x, center_y, center_z * 3.0)
        camera.SetFocalPoint(center_x, center_y, center_z)

    # ------------------------------------------------------------------ #
    # Gaussian-blur post-pass (ADR-0013 §6 — net-new v2.0 on/off toggle).
    # ------------------------------------------------------------------ #

    def _reconcile_blur_pass(self, display_node: Any | None) -> None:
        """Engage / disengage the Gaussian-blur post-pass per ``BlurEnabled``.

        The blur is a GPU render-pass on a renderer the Representation owns
        (ADR-0013 §6) — NOT pure-VTK math, so it stays here rather than in the
        Algorithm library (ADR-0015 §1, which has no GL context).  Live
        toggle: this runs on every ``update()`` so a ``BlurEnabled`` flip
        reconciles the pass without rebuilding the assembly — the
        ``vtkSetMacro(BlurEnabled, bool)`` ``Modified()`` advances the display
        node's MTime, which ``ResectogramPipeline.UpdatePipeline`` already
        keys on, so no new observer is needed.  No-op when VTK or the renderer
        is unavailable (bare-VTK pytest path).
        """
        renderer = self._renderer
        if renderer is None:
            return
        if not hasattr(renderer, "SetPass"):
            return

        enabled = _safe_get_bool(display_node, "GetBlurEnabled", default=False)
        radius = _safe_get_float(display_node, "GetBlurRadius", default=2.0)

        if enabled:
            self._attach_blur_pass(renderer, radius)
        else:
            self._detach_blur_pass(renderer)

    def _attach_blur_pass(self, renderer: Any, radius: float) -> None:
        """Set the ``vtkGaussianBlurPass`` on the resectogram view's renderer.

        The pass (wrapping a ``vtkRenderStepsPass`` delegate) blurs the strip
        the Representation already drew into ``renderer`` — no actor is moved,
        so the textured distance-map band + grid + border all blur together
        (relocating the actor onto a second renderer dropped the mapper's
        distance-map texture, leaving only the grid).  Idempotent: re-engaging
        reuses the same pass object and just re-sets it (cheap, and re-asserts
        the pass should ``qMRMLThreeDView`` have cleared it on a view edit).
        """
        if self._blur_pass is None:
            self._blur_pass = _make_gaussian_blur_pass()
            if self._blur_pass is None:
                return
        _apply_blur_radius(self._blur_pass, radius)
        try:
            renderer.SetPass(self._blur_pass)
        except Exception:  # pragma: no cover - defensive
            return
        self._blur_attached = True

    def _detach_blur_pass(self, renderer: Any) -> None:
        """Clear the blur pass off the renderer (restore the forward path).

        Leaves the non-blur appearance identical to a path that never engaged
        blur.  A no-op when blur was never engaged.
        """
        if not self._blur_attached:
            return
        if renderer is not None and hasattr(renderer, "SetPass"):
            try:
                renderer.SetPass(None)
            except Exception:  # pragma: no cover - defensive
                pass
        self._blur_attached = False


# --------------------------------------------------------------------------- #
# Helpers — small, self-contained per ADR-0013 §6 (Representations are
# independently importable).
# --------------------------------------------------------------------------- #


def _make_flattened_quad_source() -> Any | None:
    """Return the flattened-quad source feeding the 2D mapper.

    Prefers the ``vtkBezierSurfaceSource`` the v1 monolith uses for the
    ``BezierPlane`` (reachable in a Slicer process); falls back to a
    generic ``vtkPlaneSource`` so the skeleton stays importable.
    """
    factory = getattr(vtk, "vtkBezierSurfaceSource", None)
    if factory is None:
        try:  # pragma: no cover — exercised inside Slicer
            from slicer import vtkBezierSurfaceSource as factory  # type: ignore[no-redef]
        except Exception:
            factory = None
    if factory is not None:
        return factory()
    return vtk.vtkPlaneSource()


def _initialise_flattened_quad(plane: Any | None) -> None:
    """Tessellate the fixed flattened-domain quad on ``plane``.

    Feeds the planar 4x4 control grid + 20x20 resolution the v1 monolith
    poses ``BezierPlane`` from, then runs the source so its output carries
    the strip geometry the 2D mapper renders.  A no-op on the generic
    ``vtkPlaneSource`` fallback (which lacks ``SetControlPoints``); that
    source already emits a unit quad sufficient for the bare-VTK unit
    tests, which do not assert lit pixels.
    """
    if plane is None:
        return
    set_resolution = getattr(plane, "SetResolution", None)
    set_control_points = getattr(plane, "SetControlPoints", None)
    if set_resolution is None or set_control_points is None:
        return
    set_resolution(*_FLATTENED_QUAD_RESOLUTION)
    points = vtk.vtkPoints()
    for x, y, z in _FLATTENED_QUAD_CONTROL_GRID:
        points.InsertNextPoint(x, y, z)
    set_control_points(points)
    if hasattr(plane, "Update"):
        plane.Update()


def _quad_source_bounds(plane: Any) -> tuple | None:
    """Return the flattened quad's ``(xmin, xmax, ymin, ymax, zmin, zmax)``.

    Updates the source pipeline first (the v1 ``ResectogramPlaneCenter``
    reads ``BezierPlane->GetOutput()->GetBounds()``).  Returns ``None``
    defensively when the source does not expose a bounded output.
    """
    try:
        if hasattr(plane, "Update"):
            plane.Update()
        output = plane.GetOutput()
        bounds = output.GetBounds()
    except Exception:  # pragma: no cover - defensive
        return None
    if bounds is None or len(bounds) < 6:
        return None
    return tuple(float(b) for b in bounds)


def _make_resection_mapper_2d() -> Any:
    """Return the resectogram's 2D mapper instance, or raise.

    Resolves the relocated ``vtkOpenGLResection2DPolyDataMapper``
    (``LiverResections/VTKWidgets/``, reachable in a Slicer process).
    Raises ``RuntimeError`` when it is off the path — a real
    misconfiguration in production (ADR-0014 §3) must fail loudly rather
    than degrade to a shader-less generic mapper.  Bare-VTK unit tests
    (ADR-0008 §2) avoid this path by injecting a mapper instance instead.
    """
    factory = _import_wrapped_class("vtkOpenGLResection2DPolyDataMapper")
    if factory is None:
        raise RuntimeError(
            "vtkOpenGLResection2DPolyDataMapper is not reachable from the "
            "'vtk' or 'slicer' namespace.  It is a wrapped-C++ class relocated "
            "to LiverResections/VTKWidgets/ (ADR-0014 §3) and available only "
            "inside a launched Slicer with the module loaded.  Inject a mapper "
            "instance for bare-VTK unit tests (ADR-0008 §2)."
        )
    return factory()


def _make_gaussian_blur_pass() -> Any | None:
    """Return a ``vtkGaussianBlurPass`` wrapping the default forward pass.

    The standard VTK render-pass composition: a ``vtkRenderStepsPass`` (the
    default sequence a renderer runs) becomes the blur pass's delegate, so the
    resectogram strip is rendered first and the Gaussian blur is applied to
    the result.  Returns ``None`` when either render-pass class is unavailable
    (older VTK / bare environment), leaving the renderer on its default
    forward pass.
    """
    blur_factory = getattr(vtk, "vtkGaussianBlurPass", None)
    steps_factory = getattr(vtk, "vtkRenderStepsPass", None)
    if blur_factory is None or steps_factory is None:
        return None
    blur_pass = blur_factory()
    delegate = steps_factory()
    if hasattr(blur_pass, "SetDelegatePass"):
        blur_pass.SetDelegatePass(delegate)
    return blur_pass


def _apply_blur_radius(blur_pass: Any, radius: float) -> None:
    """Push the kernel extent onto the blur pass, if it is configurable.

    ``vtkGaussianBlurPass`` derives its kernel from the framebuffer it renders
    into and does not expose a public radius setter on every VTK version; the
    radius is consumed where the API allows it (best-effort) and otherwise
    ignored.  The load-bearing visible difference is the on/off toggle, not
    the radius — ``BlurRadius`` stays a dormant display-node field.
    """
    if blur_pass is None:
        return
    setter = getattr(blur_pass, "SetKernelRadius", None) or getattr(
        blur_pass, "SetRadius", None
    )
    if setter is not None:
        try:
            setter(float(radius))
        except Exception:  # pragma: no cover - defensive
            pass


def _import_wrapped_class(name: str) -> Any | None:
    """Return a wrapped VTK/Slicer class by name, or ``None``.

    Reachable from a Slicer process via the ``vtk`` or ``slicer``
    namespace; returns ``None`` in a bare-VTK pytest run where the wrapped
    class is not importable, so the calling branch degrades gracefully.
    """
    factory = getattr(vtk, name, None)
    if factory is not None:
        return factory
    try:  # pragma: no cover — exercised inside Slicer
        import slicer  # type: ignore[import-not-found]

        return getattr(slicer, name, None)
    except Exception:
        return None


def _import_aspect_ratio_helper() -> Any | None:
    """Return the ``vtkLiverResectogramAspectRatio`` helper class, or ``None``.

    Named seam (unit tests monkeypatch it to inject a stub helper) over
    the generic ``_import_wrapped_class``.
    """
    return _import_wrapped_class("vtkLiverResectogramAspectRatio")


def _import_texture_object_helper() -> Any | None:
    """Return the ``vtkMultiTextureObjectHelper`` class, or ``None``.

    The helper (``LiverResections/VTKWidgets/``) wraps ``vtkTextureObject``
    with the ``CreateSeq3DFromRaw`` upload the resectogram distance map
    needs.  A named seam over ``_import_wrapped_class`` for symmetry with
    the aspect-ratio helper.
    """
    return _import_wrapped_class("vtkMultiTextureObjectHelper")


def _sampled_surface_resolution(sampled: Any) -> tuple[int, int]:
    """Best-effort ``(samplesU, samplesV)`` for a sampled surface grid.

    The v1 ``Ratio`` walks a 20×20 sampled grid; default to that when the
    points object does not carry an explicit resolution.
    """
    default = 20
    try:
        n = int(sampled.GetNumberOfPoints())
    except Exception:
        return (default, default)
    if n <= 0:
        return (default, default)
    side = int(round(n**0.5))
    if side * side == n:
        return (side, side)
    return (default, default)


def _read_control_points(data_node: Any | None) -> Any | None:
    """Return the data node's Bezier control points as a ``vtkPoints``.

    Reads the v2 ``vtkMRMLBezierSurfaceNode`` carrier's 16-point ``(4, 4)``
    control grid from the flat row-major vector ``GetControlGridVector``
    (length ``3 * 16`` = 48; ADR-0014 §"Fourth layer", ADR-0018 §1).  The v1
    markups control-point API is retired (ADR-0014 §"Dissolution"; ADR-0032
    §"Consequences").  Returns ``None`` when there is no data node or the
    grid is incomplete (< 16 defined points, mid-placement) — the caller
    then keeps the fixed-quad fallback.
    """
    if data_node is None:
        return None
    grid = data_node.GetControlGridVector()
    if len(grid) != 16 * 3:  # the 16-point invariant (the only fed grid)
        return None
    points = vtk.vtkPoints()
    try:
        for index in range(16):
            base = index * 3
            points.InsertNextPoint(
                float(grid[base]), float(grid[base + 1]), float(grid[base + 2])
            )
    except Exception:  # pragma: no cover - defensive
        return None
    return points


def _surface_signature(sampled: Any | None, flexible: bool) -> tuple:
    """Return an idempotency signature for ``sampled`` + ``flexible``.

    For a ``vtkPoints`` surface the signature folds in the point count and
    the coordinate ``MTime`` (a stub points object that lacks ``GetMTime``
    falls back to ``id``), so a control-point edit that re-evaluates the
    surface bumps the signature and the refresh counter — the reactivity the
    pipeline-level ``Modified`` observer triggers a re-``update()`` for.
    """
    if sampled is None:
        return (None, bool(flexible))
    count_getter = getattr(sampled, "GetNumberOfPoints", None)
    mtime_getter = getattr(sampled, "GetMTime", None)
    count = None
    if count_getter is not None:
        try:
            count = int(count_getter())
        except Exception:  # pragma: no cover - defensive
            count = None
    if mtime_getter is not None:
        try:
            return (count, int(mtime_getter()), bool(flexible))
        except Exception:  # pragma: no cover - defensive
            pass
    return (id(sampled), count, bool(flexible))


def _safe_get_sampled_surface(data_node: Any | None) -> Any | None:
    """Return the sampled-surface ``vtkPoints`` off the data node, if any.

    Reads a small set of conventional accessors defensively; returns
    ``None`` when none are present (stub data nodes in unit tests).
    """
    if data_node is None:
        return None
    for name in ("GetSampledSurfacePoints", "GetSurfacePoints"):
        getter = getattr(data_node, name, None)
        if getter is None:
            continue
        try:
            value = getter()
        except Exception:  # pragma: no cover - defensive
            continue
        if value is not None:
            return value
    return None


def _push_color3(mapper: Any, setter_name: str, getter: Any | None) -> None:
    """Read a 3-vector from ``getter`` and push it to ``mapper.<setter_name>``.

    No-op when either side is absent (partial display nodes / the generic
    fallback mapper).  Local twin of the BezierPlanningRepresentation helper
    -- Representations stay independently importable, so no cross-module
    import (module docstring contract).
    """
    if getter is None:
        return
    setter = getattr(mapper, setter_name, None)
    if setter is None:
        return
    try:
        c = getter()
        setter(float(c[0]), float(c[1]), float(c[2]))
    except Exception:  # pragma: no cover - defensive
        pass


def _push_bool(mapper: Any, setter_name: str, getter: Any | None) -> None:
    """Read a bool from ``getter`` and push it to ``mapper.<setter_name>``."""
    if getter is None:
        return
    setter = getattr(mapper, setter_name, None)
    if setter is None:
        return
    try:
        setter(bool(getter()))
    except Exception:  # pragma: no cover - defensive
        pass


def _safe_get_bool(node: Any | None, getter_name: str, *, default: bool) -> bool:
    if node is None:
        return default
    getter = getattr(node, getter_name, None)
    if getter is None:
        return default
    try:
        return bool(getter())
    except Exception:  # pragma: no cover - defensive
        return default


def _safe_get_int(node: Any | None, getter_name: str, *, default: int) -> int:
    if node is None:
        return default
    getter = getattr(node, getter_name, None)
    if getter is None:
        return default
    try:
        return int(getter())
    except Exception:  # pragma: no cover - defensive
        return default


def _safe_get_float(node: Any | None, getter_name: str, *, default: float) -> float:
    if node is None:
        return default
    getter = getattr(node, getter_name, None)
    if getter is None:
        return default
    try:
        return float(getter())
    except Exception:  # pragma: no cover - defensive
        return default

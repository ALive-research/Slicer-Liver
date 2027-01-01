# Copyright (c) 2026-2027, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.
"""A segment that is missing must not change what the other channels mean.

The resection shaders read the distance map at fixed places: tumour 0, liver
1, hepatic 2, portal 3.  These tests start from made-up labelmaps, build the
map with Stage 2's own code, draw it with the two real mappers and read the
colour of the pixels:

* without a hepatic segment the portal vein keeps the portal colour;
* without a tumour no resection margin is drawn;
* without a liver the clipping removes nothing;
* without any vessel the liver outline is still drawn in the flat view.

The map has 1 mm voxels without RAS
offset, so positions in the tests are voxel positions.

HARNESS: launched Slicer with a working OpenGL context; skips otherwise.
"""

from __future__ import annotations

import pytest

SIZE = 32
MARGIN_COLOR = (1.0, 0.0, 0.0)
RESECTION_COLOR = (1.0, 1.0, 1.0)
HEPATIC_COLOR = (0.0, 0.0, 1.0)
PORTAL_COLOR = (0.0, 1.0, 0.0)
BACKGROUND = (0.5, 0.0, 0.5)


def _require(module_name):
    return pytest.importorskip(module_name, reason="needs the launched harness")


def _mapper_or_skip(name):
    _require("slicer")
    module = _require("vtkSlicerLiverResectionsModuleVTKWidgetsPython")
    return getattr(module, name)()


def _box(x_range):
    """A labelmap filled for ``x_range`` and for the middle of y and z."""
    np = _require("numpy")
    sitk = _require("SimpleITK")
    array = np.zeros((SIZE, SIZE, SIZE), dtype=np.uint8)
    array[4:28, 4:28, x_range[0]:x_range[1]] = 1
    return sitk.GetImageFromArray(array)


def _distance_image(tumor=None, liver=None, hepatic=None, portal=None):
    """Stage 2's map of the given labelmaps, as the mappers receive it."""
    sitk = _require("SimpleITK")
    vtk = _require("vtk")
    distance_maps = _require("LiverSegmentationLib.distance_maps")
    from vtk.util.numpy_support import numpy_to_vtk

    composed = distance_maps.compose_distance_map([tumor, liver, hepatic, portal])
    components = composed.GetNumberOfComponentsPerPixel()
    values = sitk.GetArrayFromImage(composed).astype("float32")
    image = vtk.vtkImageData()
    image.SetDimensions(SIZE, SIZE, SIZE)
    image.GetPointData().SetScalars(
        numpy_to_vtk(values.reshape(-1, components), deep=True)
    )
    return image


def _quad(vtk):
    """The plane z = 16 over the whole map, as flat and as real surface."""
    plane = vtk.vtkPlaneSource()
    plane.SetOrigin(0, 0, 16)
    plane.SetPoint1(SIZE, 0, 16)
    plane.SetPoint2(0, SIZE, 16)
    plane.Update()
    quad = plane.GetOutput()
    quad.GetPointData().GetTCoords().SetName("uvCoords")
    surface = vtk.vtkFloatArray()
    surface.DeepCopy(quad.GetPoints().GetData())
    surface.SetName("BSPoints")
    quad.GetPointData().AddArray(surface)
    return quad


def _render(mapper, image):
    """Draw the plane and return a function (x, y) -> colour of that point."""
    from slicer_pytest_support import require_own_render_window

    require_own_render_window()
    vtk = _require("vtk")
    from vtk.util.numpy_support import vtk_to_numpy

    to_texture = vtk.vtkMatrix4x4()
    for axis in range(3):
        to_texture.SetElement(axis, axis, 1.0 / SIZE)
    mapper.SetInputData(_quad(vtk))
    mapper.SetDistanceMapImageData(image)
    mapper.SetRasToIjkMatrixT(vtk.vtkMatrix4x4())
    mapper.SetIjkToTextureMatrixT(to_texture)
    mapper.SetResectionColor(*RESECTION_COLOR)
    mapper.SetResectionMarginColor(*MARGIN_COLOR)
    mapper.SetUncertaintyMarginColor(*MARGIN_COLOR)

    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    renderer = vtk.vtkRenderer()
    renderer.SetBackground(*BACKGROUND)
    renderer.AddActor(actor)
    camera = renderer.GetActiveCamera()
    camera.ParallelProjectionOn()
    camera.SetFocalPoint(SIZE / 2, SIZE / 2, 16)
    camera.SetPosition(SIZE / 2, SIZE / 2, 116)
    camera.SetParallelScale(SIZE / 2)
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetMultiSamples(0)
    pixels = 8 * SIZE
    window.SetSize(pixels, pixels)
    window.AddRenderer(renderer)
    if not window.SupportsOpenGL():
        pytest.skip("no working OpenGL context")
    renderer.ResetCameraClippingRange()
    window.Render()
    grabber = vtk.vtkWindowToImageFilter()
    grabber.SetInput(window)
    grabber.ReadFrontBufferOff()
    grabber.Update()
    colours = vtk_to_numpy(
        grabber.GetOutput().GetPointData().GetScalars()
    ).reshape(pixels, pixels, -1)
    window.Finalize()
    return lambda x, y: tuple(
        round(float(c) / 255.0, 1) for c in colours[int(y * 8), int(x * 8)][:3]
    )


def _surface_3d(image, margin=0.0, clip=False):
    mapper = _mapper_or_skip("vtkOpenGLBezierResectionPolyDataMapper")
    mapper.SetResectionMargin(margin)
    mapper.SetUncertaintyMargin(0.0)
    mapper.SetResectionClipOut(clip)
    mapper.SetResectionOpacity(1.0)
    mapper.SetGridDivisions(0)
    return _render(mapper, image)


def _flat_view(image, margin=0.0):
    mapper = _mapper_or_skip("vtkOpenGLResection2DPolyDataMapper")
    mapper.SetResectionMargin(margin)
    mapper.SetUncertaintyMargin(0.0)
    mapper.SetTextureNumComps(image.GetNumberOfScalarComponents())
    mapper.SetHepaticContourColor(*HEPATIC_COLOR)
    mapper.SetPortalContourColor(*PORTAL_COLOR)
    mapper.SetHepaticContourThickness(0.3)
    mapper.SetPortalContourThickness(0.3)
    mapper.SetShowTransectionContour(True)
    mapper.SetMatRatio([1.0, 1.0])
    return _render(mapper, image)


LIVER = (3, 29)
TUMOR = (6, 9)
VESSEL = (18, 22)
AT_VESSEL_WALL = (18.5, 16.0)  # centre of the outermost voxel
AWAY = (13.0, 16.0)


def test_portal_keeps_its_colour_without_a_hepatic_segment():
    colour = _flat_view(
        _distance_image(tumor=_box(TUMOR), liver=_box(LIVER), portal=_box(VESSEL))
    )
    assert colour(*AWAY) == RESECTION_COLOR
    assert colour(*AT_VESSEL_WALL) == PORTAL_COLOR


def test_no_margin_is_drawn_without_a_tumour():
    image = _distance_image(
        liver=_box(LIVER), hepatic=_box(VESSEL), portal=_box((25, 27))
    )
    assert _flat_view(image, margin=3.0)(*AWAY) == RESECTION_COLOR
    assert _surface_3d(image, margin=3.0)(*AWAY) != MARGIN_COLOR


def test_margin_is_drawn_around_the_tumour():
    """The check above must not pass because margins are never drawn."""
    image = _distance_image(tumor=_box(TUMOR), liver=_box(LIVER))
    assert _flat_view(image, margin=3.0)(7.5, 16.0) == MARGIN_COLOR
    assert _surface_3d(image, margin=3.0)(7.5, 16.0) == MARGIN_COLOR


def test_clipping_follows_the_liver_without_a_tumour():
    image = _distance_image(liver=_box((3, 20)), portal=_box((8, 10)))
    colour = _surface_3d(image, clip=True)
    assert colour(15.0, 16.0) != BACKGROUND, "inside the liver"
    assert colour(28.0, 16.0) == BACKGROUND, "outside the liver"


def test_clipping_removes_nothing_without_a_liver():
    image = _distance_image(tumor=_box(TUMOR), portal=_box(VESSEL))
    assert _surface_3d(image, clip=True)(*AWAY) != BACKGROUND


def test_vessels_are_drawn_without_a_liver():
    image = _distance_image(tumor=_box(TUMOR), portal=_box(VESSEL))
    colour = _flat_view(image)
    assert colour(*AWAY) == RESECTION_COLOR
    assert colour(*AT_VESSEL_WALL) == PORTAL_COLOR


def test_liver_outline_is_drawn_without_vessels():
    colour = _flat_view(_distance_image(tumor=_box(TUMOR), liver=_box((3, 24))))
    assert colour(23.5, 16.0) == (0.0, 0.0, 0.0)

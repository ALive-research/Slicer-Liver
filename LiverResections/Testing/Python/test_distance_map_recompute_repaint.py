# Copyright (c) 2027, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.
"""A distance map that is computed again reaches the views that show it.

Stage 2 writes the new map into the same volume node.  The resection plan
does not change, so the 3D surface and the resectogram have to notice the
volume itself.  A ``Modified`` without new data must not cause a render.

HARNESS: launched Slicer; skips under bare pytest.
"""

from __future__ import annotations

import pytest

VIEWS = ("resectogram", "surface")


@pytest.fixture(params=VIEWS)
def view(request):
    """``(mapper getter, volume, list of requested renders)`` of one view."""
    from slicer_pytest_support import import_slicer_or_skip, require_mrml_scene

    require_mrml_scene()
    slicer = import_slicer_or_skip()
    pytest.importorskip("LayerDMLib", reason="needs the launched harness")
    import numpy as np
    from LiverResectionsLib.LiverBezierSurfacePipeline import (
        LiverBezierSurfacePipeline,
    )
    from LiverResectionsLib.ResectionStateMachine import STATE_PLANNING
    from LiverResectionsLib.ResectogramPipeline import ResectogramPipeline

    scene = slicer.mrmlScene
    volume = scene.AddNewNodeByClass("vtkMRMLVectorVolumeNode", "DistanceMap")
    slicer.util.updateVolumeFromArray(volume, np.zeros((4, 4, 4, 4), "float32"))
    carrier = scene.AddNewNodeByClass("vtkMRMLBezierSurfaceNode")
    carrier.SetState(STATE_PLANNING)
    plan = scene.AddNewNodeByClass("vtkMRMLResectionPlanNode")
    plan.SetAndObserveGeometryNode(carrier)
    plan.SetAndObserveDistanceMapVolumeNode(volume)

    if request.param == "resectogram":
        display = scene.AddNewNodeByClass("vtkMRMLResectogramDisplayNode")
        pipeline = ResectogramPipeline()

        def mapper():
            return pipeline.GetFlattenedSurfaceRepresentation()._resection_mapper_2d

    else:
        display = scene.AddNewNodeByClass("vtkMRMLParametricSurfaceDisplayNode")
        pipeline = LiverBezierSurfacePipeline()

        def mapper():
            return pipeline._representations["BezierPlanning"]._surface_mapper

    carrier.SetAndObserveDisplayNodeID(display.GetID())
    pipeline.SetDisplayNode(display)
    pipeline.UpdatePipeline()
    pipeline._on_node_modified(None, None)
    assert mapper().GetDistanceMapImageData() is volume.GetImageData()

    renders = []
    pipeline.RequestRender = lambda: renders.append(1)
    yield mapper, volume, renders
    del pipeline.RequestRender
    pipeline.cleanup()


def test_a_map_computed_again_is_drawn(view):
    """The way Stage 2 writes its map."""
    import SimpleITK as sitk
    import sitkUtils

    mapper, volume, renders = view
    image = sitk.Image([6, 6, 6], sitk.sitkVectorFloat32, 4)
    image.SetSpacing((2.0, 2.0, 2.0))
    sitkUtils.PushVolumeToSlicer(image, targetNode=volume)

    assert volume.GetImageData().GetDimensions() == (6, 6, 6)
    assert mapper().GetDistanceMapImageData() is volume.GetImageData()
    assert mapper().GetRasToIjkMatrixT().GetElement(2, 2) == pytest.approx(0.5)
    assert mapper().GetIjkToTextureMatrixT().GetElement(0, 0) == pytest.approx(1 / 6)
    assert renders


def test_a_map_changed_in_place_is_uploaded_again(view):
    """The mapper uploads the texture only when it is modified itself."""
    import slicer

    mapper, volume, renders = view
    before = mapper().GetMTime()
    slicer.util.arrayFromVolume(volume)[...] = 7.0
    slicer.util.arrayFromVolumeModified(volume)

    assert mapper().GetMTime() > before
    assert renders


def test_a_modified_event_without_new_data_requests_no_render(view):
    mapper, volume, renders = view
    before = mapper().GetMTime()
    volume.Modified()
    assert not renders
    assert mapper().GetMTime() == before


def test_a_replaced_map_is_no_longer_watched(view):
    import numpy as np
    import slicer

    mapper, volume, renders = view
    plan = slicer.mrmlScene.GetFirstNodeByClass("vtkMRMLResectionPlanNode")
    other = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLVectorVolumeNode", "Other")
    slicer.util.updateVolumeFromArray(other, np.zeros((4, 4, 4, 4), "float32"))
    plan.SetAndObserveDistanceMapVolumeNode(other)
    assert mapper().GetDistanceMapImageData() is other.GetImageData()

    renders.clear()
    slicer.util.updateVolumeFromArray(volume, np.ones((4, 4, 4, 4), "float32"))
    assert not renders

# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""Stage-2 (Anatomy) distance-map computation (issue #538).

Ports the v1 distance-map algorithm into the v2 workflow: for each anatomical
channel a **signed Maurer distance map**, composed into one multi-component
volume the resection mappers consume (``vtkMRMLResectionPlanNode`` distance-map
reference; the ``vtkOpenGLBezierResectionPolyDataMapper`` shader reads the
per-channel distances for the resection margins / colouring).

Two layers:

* PURE core -- ``signed_distance_map`` / ``compose_distance_map`` -- SimpleITK
  only, no Slicer scene, unit-tested in bare pytest.
* Slicer-coupled -- ``compute_distance_map_for_segmentation`` -- resolves the
  SCT-tagged canonical segments (ADR-0011), exports each to a labelmap, and
  composes the channels onto an output vector volume node.  Triggered on the
  Stage-2 accept transition (ADR-0023 §Stage 2; phase contracts #440).

The map always has the four channels ``[tumour, parenchyma, hepatic, portal]``.
The shaders read them at these fixed places, so a missing structure keeps its
place and is filled with :data:`ABSENT_DISTANCE`.
"""

from __future__ import annotations

from typing import Any

# SCT codes identifying the canonical segments (ADR-0011).  Keyed by the v1
# channel order.
CHANNEL_SCT_CODES = {
    "tumor": "4147007",       # Mass (SCT)
    "parenchyma": "10200004",  # Liver (SCT)
    "hepatic": "8993003",      # Hepatic vein (SCT)
    "portal": "32764006",      # Portal vein (SCT)
}
CHANNEL_ORDER = ("tumor", "parenchyma", "hepatic", "portal")

# Value (mm) of every voxel in the channel of a missing structure.  Farther
# away than any margin or contour reaches, so nothing is drawn for it.  The
# two resection mappers take a liver distance above 1.0e5 as "no liver".
ABSENT_DISTANCE = 1.0e6

# v1 SignedMaurerDistanceMap flags (image, insideIsPositive, squaredDistance,
# useImageSpacing) == (image, False, False, True): signed (inside < 0), true
# Euclidean distance in world units.
_MAURER_INSIDE_IS_POSITIVE = False
_MAURER_SQUARED = False
_MAURER_USE_IMAGE_SPACING = True


def signed_distance_map(labelmap_image: Any) -> Any:
    """Signed Maurer distance map of a binary ``labelmap_image`` (SimpleITK).

    Inside the label is negative, outside positive, in world units -- matching
    the v1 convention the resection shader expects.
    """
    import SimpleITK as sitk

    return sitk.SignedMaurerDistanceMap(
        labelmap_image,
        _MAURER_INSIDE_IS_POSITIVE,
        _MAURER_SQUARED,
        _MAURER_USE_IMAGE_SPACING,
    )


def compose_distance_map(channel_images: list, downsampling_rate: float = 1) -> Any:
    """Compose per-channel signed distance maps into one multi-component image.

    ``channel_images`` is an ordered list aligned to :data:`CHANNEL_ORDER`;
    the result has one component per entry, in the same order.  ``None``
    entries (missing structures) are filled with :data:`ABSENT_DISTANCE`.
    Returns ``None`` when every entry is ``None``.
    """
    import SimpleITK as sitk

    distances = [
        None if img is None else signed_distance_map(img) for img in channel_images
    ]
    if downsampling_rate and downsampling_rate != 1:
        distances = [
            None if d is None else _resample(sitk, d, downsampling_rate)
            for d in distances
        ]

    reference = next((d for d in distances if d is not None), None)
    if reference is None:
        return None
    absent = sitk.Image(reference.GetSize(), reference.GetPixelID()) + ABSENT_DISTANCE
    absent.CopyInformation(reference)
    return sitk.Compose([absent if d is None else d for d in distances])


def _resample(sitk: Any, image: Any, downsampling_rate: float) -> Any:
    """Downsample ``image`` by ``downsampling_rate`` with linear interpolation.

    Mirrors the v1 origin/spacing recentring so the resampled map stays aligned
    with the input geometry.
    """
    size = image.GetSize()
    spacing = image.GetSpacing()
    origin = image.GetOrigin()
    direction = image.GetDirection()

    new_size = [max(1, round(n / downsampling_rate)) for n in size]
    physical = [spacing[i] * size[i] for i in range(3)]
    new_spacing = [physical[i] / float(new_size[i]) for i in range(3)]
    # Recentre the output origin for the changed spacing (v1 imageResample).
    new_origin = [
        origin[i] + (new_spacing[i] / 2.0 - spacing[i] / 2.0) * direction[i * 4]
        for i in range(3)
    ]

    resampler = sitk.ResampleImageFilter()
    resampler.SetOutputSpacing(new_spacing)
    resampler.SetSize([int(n) for n in new_size])
    resampler.SetOutputOrigin(new_origin)
    resampler.SetOutputDirection(direction)
    resampler.SetInterpolator(sitk.sitkLinear)
    return resampler.Execute(image)


def compute_distance_map_for_segmentation(
    segmentation_node: Any,
    reference_volume_node: Any,
    output_volume_node: Any,
    downsampling_rate: float = 1,
) -> Any:
    """Compute the composed distance map for a canonical segmentation.

    Resolves each SCT-tagged channel segment (ADR-0011), exports it to a
    labelmap against ``reference_volume_node``, and composes the per-channel
    signed distance maps onto ``output_volume_node`` (a
    ``vtkMRMLVectorVolumeNode``), tagged ``DistanceMap`` / ``Computed`` so the
    resection distance-map selectors pick it up.  Returns ``output_volume_node``
    on success, ``None`` when no channel (not even parenchyma) resolves.
    """
    import SimpleITK as sitk
    import sitkUtils
    import slicer
    import vtk

    seg = segmentation_node.GetSegmentation()

    channel_images = []
    for channel in CHANNEL_ORDER:
        segment_id = _segment_id_for_sct(seg, CHANNEL_SCT_CODES[channel])
        if segment_id is None:
            channel_images.append(None)
            continue
        labelmap = slicer.mrmlScene.AddNewNodeByClass(
            "vtkMRMLLabelMapVolumeNode", f"__dmap_{channel}"
        )
        ids = vtk.vtkStringArray()
        ids.InsertNextValue(segment_id)
        exported = slicer.modules.segmentations.logic().ExportSegmentsToLabelmapNode(
            segmentation_node, ids, labelmap, reference_volume_node
        )
        image = None
        if exported and labelmap.GetImageData() is not None:
            image = sitkUtils.PullVolumeFromSlicer(labelmap)
        slicer.mrmlScene.RemoveNode(labelmap)
        # The pre-seeded checklist rows are REAL empty segments carrying the
        # SCT tag (ADR-0034 §Amendments, ``ensureExpectedStructures``): a
        # segment that exports no foreground is an absent channel, exactly
        # like a missing segment.  Its place in the map stays.
        if image is not None and _image_has_foreground(sitk, image):
            channel_images.append(image)
        else:
            channel_images.append(None)

    composed = compose_distance_map(channel_images, downsampling_rate)
    if composed is None:
        return None

    sitkUtils.PushVolumeToSlicer(
        composed, targetNode=output_volume_node, className="vtkMRMLVectorVolumeNode"
    )
    output_volume_node.SetAttribute("DistanceMap", "True")
    output_volume_node.SetAttribute("Computed", "True")
    return output_volume_node


def _image_has_foreground(sitk: Any, image: Any) -> bool:
    """True iff ``image`` carries at least one non-zero (labelled) voxel."""
    stats = sitk.StatisticsImageFilter()
    stats.Execute(image)
    return stats.GetMaximum() > 0


def _segment_id_for_sct(segmentation: Any, sct_code: str) -> Any:
    """Return the segment id whose terminology entry carries ``sct_code``.

    Scans the segments' ``TerminologyEntry`` tag for the ``SCT^<code>^`` marker
    the canonical import writes (ADR-0011), mirroring the C++ resolver in
    ``vtkSlicerVascularTerritoriesLogic::GetLiverSegmentId`` and the Python
    reader ``LiverSegmentation._findSctSegmentId`` (``vtk.reference`` out-param:
    ``vtkSegment.GetTag`` takes a ``std::string&``, not a Python list).
    """
    import vtk

    marker = f"SCT^{sct_code}^"
    for i in range(segmentation.GetNumberOfSegments()):
        segment = segmentation.GetNthSegment(i)
        entry = vtk.reference("")
        if not segment.GetTag("TerminologyEntry", entry):
            continue
        if marker in str(entry):
            return segmentation.GetNthSegmentID(i)
    return None

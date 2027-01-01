# Copyright (c) 2021-2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""Signed-Maurer distance-maps compute for the resection stage.

This module hosts the distance-maps pipeline that historically lived on
the orphaned ``LiverLogic`` class embedded in ``Liver/Liver.py`` (and
later parked in ``Liver/LiverLib/legacy_logic.py``).  Per ADR-0023
§"Shell composition (Option H)" — "The Liver shell holds no domain
logic — only composition + navigation" — the compute relocates out of
the shell into the module that owns it.  Of the groups parked on the
old class, the Bezier / EFD / PCA / mesh-preprocessing groups were dead
duplicates of the C++ ``LiverResections/Algorithm/`` library (ADR-0015)
and were deleted; only this distance-maps group genuinely relocates.

The two entry points are module-level (no instance state): the original
methods used ``self`` only to chain ``imageResample`` from
``computeDistanceMaps`` on the down-sampling path, which is preserved as
a plain function call here.
"""

import logging


# Fills the channel of a missing structure, as Stage 2 does
# (``LiverSegmentationLib.distance_maps.ABSENT_DISTANCE``).
ABSENT_DISTANCE = 1.0e6


def computeDistanceMaps(tumorNode, parenchymaNode, hepaticNode, portalNode, outputNode, downSamplingRate=1):
    """Write the four-channel distance map to ``outputNode``.

    The channels are always tumour, parenchyma, hepatic and portal, in this
    order.  The channel of a node that is ``None`` holds ``ABSENT_DISTANCE``.
    """
    nodes = (tumorNode, parenchymaNode, hepaticNode, portalNode)
    if outputNode is None or all(node is None for node in nodes):
        return

    import sitkUtils
    import SimpleITK as sitk

    distances = []
    for node in nodes:
        distance = None
        if node is not None:
            logging.debug("Computing distance map of %s...", node.GetName())
            image = sitkUtils.PullVolumeFromSlicer(node)
            distance = sitk.SignedMaurerDistanceMap(image, False, False, True)
            if downSamplingRate != 1:
                newSize = [round(i / downSamplingRate) for i in image.GetSize()]
                distance = imageResample(distance, newSize, "linear")
        distances.append(distance)

    reference = next(d for d in distances if d is not None)
    absent = sitk.Image(reference.GetSize(), reference.GetPixelID()) + ABSENT_DISTANCE
    absent.CopyInformation(reference)
    compositeDistanceMap = sitk.Compose([absent if d is None else d for d in distances])

    sitkUtils.PushVolumeToSlicer(compositeDistanceMap, targetNode=outputNode, className='vtkMRMLVectorVolumeNode')
    outputNode.SetAttribute('DistanceMap', "True")
    outputNode.SetAttribute('Computed', "True")


def imageResample(inputImage, resampledSize, interpolatorType):
    """
    Resampling the Maurer distance map
    """
    if inputImage is not None:
        import SimpleITK as sitk

    outputOrigin = inputImage.GetOrigin()
    outputDirection = inputImage.GetDirection()
    inputSizePixels = inputImage.GetSize()
    inputSpacing = inputImage.GetSpacing()
    inputSize = [inputSpacing[0] * inputSizePixels[0],
                 inputSpacing[1] * inputSizePixels[1],
                 inputSpacing[2] * inputSizePixels[2]]

    outputSpacing = [0.0, 0.0, 0.0]
    outputSpacing[0] = inputSize[0] / float(resampledSize[0])
    outputSpacing[1] = inputSize[1] / float(resampledSize[1])
    outputSpacing[2] = inputSize[2] / float(resampledSize[2])

    NewOutputOrigin = [0.0, 0.0, 0.0]
    NewOutputOrigin[0] = outputOrigin[0] + (outputSpacing[0] / 2.0 - inputSpacing[0] / 2.0) * outputDirection[0]
    NewOutputOrigin[1] = outputOrigin[1] + (outputSpacing[1] / 2.0 - inputSpacing[1] / 2.0) * outputDirection[4]
    NewOutputOrigin[2] = outputOrigin[2] + (outputSpacing[2] / 2.0 - inputSpacing[2] / 2.0) * outputDirection[8]

    if interpolatorType == "linear":
        interpolator = sitk.sitkLinear
    elif interpolatorType == "b-spline":
        interpolator = sitk.sitkBSpline
    elif interpolatorType == "nearest neighbor":
        interpolator = sitk.sitkNearestNeighbor

    imageResampleFilter = sitk.ResampleImageFilter()
    imageResampleFilter.SetInterpolator(interpolator)
    imageResampleFilter.SetOutputOrigin(NewOutputOrigin)
    imageResampleFilter.SetOutputSpacing(outputSpacing)
    imageResampleFilter.SetOutputDirection(outputDirection)
    imageResampleFilter.SetSize(resampledSize)

    resampledImage = imageResampleFilter.Execute(inputImage)

    return resampledImage

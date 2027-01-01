# Copyright (c) 2027, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""Which distance maps the resection views can read, and when one has changed.

The views read four channels at fixed places: tumour, liver, hepatic, portal
(``LiverSegmentationLib.distance_maps``).  Earlier versions left the channels
of missing structures out, and scenes saved with them still hold such maps.
Nothing in those maps says which structures they hold, so they are not used.
"""

from __future__ import annotations

from typing import Any

import vtk

CHANNEL_COUNT = 4


def has_outdated_layout(volume: Any | None) -> bool:
    """True when ``volume`` holds a map whose channels cannot be told apart."""
    image = volume.GetImageData() if volume is not None else None
    return image is not None and image.GetNumberOfScalarComponents() != CHANNEL_COUNT


def distance_map_state(volume: Any | None) -> tuple | None:
    """A value that changes when the map in ``volume`` changes.

    Made from the image's MTime and the geometry.  The MTime of the node is
    left out: it also advances without a new map, and would cause renders.
    ``None`` when there is no map that can be drawn.
    """
    image = volume.GetImageData() if volume is not None else None
    if image is None or has_outdated_layout(volume):
        return None
    ras_to_ijk = vtk.vtkMatrix4x4()
    volume.GetRASToIJKMatrix(ras_to_ijk)
    return (
        image.GetMTime(),
        tuple(ras_to_ijk.GetElement(i, j) for i in range(4) for j in range(4)),
    )

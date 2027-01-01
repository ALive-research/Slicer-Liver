# Copyright (c) 2027, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""Which distance maps the resection views can read.

The views read four channels at fixed places: tumour, liver, hepatic, portal
(``LiverSegmentationLib.distance_maps``).  Earlier versions left the channels
of missing structures out, and scenes saved with them still hold such maps.
Nothing in those maps says which structures they hold, so they are not used.
"""

from __future__ import annotations

from typing import Any

CHANNEL_COUNT = 4


def has_outdated_layout(volume: Any | None) -> bool:
    """True when ``volume`` holds a map whose channels cannot be told apart."""
    image = volume.GetImageData() if volume is not None else None
    return image is not None and image.GetNumberOfScalarComponents() != CHANNEL_COUNT

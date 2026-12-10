# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital. All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.

"""The Bezier surface Pipeline logs failures at its C++ boundary.

The LayerDM boundary methods (``UpdatePipeline``, ``OnRendererAdded``, the
interaction hooks, ...) must not raise, so they catch every exception.  They
used to discard it: when ``BezierPlanningRepresentation`` could not reach the
wrapped ``vtkOpenGLBezierResectionPolyDataMapper``, "Place resection" created
the plan node, nothing was drawn, and the error log stayed empty.

Pinned here: the exception reaches the log with its traceback, once per
distinct failure (the dispatch repeats on every modification and must not
flood the log), and the boundary still does not raise.

-- WHY LAUNCHED-SLICER --
``LiverBezierSurfacePipeline`` subclasses LayerDM's scripted pipeline, which
is importable only inside Slicer.  Skips cleanly under bare pytest.
"""

from __future__ import annotations

import logging

import pytest

LOGGER_NAME = "LiverResectionsLib.LiverBezierSurfacePipeline"  # module __name__


def _make_pipeline_or_skip():
    try:
        from LiverResectionsLib.LiverBezierSurfacePipeline import (
            LiverBezierSurfacePipeline,
        )
    except Exception as exc:  # pragma: no cover - import-environment dependent
        pytest.skip(
            f"LiverBezierSurfacePipeline not importable ({exc!r}) -- LayerDMLib "
            "not reachable in this environment."
        )
    return LiverBezierSurfacePipeline()


def _missing_mapper(*_args, **_kwargs):
    raise RuntimeError(
        "vtkOpenGLBezierResectionPolyDataMapper is not reachable from the "
        "'slicer' namespace"
    )


def _boundary_errors(caplog):
    return [
        record
        for record in caplog.records
        if record.name == LOGGER_NAME and record.levelno >= logging.ERROR
    ]


def test_update_pipeline_failure_is_logged_once(monkeypatch, caplog):
    pipeline = _make_pipeline_or_skip()
    monkeypatch.setattr(pipeline, "_ensure_representations", _missing_mapper)

    with caplog.at_level(logging.ERROR, logger=LOGGER_NAME):
        pipeline.UpdatePipeline()  # must not raise
        pipeline.UpdatePipeline()

    errors = _boundary_errors(caplog)
    assert len(errors) == 1, (
        "a failure repeated on every dispatch must be logged exactly once; "
        f"got {len(errors)} records."
    )
    record = errors[0]
    assert "UpdatePipeline" in record.getMessage()
    assert record.exc_info is not None and "not reachable" in str(
        record.exc_info[1]
    ), "the log record must carry the exception and its traceback."


def test_distinct_boundary_failures_are_each_logged(monkeypatch, caplog):
    pipeline = _make_pipeline_or_skip()
    monkeypatch.setattr(pipeline, "_ensure_representations", _missing_mapper)

    with caplog.at_level(logging.ERROR, logger=LOGGER_NAME):
        pipeline.UpdatePipeline()
        pipeline.OnRendererAdded(None)

    messages = [record.getMessage() for record in _boundary_errors(caplog)]
    assert any("UpdatePipeline" in m for m in messages), messages
    assert any("OnRendererAdded" in m for m in messages), messages

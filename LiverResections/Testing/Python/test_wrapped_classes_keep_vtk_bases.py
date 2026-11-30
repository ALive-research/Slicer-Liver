# Copyright (c) 2026, The Intervention Centre, Oslo University Hospital.  All rights reserved.
# Distributed under the OSI-approved BSD 3-Clause License.
"""Wrapped LiverResections classes keep their VTK base classes in Python.

A wrapped subclass is built with its VTK base only when the Python module
owning that base was imported first.  With lazy VTK loading (Slicer main
since vtkAddon@2ba1b7666) that import comes from the kit's wrapping
DEPENDS, which list only the VTK modules named in the kit's
``VTK_LIBRARIES``.  When a base module is missing the class silently
degrades to ``(cls, object)``: it is no longer a ``vtkObjectBase``, Slicer
does not export it into the ``slicer`` namespace, and ``vtkActor.SetMapper``
rejects its instances.  Runs under the launched-Slicer harness; skips bare.
"""

from __future__ import annotations

import importlib

import pytest

# (wrapped module, class, VTK base the class must keep)
WRAPPED_CLASSES = [
    ("vtkSlicerLiverResectionsModuleVTKWidgetsPython", "vtkOpenGLBezierResectionPolyDataMapper", "vtkOpenGLPolyDataMapper"),
    ("vtkSlicerLiverResectionsModuleVTKWidgetsPython", "vtkOpenGLResection2DPolyDataMapper", "vtkOpenGLPolyDataMapper"),
    ("vtkSlicerLiverResectionsModuleVTKWidgetsPython", "vtkOpenGLSlicingContourPolyDataMapper", "vtkOpenGLPolyDataMapper"),
    ("vtkSlicerLiverResectionsModuleVTKWidgetsPython", "vtkOpenGLDistanceContourPolyDataMapper", "vtkOpenGLPolyDataMapper"),
    ("vtkSlicerLiverResectionsModuleVTKWidgetsPython", "vtkMultiTextureObjectHelper", "vtkTextureObject"),
    ("vtkSlicerLiverResectionsModuleVTKWidgetsPython", "vtkBezierSurfaceSource", "vtkPolyDataAlgorithm"),
    ("vtkSlicerLiverResectionsModuleVTKWidgetsPython", "vtkLiverBezierWidget", "vtkAbstractWidget"),
    ("vtkSlicerLiverResectionsModuleVTKWidgetsPython", "vtkLiverBezierRepresentation", "vtkWidgetRepresentation"),
    ("vtkSlicerLiverResectionsModuleAlgorithmPython", "vtkLiverPlaneRingExtractor", "vtkPolyDataAlgorithm"),
    ("vtkSlicerLiverResectionsModuleAlgorithmPython", "vtkLiverSpheroidRingExtractor", "vtkPolyDataAlgorithm"),
    ("vtkSlicerLiverResectionsModuleAlgorithmPython", "vtkLiverBezierFitter", "vtkPolyDataAlgorithm"),
    ("vtkSlicerLiverResectionsModuleAlgorithmPython", "vtkLiverContourParameterizer", "vtkPolyDataAlgorithm"),
]


def _wrapped_class_or_skip(module_name: str, class_name: str):
    from slicer_pytest_support import import_slicer_or_skip

    import_slicer_or_skip()
    try:
        module = importlib.import_module(module_name)
    except ImportError:
        pytest.skip(f"{module_name} not importable -- wrapped classes need a launched Slicer.")
    return getattr(module, class_name)


@pytest.mark.parametrize(("module_name", "class_name", "base_name"), WRAPPED_CLASSES)
def test_wrapped_class_keeps_its_vtk_base(module_name, class_name, base_name):
    cls = _wrapped_class_or_skip(module_name, class_name)
    mro = [base.__name__ for base in cls.__mro__]
    assert base_name in mro, (
        f"{class_name} lost its VTK base {base_name} (MRO {mro}): the module "
        "owning the base was not imported before the wrapped kit -- list it "
        "in the kit's VTK_LIBRARIES."
    )
    assert "vtkObjectBase" in mro


# Every Python-wrapped kit Slicer-Liver builds.  The sweep below catches a
# future wrapped class whose VTK base module is not imported first, without
# having to list the class above.
WRAPPED_MODULES = [
    "vtkSlicerLiverResectionsModuleMRMLPython",
    "vtkSlicerLiverResectionsModuleLogicPython",
    "vtkSlicerLiverResectionsModuleAlgorithmPython",
    "vtkSlicerLiverResectionsModuleVTKWidgetsPython",
    "vtkSlicerLiverVolumetryModuleMRMLPython",
    "vtkSlicerLiverVolumetryModuleLogicPython",
    "vtkSlicerVascularTerritoriesModuleMRMLPython",
    "vtkSlicerVascularTerritoriesModuleLogicPython",
    "vtkSlicerSubjectHierarchyFoldersPython",
]

MAPPERS = [
    "vtkOpenGLBezierResectionPolyDataMapper",
    "vtkOpenGLResection2DPolyDataMapper",
    "vtkOpenGLSlicingContourPolyDataMapper",
    "vtkOpenGLDistanceContourPolyDataMapper",
]


@pytest.mark.parametrize("module_name", WRAPPED_MODULES)
def test_every_wrapped_class_is_a_vtk_object(module_name):
    from slicer_pytest_support import import_slicer_or_skip

    import_slicer_or_skip()
    try:
        module = importlib.import_module(module_name)
    except ImportError:
        pytest.skip(f"{module_name} not importable -- wrapped classes need a launched Slicer.")
    classes = [
        obj for name, obj in vars(module).items() if name.startswith("vtk") and isinstance(obj, type)
    ]
    assert classes, f"{module_name} exports no wrapped classes."
    broken = sorted(cls.__name__ for cls in classes if "vtkObjectBase" not in [b.__name__ for b in cls.__mro__])
    assert not broken, (
        f"{module_name}: {broken} lost their VTK base class -- list the VTK "
        "module that owns each base in the kit's VTK_LIBRARIES."
    )


@pytest.mark.parametrize("class_name", MAPPERS)
def test_wrapped_mapper_reaches_the_slicer_namespace(class_name):
    _wrapped_class_or_skip("vtkSlicerLiverResectionsModuleVTKWidgetsPython", class_name)
    import slicer
    import vtk

    if not hasattr(slicer, "vtkSlicerLiverResectionsLogic"):
        pytest.skip("LiverResections loadable module not loaded in this harness.")
    cls = getattr(slicer, class_name, None)
    assert cls is not None, f"{class_name} is not exported into the 'slicer' namespace."
    actor = vtk.vtkActor()
    actor.SetMapper(cls())
    assert actor.GetMapper() is not None


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))

#-----------------------------------------------------------------------------
# LiverResections/Algorithm
#
# Pure-VTK algorithm library introduced by ADR-0015 (T2 Stack 1).
# Hosts four vtkAlgorithm-style classes used by the Init->Planning
# transition of the state-aware LiverResections Pipeline:
#
#   vtkLiverPlaneRingExtractor       — plane    n liver mesh -> ring
#   vtkLiverSpheroidRingExtractor    — spheroid n liver mesh -> ring
#   vtkLiverContourParameterizer     — ring -> parameterised curve
#                                     (corner-mapping or EFD mode)
#   vtkLiverBezierFitter             — parameterised curve -> 4x4 control grid
#
# Pure VTK + Eigen.  No MRML linkage (per ADR-0015 §1).  VTK Python
# wrapping is enabled via SlicerMacroBuildModuleLogic so the four
# classes are reachable from Slicer's bundled Python.
#-----------------------------------------------------------------------------

project(vtkSlicer${MODULE_NAME}ModuleAlgorithm)

set(KIT ${PROJECT_NAME})

set(${KIT}_EXPORT_DIRECTIVE "VTK_SLICER_${MODULE_NAME_UPPER}_MODULE_ALGORITHM_EXPORT")

#-----------------------------------------------------------------------------
# Eigen3 (header-only, MPL2).
#
# Slicer does NOT expose Eigen as a top-level superbuild dep — it lives
# inside ITK as `ITKInternalEigen3` (a private bundle) and inside VTK's
# ThirdParty tree (also private).  The cleanest way to reach a public
# Eigen3::Eigen target from an extension is to point `find_package(Eigen3)`
# at ITK's bundled config.  ITK is already pulled in transitively by
# Slicer's `Slicer_USE_FILE`, so `${ITK_DIR}` is set in this scope.
#
# Required (not QUIET) — if Eigen3 is not findable the build must fail
# loud rather than silently compile without the include path (which was
# the cause of the first CI failure on PR #334).
#-----------------------------------------------------------------------------
find_package(ITK REQUIRED)
find_package(Eigen3 REQUIRED CONFIG
  HINTS
    "${ITK_DIR}/ITKInternalEigen3-build"
    "${ITK_DIR}/../ITK-build/ITKInternalEigen3-build"
  )

#-----------------------------------------------------------------------------
# PoissonRecon (Kazhdan), vendored header-only (ADR-0040).
#
# A plain include directory, deliberately: upstream is header-only, so
# there is no library to build or link, and no find_package to fail.
#
# The headers are NOT added to ${KIT}_SRCS.  That matters -- this kit is
# Python-wrapped, and SlicerMacroBuildModuleLogic hands everything in
# SRCS to the VTK wrapper.  Upstream's templates are not wrappable and
# have no business being offered to Python; only our own adapter class
# is.  Keeping them out of SRCS is what draws that line.
#
# OpenMP is NOT required.  MultiThreading.h guards it behind #ifdef
# _OPENMP and falls back to std::async, so the extension builds on
# toolchains without it -- notably AppleClang.  See
# PoissonRecon/README.md for the drop's provenance and exclusion set.
#-----------------------------------------------------------------------------
# PoissonRecon includes Windows.h, whose min and max macros break std::min,
# std::max and numeric_limits.  This also covers Testing/ below.
if(WIN32)
  add_compile_definitions(NOMINMAX)
endif()

set(${KIT}_INCLUDE_DIRECTORIES
   ${CMAKE_CURRENT_BINARY_DIR}
   ${CMAKE_CURRENT_SOURCE_DIR}/PoissonRecon/Src
  )

set(${KIT}_SRCS
  vtkLiverPlaneRingExtractor.h
  vtkLiverPlaneRingExtractor.cxx
  vtkLiverSpheroidRingExtractor.h
  vtkLiverSpheroidRingExtractor.cxx
  vtkLiverContourParameterizer.h
  vtkLiverContourParameterizer.cxx
  vtkLiverBezierFitter.h
  vtkLiverBezierFitter.cxx
  vtkSlicerLiverBezierControlPolygonGeometry.h
  vtkSlicerLiverBezierControlPolygonGeometry.cxx
  vtkLiverResectogramAspectRatio.h
  vtkLiverResectogramAspectRatio.cxx
  vtkLiverResectogramPixelMapping.h
  vtkLiverResectogramPixelMapping.cxx
  vtkLiverOrientedPointCloudExtractor.h
  vtkLiverOrientedPointCloudExtractor.cxx
  vtkLiverPoissonSurfaceReconstruction.h
  vtkLiverPoissonSurfaceReconstruction.cxx
  )

#
# The wrapped classes below derive from VTK classes in CommonExecutionModel
# (vtkPolyDataAlgorithm).
# A wrapped subclass keeps its VTK base (MRO, inherited methods, and the
# vtkObjectBase check that puts it in the 'slicer' namespace) only if the
# Python module owning that base is imported first.  vtkAddon's wrapping
# (Slicer/vtkAddon@2ba1b7666, lazy VTK loading) imports only the VTK modules
# listed in VTK_LIBRARIES that own a direct base class, and in an extension
# VTK_LIBRARIES holds Slicer's requested VTK components, not their
# transitive dependencies.  Name the owning modules here so they are
# imported before this kit (and linked, which they already were
# transitively).  Older Slicer trees import all of VTK eagerly; there this
# list is redundant and harmless.
#
foreach(_vtk_base_module VTK::CommonExecutionModel)
  if(TARGET ${_vtk_base_module})
    list(APPEND VTK_LIBRARIES ${_vtk_base_module})
  else()
    message(WARNING "${_vtk_base_module} is not a target: wrapped classes "
      "deriving from it may lose their VTK base class in Python.")
  endif()
endforeach()
list(REMOVE_DUPLICATES VTK_LIBRARIES)

#
# Eigen3::Eigen is an INTERFACE target (header-only); folding it into
# ${KIT}_TARGET_LIBRARIES lets Slicer's macro handle the link in its
# plain target_link_libraries(...) form.  An explicit
# `target_link_libraries(${KIT} PUBLIC Eigen3::Eigen)` after the macro
# is forbidden — Slicer mixes plain and keyword forms inside the same
# target, and CMake rejects that mix.
#
set(${KIT}_TARGET_LIBRARIES
  ${VTK_LIBRARIES}
  Eigen3::Eigen
  )

#-----------------------------------------------------------------------------
SlicerMacroBuildModuleLogic(
  NAME ${KIT}
  EXPORT_DIRECTIVE ${${KIT}_EXPORT_DIRECTIVE}
  INCLUDE_DIRECTORIES ${${KIT}_INCLUDE_DIRECTORIES}
  SRCS ${${KIT}_SRCS}
  TARGET_LIBRARIES ${${KIT}_TARGET_LIBRARIES}
  )

#-----------------------------------------------------------------------------
# C++ low-level tests live next to the algorithm classes (ADR-0008 §2).
if(BUILD_TESTING)
  add_subdirectory(Testing)
endif()

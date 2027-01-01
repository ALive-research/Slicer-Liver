/*==============================================================================

 Distributed under the OSI-approved BSD 3-Clause License.

  Copyright (c) 2018-2026, Oslo University Hospital. All rights reserved.

  Redistribution and use in source and binary forms, with or without
  modification, are permitted provided that the following conditions
  are met:

  * Redistributions of source code must retain the above copyright
    notice, this list of conditions and the following disclaimer.

  * Redistributions in binary form must reproduce the above copyright
    notice, this list of conditions and the following disclaimer in the
    documentation and/or other materials provided with the distribution.

  * Neither the name of Oslo University Hospital nor the names
    of Contributors may be used to endorse or promote products derived
    from this software without specific prior written permission.

  THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
  "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
  LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
  A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
  HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
  SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
  LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
  DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
  THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
  (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
  OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

  This file was originally developed by Rafael Palomar (Oslo University
  Hospital and NTNU) and was supported by The Research Council of Norway
  through the ALive project (grant nr. 311393).

==============================================================================*/

// This module VTK includes
#include "vtkOpenGLBezierResectionPolyDataMapper.h"

// VTK includes
#include <vtkCellData.h>
#include <vtkFloatArray.h>
#include <vtkImageData.h>
#include <vtkMatrix4x4.h>
#include <vtkObjectFactory.h>
#include <vtkOpenGLError.h>
#include <vtkOpenGLRenderWindow.h>
#include <vtkOpenGLVertexBufferObject.h>
#include <vtkOpenGLVertexBufferObjectGroup.h>
#include <vtkPointData.h>
#include <vtkPolyData.h>
#include <vtkProperty.h>
#include <vtkRenderer.h>
#include <vtkSmartPointer.h>
#include <vtkShaderProgram.h>
#include <vtkTextureObject.h>
#include <vtkTransform.h>

//------------------------------------------------------------------------------
class vtkOpenGLBezierResectionPolyDataMapper::vtkInternal
{
public:
  vtkInternal(vtkOpenGLBezierResectionPolyDataMapper* parent)
    : Parent(parent)
    , RasToIjkMatrixT(nullptr)
    , IjkToTextureMatrixT(nullptr)
    , ResectionMargin(0.0f)
    , UncertaintyMargin(0.0f)
    , ResectionMarginColor{ 1.0f, 0.0f, 0.0f }
    , UncertaintyMarginColor{ 1.0f, 1.0f, 0.0f }
    , ResectionColor{ 1.0f, 1.0f, 1.0f }
    , ResectionGridColor{ 0.0f, 0.0f, 0.0f }
    , ResectionOpacity(1.0f)
    , InterpolatedMargins(false)
    , ResectionClipOut(false)
    // Grid OFF by default -- the 1:1 locator marker carries the
    // resectogram<->surface correspondence; the display node's values
    // overwrite these uniforms on every update anyway.
    , GridDivisions(0)
    , GridThicknessFactor(0.0f)
    , LocatorPosition{ 0.0f, 0.0f, 0.0f }
    , LocatorRadius(0.0f)
  {
    this->RasToIjkMatrixT = vtkSmartPointer<vtkMatrix4x4>::New();
    this->IjkToTextureMatrixT = vtkSmartPointer<vtkMatrix4x4>::New();
  }

  vtkWeakPointer<vtkOpenGLBezierResectionPolyDataMapper> Parent;
  vtkSmartPointer<vtkMatrix4x4> RasToIjkMatrixT;
  vtkSmartPointer<vtkMatrix4x4> IjkToTextureMatrixT;
  vtkSmartPointer<vtkTextureObject> DistanceMapTexture;
  // Distance-map source image set from Python (ADR-0031); the texture above
  // is (re)built from it lazily in BuildBufferObjects once a GL context is
  // available.  DistanceMapBuiltMTime tracks the image MTime the live
  // texture was built from, so a changed volume triggers a rebuild.
  vtkSmartPointer<vtkImageData> DistanceMapImageData;
  vtkMTimeType DistanceMapBuiltMTime = 0;
  float ResectionMargin;
  float UncertaintyMargin;
  float ResectionMarginColor[3];
  float UncertaintyMarginColor[3];
  float ResectionColor[3];
  float ResectionGridColor[3];
  float ResectionOpacity;
  bool InterpolatedMargins;
  bool ResectionClipOut;
  unsigned int GridDivisions;
  float GridThicknessFactor;
  float LocatorPosition[3];
  float LocatorRadius;
};

//------------------------------------------------------------------------------
vtkStandardNewMacro(vtkOpenGLBezierResectionPolyDataMapper);

//------------------------------------------------------------------------------
vtkOpenGLBezierResectionPolyDataMapper::vtkOpenGLBezierResectionPolyDataMapper()
  : Impl(nullptr)
{
  this->Impl = std::make_unique<vtkInternal>(this);
}

//------------------------------------------------------------------------------
vtkOpenGLBezierResectionPolyDataMapper::~vtkOpenGLBezierResectionPolyDataMapper() {}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::PrintSelf(ostream& os, vtkIndent indent)
{
  Superclass::PrintSelf(os, indent);
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::BuildBufferObjects(vtkRenderer* ren, vtkActor* act)
{
  if (this->CurrentInput && this->HaveTCoords(this->CurrentInput))
  {
    auto renWin = vtkOpenGLRenderWindow::SafeDownCast(ren->GetRenderWindow());
    vtkOpenGLVertexBufferObjectCache* cache = renWin->GetVBOCache();
    auto tcoords = this->CurrentInput->GetPointData()->GetTCoords();
    this->VBOs->CacheDataArray("uvCoords", tcoords, cache, VTK_FLOAT);
  }

  // Build / refresh the 3D distance-map texture from the image data set via
  // SetDistanceMapImageData (ADR-0031).  Done here — not in the setter —
  // because the upload needs a live GL context (the render window), and
  // realize-then-bind on the live context is the ADR-0003 discipline.  The
  // texture is rebuilt only when the source image's MTime advances past the
  // one the current texture was built from, so steady-state renders do not
  // re-upload.  Mirrors v1 CreateAndTransferDistanceMapTexture, but uses the
  // base vtkTextureObject (single texture — no multi-texture sequencing).
  if (this->Impl->DistanceMapImageData)
  {
    vtkImageData* image = this->Impl->DistanceMapImageData;
    if (!this->Impl->DistanceMapTexture || image->GetMTime() > this->Impl->DistanceMapBuiltMTime)
    {
      auto renWin = vtkOpenGLRenderWindow::SafeDownCast(ren->GetRenderWindow());
      int dimensions[3] = { 0, 0, 0 };
      image->GetDimensions(dimensions);

      // Build only when there is a live GL context, the image is non-empty,
      // and its scalars are allocated: Create3DFromRaw on a null/short buffer
      // would upload garbage or abort.  NOTE: do NOT gate on
      // renWin->GetInitialized() here -- a Qt-managed
      // vtkGenericOpenGLRenderWindow never sets that flag (Qt owns the
      // context), so the gate would defer the build forever.  This method
      // runs inside the render pass, where the context is current by
      // construction; upload validity is judged by Create3DFromRaw's result
      // below.  Otherwise leave DistanceMapTexture untouched and do NOT
      // advance DistanceMapBuiltMTime, so the shader takes its
      // no-distance-map path and a later render retries once the
      // image/context is valid (ADR-0003: MRML and GL state must not
      // diverge).
      const bool canBuild = renWin != nullptr && dimensions[0] > 0 && dimensions[1] > 0 && dimensions[2] > 0 && image->GetScalarPointer() != nullptr;
      if (canBuild)
      {
        vtkNew<vtkTextureObject> texture;
        texture->SetContext(renWin);
        texture->SetWrapS(vtkTextureObject::ClampToBorder);
        texture->SetWrapT(vtkTextureObject::ClampToBorder);
        texture->SetWrapR(vtkTextureObject::ClampToBorder);
        texture->SetMinificationFilter(vtkTextureObject::Linear);
        texture->SetMagnificationFilter(vtkTextureObject::Linear);
        texture->SetBorderColor(1000.0f, 1000.0f, 0.0f, 0.0f);

        // Cache the texture + advance the built-MTime ONLY on a successful
        // upload.  Caching an upload that failed (e.g. the one-shot
        // format-resolution failure on an early, half-realized context)
        // permanently wedges the mapper: the MTime guard never retries, the
        // broken texture breaks the draw, and the surface renders invisible
        // for the rest of the session.
        if (texture->Create3DFromRaw(dimensions[0], dimensions[1], dimensions[2], image->GetNumberOfScalarComponents(), image->GetScalarType(), image->GetScalarPointer()))
        {
          this->Impl->DistanceMapTexture = texture;
          this->Impl->DistanceMapBuiltMTime = image->GetMTime();
        }
      }
    }
  }

  Superclass::BuildBufferObjects(ren, act);
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::ReplaceShaderValues(std::map<vtkShader::Type, vtkShader*> shaders, vtkRenderer* ren, vtkActor* actor)
{
  std::string VSSource = shaders[vtkShader::Vertex]->GetSource();
  std::string FSSource = shaders[vtkShader::Fragment]->GetSource();

  vtkShaderProgram::Substitute(VSSource,
                               "//VTK::PositionVC::Dec",
                               "//VTK::PositionVC::Dec\n"
                               "out vec4 vertexMCVSOutput;\n"
                               "out vec4 vertexWCVSOutput;\n"
                               "out vec4 vertexRASVSOutput;\n"
                               "in vec2  uvCoords;\n"
                               "out vec2 uvCoordsOutput;\n"
                               "uniform mat4 uShiftScale;\n"
                               "uniform mat4 uRasToIjk;\n"
                               "uniform mat4 uIjkToTexture;\n");

  vtkShaderProgram::Substitute(VSSource,
                               "//VTK::PositionVC::Impl",
                               "//VTK::PositionVC::Impl\n"
                               "vertexMCVSOutput = vertexMC;\n"
                               "uvCoordsOutput = uvCoords;\n"
                               "vertexWCVSOutput = uIjkToTexture*uRasToIjk*uShiftScale*vertexMC;\n"
                               "vertexRASVSOutput = uShiftScale*vertexMC;\n");

  vtkShaderProgram::Substitute(FSSource,
                               "//VTK::PositionVC::Dec",
                               "//VTK::PositionVC::Dec\n"
                               "#define M_PI 3.1415926535897932384626433832795\n"
                               "uniform sampler3D distanceTexture;\n"
                               "//vec4 fragPositionMC = vertexWCVSOutput;\n");

  vtkShaderProgram::Substitute(FSSource,
                               "//VTK::Color::Dec",
                               "//VTK::Color::Dec\n"
                               "uniform float uResectionMargin;\n"
                               "uniform float uUncertaintyMargin;\n"
                               "uniform float uResectionOpacity;\n"
                               "uniform vec3 uResectionMarginColor;\n"
                               "uniform vec3 uUncertaintyMarginColor;\n"
                               "uniform vec3 uResectionColor;\n"
                               "uniform vec3 uResectionGridColor;\n"
                               "uniform int uResectionClipOut;\n"
                               "uniform int uInterpolatedMargins;\n"
                               "uniform int uGridDivisions;\n"
                               "uniform float uGridThickness;\n"
                               "uniform vec3 uLocatorPosition;\n"
                               "uniform float uLocatorRadius;\n"
                               "in vec4 vertexWCVSOutput;\n"
                               "in vec4 vertexRASVSOutput;\n"
                               "in vec2 uvCoordsOutput;\n"
                               "vec4 fragPositionMC = vertexWCVSOutput;\n");

  vtkShaderProgram::Substitute(
    FSSource,
    "//VTK::Color::Impl",
    "//VTK::Color::Impl\n"
    "vec4 dist = texture(distanceTexture, fragPositionMC.xyz);\n"
    "float lowMargin = uResectionMargin - uUncertaintyMargin;\n"
    "float highMargin = uResectionMargin + uUncertaintyMargin;\n"
    // The place of a missing liver is filled with 1.0e6, and the texture border
    // is 1000, so only a missing liver lies above 1.0e5.
    "bool liverAbsent = dist[1] > 1.0e5;\n"
    "if(uResectionClipOut == 1 && dist[1] > 2.0 && !liverAbsent){\n"
    "  discard;\n"
    "}\n"

    "if(tan(uvCoordsOutput.x*M_PI*uGridDivisions)>10.0-uGridThickness || tan(uvCoordsOutput.y*M_PI*uGridDivisions)>10.0-uGridThickness){\n"
    "   ambientColor = uResectionGridColor;\n"
    "   diffuseColor = vec3(0.0);\n"
    "}\n"
    "else{\n"
    "  if(dist[0] < lowMargin){\n"
    "   ambientColor = uResectionMarginColor;\n"
    "   diffuseColor = vec3(0.0);\n"
    "  }\n"
    "  else if(dist[0] < highMargin){\n"
    "    if(uInterpolatedMargins == 0){\n"
    "     ambientColor = uUncertaintyMarginColor;\n"
    "     diffuseColor = vec3(0.0);\n"
    "    }\n"
    "    else{\n"
    "     ambientColor = mix(uResectionMarginColor, uUncertaintyMarginColor, "
    "     (dist[0]-lowMargin)/(highMargin-lowMargin));\n"
    "     ambientColor = ambientColor;\n"
    "     diffuseColor = vec3(0.0);\n"
    "    }\n"
    "  }\n"
    "  else{\n"
    "    ambientColor = uResectionColor;\n"
    "    diffuseColor = vec3(0.6);\n"
    "  }\n"

    "  vec3 topLeftColor = vec3(0.0, 1.0, 0.067);\n"
    "  vec3 topRightColor = vec3(1.0, 0.48, 0.0);\n"
    "  vec3 bottomLeftColor = vec3(0.66666666667, 0.00392156863, 1.0);\n"
    "  vec3 bottomRightColor = vec3(0.34117647058, 0.78039215686, 0.79607843137);\n"
    "  float borderSize = 0.025;\n"
    "  if ( (uvCoordsOutput.y > 0.5 && uvCoordsOutput.x < borderSize) || (uvCoordsOutput.y > 1.0 - borderSize && uvCoordsOutput.x < 0.5) ) {\n"
    "    ambientColor = bottomLeftColor;\n"
    "    diffuseColor = vec3(0.0);\n"
    "  } else if ( (uvCoordsOutput.x < 0.5 && uvCoordsOutput.y < borderSize) || (uvCoordsOutput.x < borderSize && uvCoordsOutput.y < 0.5) ) {\n"
    "    ambientColor = topLeftColor;\n"
    "    diffuseColor = vec3(0.0);\n"
    "  } else if ( (uvCoordsOutput.y > 0.5 && uvCoordsOutput.x > 1.0 - borderSize) || (uvCoordsOutput.y > 1.0 - borderSize && uvCoordsOutput.x > 0.5) ) {\n"
    "    ambientColor = bottomRightColor;\n"
    "    diffuseColor = vec3(0.0);\n"
    "  } else if ((uvCoordsOutput.x > 0.5 && uvCoordsOutput.y < borderSize) || (uvCoordsOutput.x > 1.0 - borderSize && uvCoordsOutput.y < 0.5) ) {\n"
    "    ambientColor = topRightColor;\n"
    "    diffuseColor = vec3(0.0);\n"
    "  }\n"

    // Locator marker (ADR-0025): draws on top of the corner markers where
    // they overlap.  uLocatorRadius == 0 is the off state.  The colour is
    // a placeholder white; the locator display node will drive it later.
    "  if (uLocatorRadius > 0.0 && distance(vertexRASVSOutput.xyz, uLocatorPosition) < uLocatorRadius) {\n"
    "    ambientColor = vec3(1.0, 0.0, 0.0);\n"
    "    diffuseColor = vec3(0.0);\n"
    "  }\n"
    "}\n");

  vtkShaderProgram::Substitute(FSSource,
                               "//VTK::Light::Impl",
                               "//VTK::Light::Impl\n"
                               "fragOutput0 = vec4(ambientColor+vec3(uvCoordsOutput,0.0)*0.00001 + diffuse + specular, uResectionOpacity);\n");

  shaders[vtkShader::Vertex]->SetSource(VSSource);
  shaders[vtkShader::Fragment]->SetSource(FSSource);
  Superclass::ReplaceShaderValues(shaders, ren, actor);
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetCameraShaderParameters(vtkOpenGLHelper& cellBO, vtkRenderer* ren, vtkActor* actor)
{
  vtkOpenGLVertexBufferObject* vvbo = this->VBOs->GetVBO("vertexMC");

  // TODO: maybe cache this?
  auto transform = vtkSmartPointer<vtkTransform>::New();
  transform->Identity();
  auto transformMatrix = vtkSmartPointer<vtkMatrix4x4>::New();

  if (vvbo && vvbo->GetCoordShiftAndScaleEnabled())
  {
    auto shift = vvbo->GetShift();
    auto scale = vvbo->GetScale();
    transform->Translate(shift[0], shift[1], shift[2]);
    transform->Scale(1.0 / scale[0], 1.0 / scale[1], 1.0 / scale[2]);
    transform->GetTranspose(transformMatrix);
  }

  if (cellBO.Program->IsUniformUsed("uShiftScale"))
  {
    cellBO.Program->SetUniformMatrix("uShiftScale", transformMatrix);
  }

  Superclass::SetCameraShaderParameters(cellBO, ren, actor);
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetMapperShaderParameters(vtkOpenGLHelper& cellBO, vtkRenderer* ren, vtkActor* actor)
{
  if (cellBO.Program->IsUniformUsed("distanceTexture"))
  {
    // Activate the 3D distance-map texture onto a texture unit at DRAW
    // time and bind the sampler3D uniform to the unit the texture object
    // actually lands on.  The texture is uploaded once on node-change in
    // vtkSlicerBezierSurfaceRepresentation3D::CreateAndTransferDistanceMapTexture
    // and threaded here via SetDistanceMapTextureObject().  Relying on a
    // one-time Bind() at creation (and a hardcoded unit 0) left the
    // sampler3D pointing at a unit with no live GL_TEXTURE_3D on a
    // subsequent render — the offscreen-render abort root cause (ADR-0003).
    if (this->Impl->DistanceMapTexture)
    {
      this->Impl->DistanceMapTexture->Activate();
      cellBO.Program->SetUniformi("distanceTexture", this->Impl->DistanceMapTexture->GetTextureUnit());
    }
    else
    {
      cellBO.Program->SetUniformi("distanceTexture", 0);
    }
  }

  if (cellBO.Program->IsUniformUsed("uRasToIjk"))
  {
    cellBO.Program->SetUniformMatrix("uRasToIjk", this->Impl->RasToIjkMatrixT);
  }

  if (cellBO.Program->IsUniformUsed("uIjkToTexture"))
  {
    cellBO.Program->SetUniformMatrix("uIjkToTexture", this->Impl->IjkToTextureMatrixT);
  }

  if (cellBO.Program->IsUniformUsed("uResectionMargin"))
  {
    cellBO.Program->SetUniformf("uResectionMargin", this->Impl->ResectionMargin);
  }

  if (cellBO.Program->IsUniformUsed("uUncertaintyMargin"))
  {
    cellBO.Program->SetUniformf("uUncertaintyMargin", this->Impl->UncertaintyMargin);
  }

  if (cellBO.Program->IsUniformUsed("uInterpolatedMargins"))
  {
    cellBO.Program->SetUniformi("uInterpolatedMargins", this->Impl->InterpolatedMargins);
  }

  if (cellBO.Program->IsUniformUsed("uResectionMarginColor"))
  {
    cellBO.Program->SetUniform3f("uResectionMarginColor", this->Impl->ResectionMarginColor);
  }

  if (cellBO.Program->IsUniformUsed("uUncertaintyMarginColor"))
  {
    cellBO.Program->SetUniform3f("uUncertaintyMarginColor", this->Impl->UncertaintyMarginColor);
  }

  if (cellBO.Program->IsUniformUsed("uResectionColor"))
  {
    cellBO.Program->SetUniform3f("uResectionColor", this->Impl->ResectionColor);
  }

  if (cellBO.Program->IsUniformUsed("uResectionGridColor"))
  {
    cellBO.Program->SetUniform3f("uResectionGridColor", this->Impl->ResectionGridColor);
  }

  if (cellBO.Program->IsUniformUsed("uResectionOpacity"))
  {
    cellBO.Program->SetUniformf("uResectionOpacity", this->Impl->ResectionOpacity);
  }

  if (cellBO.Program->IsUniformUsed("uResectionClipOut"))
  {
    cellBO.Program->SetUniformi("uResectionClipOut", this->Impl->ResectionClipOut);
  }

  if (cellBO.Program->IsUniformUsed("uGridDivisions"))
  {
    cellBO.Program->SetUniformi("uGridDivisions", this->Impl->GridDivisions);
  }

  if (cellBO.Program->IsUniformUsed("uGridThickness"))
  {
    cellBO.Program->SetUniformf("uGridThickness", this->Impl->GridThicknessFactor);
  }

  if (cellBO.Program->IsUniformUsed("uLocatorPosition"))
  {
    cellBO.Program->SetUniform3f("uLocatorPosition", this->Impl->LocatorPosition);
  }

  if (cellBO.Program->IsUniformUsed("uLocatorRadius"))
  {
    cellBO.Program->SetUniformf("uLocatorRadius", this->Impl->LocatorRadius);
  }

  Superclass::SetMapperShaderParameters(cellBO, ren, actor);
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::RenderPieceFinish(vtkRenderer* ren, vtkActor* act)
{
  if (this->Impl->DistanceMapTexture)
  {
    this->Impl->DistanceMapTexture->Deactivate();
  }
  Superclass::RenderPieceFinish(ren, act);
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetDistanceMapTextureObject(vtkTextureObject* texture)
{
  if (this->Impl->DistanceMapTexture == texture)
  {
    return;
  }
  this->Impl->DistanceMapTexture = texture;
  this->Modified();
}

//------------------------------------------------------------------------------
vtkTextureObject* vtkOpenGLBezierResectionPolyDataMapper::GetDistanceMapTextureObject() const
{
  return this->Impl->DistanceMapTexture;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetDistanceMapImageData(vtkImageData* imageData)
{
  if (this->Impl->DistanceMapImageData == imageData)
  {
    return;
  }
  this->Impl->DistanceMapImageData = imageData;
  // Force a texture (re)build on the next BuildBufferObjects, and drop the
  // current texture when the image is cleared so the sampler falls back to
  // the no-distance-map path (MRML state and GL state must not diverge —
  // ADR-0003).
  this->Impl->DistanceMapBuiltMTime = 0;
  if (imageData == nullptr)
  {
    this->Impl->DistanceMapTexture = nullptr;
  }
  this->Modified();
}

//------------------------------------------------------------------------------
vtkImageData* vtkOpenGLBezierResectionPolyDataMapper::GetDistanceMapImageData() const
{
  return this->Impl->DistanceMapImageData;
}

//------------------------------------------------------------------------------
const vtkMatrix4x4* vtkOpenGLBezierResectionPolyDataMapper::GetRasToIjkMatrixT() const
{
  return this->Impl->RasToIjkMatrixT;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetRasToIjkMatrixT(const vtkMatrix4x4* matrix)
{
  if (matrix == nullptr)
  {
    return;
  }

  this->Impl->RasToIjkMatrixT->DeepCopy(matrix);
  this->Modified();
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetRasToIjkMatrix(const vtkMatrix4x4* matrix)
{
  if (matrix == nullptr)
  {
    return;
  }

  this->Impl->RasToIjkMatrixT->DeepCopy(matrix);
  this->Impl->RasToIjkMatrixT->Transpose();
  this->Modified();
}

//------------------------------------------------------------------------------
const vtkMatrix4x4* vtkOpenGLBezierResectionPolyDataMapper::GetIjkToTextureMatrixT() const
{
  return this->Impl->IjkToTextureMatrixT;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetIjkToTextureMatrixT(const vtkMatrix4x4* matrix)
{
  if (matrix == nullptr)
  {
    return;
  }

  this->Impl->IjkToTextureMatrixT->DeepCopy(matrix);
  this->Modified();
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetIjkToTextureMatrix(const vtkMatrix4x4* matrix)
{
  if (matrix == nullptr)
  {
    return;
  }

  this->Impl->IjkToTextureMatrixT->DeepCopy(matrix);
  this->Impl->IjkToTextureMatrixT->Transpose();
  this->Modified();
}
//------------------------------------------------------------------------------
float vtkOpenGLBezierResectionPolyDataMapper::GetResectionMargin() const
{
  return this->Impl->ResectionMargin;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetResectionMargin(float margin)
{
  this->Impl->ResectionMargin = margin;
  this->Modified();
}

//------------------------------------------------------------------------------
float vtkOpenGLBezierResectionPolyDataMapper::GetUncertaintyMargin() const
{
  return this->Impl->UncertaintyMargin;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetUncertaintyMargin(float margin)
{
  this->Impl->UncertaintyMargin = margin;
  this->Modified();
}

//------------------------------------------------------------------------------
const float* vtkOpenGLBezierResectionPolyDataMapper::GetResectionMarginColor() const
{
  return this->Impl->ResectionMarginColor;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetResectionMarginColor(float color[3])
{
  this->Impl->ResectionMarginColor[0] = color[0];
  this->Impl->ResectionMarginColor[1] = color[1];
  this->Impl->ResectionMarginColor[2] = color[2];
  this->Modified();
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetResectionMarginColor(float red, float green, float blue)
{
  this->Impl->ResectionMarginColor[0] = red;
  this->Impl->ResectionMarginColor[1] = green;
  this->Impl->ResectionMarginColor[2] = blue;
  this->Modified();
}

//------------------------------------------------------------------------------
const float* vtkOpenGLBezierResectionPolyDataMapper::GetUncertaintyMarginColor() const
{
  return this->Impl->UncertaintyMarginColor;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetUncertaintyMarginColor(float color[3])
{
  this->Impl->UncertaintyMarginColor[0] = color[0];
  this->Impl->UncertaintyMarginColor[1] = color[1];
  this->Impl->UncertaintyMarginColor[2] = color[2];
  this->Modified();
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetUncertaintyMarginColor(float red, float green, float blue)
{
  this->Impl->UncertaintyMarginColor[0] = red;
  this->Impl->UncertaintyMarginColor[1] = green;
  this->Impl->UncertaintyMarginColor[2] = blue;
  this->Modified();
}

//------------------------------------------------------------------------------
const float* vtkOpenGLBezierResectionPolyDataMapper::GetResectionColor() const
{
  return this->Impl->ResectionColor;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetResectionColor(float color[3])
{
  this->Impl->ResectionColor[0] = color[0];
  this->Impl->ResectionColor[1] = color[1];
  this->Impl->ResectionColor[2] = color[2];
  this->Modified();
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetResectionColor(float red, float green, float blue)
{
  this->Impl->ResectionColor[0] = red;
  this->Impl->ResectionColor[1] = green;
  this->Impl->ResectionColor[2] = blue;
  this->Modified();
}

//------------------------------------------------------------------------------
const float* vtkOpenGLBezierResectionPolyDataMapper::GetResectionGridColor() const
{
  return this->Impl->ResectionGridColor;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetResectionGridColor(float color[3])
{
  this->Impl->ResectionGridColor[0] = color[0];
  this->Impl->ResectionGridColor[1] = color[1];
  this->Impl->ResectionGridColor[2] = color[2];
  this->Modified();
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetResectionGridColor(float red, float green, float blue)
{
  this->Impl->ResectionGridColor[0] = red;
  this->Impl->ResectionGridColor[1] = green;
  this->Impl->ResectionGridColor[2] = blue;
  this->Modified();
}

//------------------------------------------------------------------------------
float vtkOpenGLBezierResectionPolyDataMapper::GetResectionOpacity() const
{
  return this->Impl->ResectionOpacity;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetResectionOpacity(float margin)
{
  this->Impl->ResectionOpacity = margin;
  this->Modified();
}

//------------------------------------------------------------------------------
bool vtkOpenGLBezierResectionPolyDataMapper::GetResectionClipOut() const
{
  return this->Impl->ResectionClipOut;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetResectionClipOut(bool clipOut)
{
  this->Impl->ResectionClipOut = clipOut;
  this->Modified();
}

//------------------------------------------------------------------------------
bool vtkOpenGLBezierResectionPolyDataMapper::GetInterpolatedMargins() const
{
  return this->Impl->InterpolatedMargins;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetInterpolatedMargins(bool clipOut)
{
  this->Impl->InterpolatedMargins = clipOut;
  this->Modified();
}

//------------------------------------------------------------------------------
unsigned int vtkOpenGLBezierResectionPolyDataMapper::GetGridDivisions() const
{
  return this->Impl->GridDivisions;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetGridDivisions(unsigned int divisions)
{
  this->Impl->GridDivisions = divisions;
  this->Modified();
}

//------------------------------------------------------------------------------
float vtkOpenGLBezierResectionPolyDataMapper::GetGridThicknessFactor() const
{
  return this->Impl->GridThicknessFactor;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetGridThicknessFactor(float thickness)
{
  this->Impl->GridThicknessFactor = thickness;
  this->Modified();
}

//------------------------------------------------------------------------------
const float* vtkOpenGLBezierResectionPolyDataMapper::GetLocatorPosition() const
{
  return this->Impl->LocatorPosition;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetLocatorPosition(float position[3])
{
  this->Impl->LocatorPosition[0] = position[0];
  this->Impl->LocatorPosition[1] = position[1];
  this->Impl->LocatorPosition[2] = position[2];
  this->Modified();
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetLocatorPosition(float x, float y, float z)
{
  this->Impl->LocatorPosition[0] = x;
  this->Impl->LocatorPosition[1] = y;
  this->Impl->LocatorPosition[2] = z;
  this->Modified();
}

//------------------------------------------------------------------------------
float vtkOpenGLBezierResectionPolyDataMapper::GetLocatorRadius() const
{
  return this->Impl->LocatorRadius;
}

//------------------------------------------------------------------------------
void vtkOpenGLBezierResectionPolyDataMapper::SetLocatorRadius(float radius)
{
  this->Impl->LocatorRadius = radius;
  this->Modified();
}

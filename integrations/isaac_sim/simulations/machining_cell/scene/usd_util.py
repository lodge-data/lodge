"""USD helpers: movable parts (Rig), materials, lights, prim search. Needs pxr."""

from __future__ import annotations

import math

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade, Vt


def find_prim(root: Usd.Prim, name: str) -> Usd.Prim:
    """First descendant of root with this name. Raises when the asset lacks it."""
    for prim in Usd.PrimRange(root):
        if prim.GetName() == name:
            return prim
    raise KeyError(f"{root.GetPath()} has no prim named {name}")


def has_prim(root: Usd.Prim, name: str) -> bool:
    return any(p.GetName() == name for p in Usd.PrimRange(root))


def translate(x: float, y: float, z: float) -> Gf.Matrix4d:
    return Gf.Matrix4d().SetTranslate(Gf.Vec3d(x, y, z))


def rotate(axis: str, deg: float) -> Gf.Matrix4d:
    vec = {"x": Gf.Vec3d(1, 0, 0), "y": Gf.Vec3d(0, 1, 0), "z": Gf.Vec3d(0, 0, 1)}[axis]
    return Gf.Matrix4d().SetRotate(Gf.Rotation(vec, deg))


class Rig:
    """A prim animated through one transform op. `set(delta)` places it at delta * base, so a
    rotation turns about the prim's own origin and a translation moves along its parent's axes."""

    def __init__(self, prim: Usd.Prim):
        self.prim = prim
        xf = UsdGeom.Xformable(prim)
        self.base = xf.GetLocalTransformation()
        xf.ClearXformOpOrder()
        self.op = xf.AddTransformOp()
        self.op.Set(self.base)
        self._last: Gf.Matrix4d | None = None

    def set(self, delta: Gf.Matrix4d) -> None:
        if self._last is not None and delta == self._last:
            return
        self._last = delta
        self.op.Set(delta * self.base)

    def readback(self) -> Gf.Matrix4d:
        """The matrix currently authored on the prim, to prove the scene took the command."""
        return self.op.Get()


def matrix_trs(x: float, y: float, z: float, yaw_deg: float, scale: float = 1.0) -> Gf.Matrix4d:
    return (
        Gf.Matrix4d().SetScale(Gf.Vec3d(scale, scale, scale))
        * rotate("z", yaw_deg)
        * translate(x, y, z)
    )


class SimpleMaterial:
    """UsdPreviewSurface material, with optional emission. Created once, bound many times."""

    def __init__(
        self,
        stage: Usd.Stage,
        path: str,
        base=(0.5, 0.5, 0.5),
        rough=0.5,
        metal=0.0,
        emissive=None,
        opacity=1.0,
        ior=None,
    ):
        self.mat = UsdShade.Material.Define(stage, path)
        sh = UsdShade.Shader.Define(stage, f"{path}/Shader")
        sh.CreateIdAttr("UsdPreviewSurface")
        sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*base))
        sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(rough)
        sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metal)
        sh.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(opacity)
        if ior is not None:
            sh.CreateInput("ior", Sdf.ValueTypeNames.Float).Set(ior)
        if emissive is not None:
            sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emissive))
        self.mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")

    def bind(self, prim: Usd.Prim) -> None:
        UsdShade.MaterialBindingAPI.Apply(prim).Bind(
            self.mat, UsdShade.Tokens.strongerThanDescendants
        )


def add_box(
    stage: Usd.Stage, path: str, centre, size, material: SimpleMaterial | None = None
) -> UsdGeom.Cube:
    cube = UsdGeom.Cube.Define(stage, path)
    cube.CreateSizeAttr(1.0)
    cube.AddTranslateOp().Set(Gf.Vec3d(*centre))
    cube.AddScaleOp().Set(Gf.Vec3f(*size))
    if material is not None:
        material.bind(cube.GetPrim())
    return cube


def add_rect_light(
    stage: Usd.Stage,
    path: str,
    pos,
    width: float,
    height: float,
    intensity: float,
    temperature: float = 4800.0,
) -> UsdLux.RectLight:
    lamp = UsdLux.RectLight.Define(stage, path)
    lamp.CreateWidthAttr(width)
    lamp.CreateHeightAttr(height)
    lamp.CreateIntensityAttr(intensity)
    lamp.CreateColorTemperatureAttr(temperature)
    lamp.CreateEnableColorTemperatureAttr(True)
    UsdGeom.Xformable(lamp.GetPrim()).AddTranslateOp().Set(Gf.Vec3d(*pos))
    return lamp


def add_sphere_light(
    stage: Usd.Stage, path: str, pos, radius: float, intensity: float, temperature: float = 5200.0
) -> UsdLux.SphereLight:
    lamp = UsdLux.SphereLight.Define(stage, path)
    lamp.CreateRadiusAttr(radius)
    # a lamp inside a machine must light the work, not show up as a glowing disc in the window
    lamp.GetPrim().CreateAttribute("visibleInPrimaryRay", Sdf.ValueTypeNames.Bool).Set(False)
    lamp.CreateIntensityAttr(intensity)
    lamp.CreateColorTemperatureAttr(temperature)
    lamp.CreateEnableColorTemperatureAttr(True)
    UsdGeom.Xformable(lamp.GetPrim()).AddTranslateOp().Set(Gf.Vec3d(*pos))
    return lamp


def look_at_matrix(eye, target) -> Gf.Matrix4d:
    view = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*target), Gf.Vec3d(0, 0, 1))
    return view.GetInverse()


def smoothstep(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return u * u * (3.0 - 2.0 * u)


def sin01(x: float) -> float:
    return 0.5 + 0.5 * math.sin(x)


class TexturedMaterial:
    """UsdPreviewSurface with a diffuse texture; `alpha` also drives opacity (RGBA decals)."""

    def __init__(
        self,
        stage: Usd.Stage,
        path: str,
        texture: str,
        rough=0.6,
        metal=0.0,
        alpha=False,
        emissive_scale: float = 0.0,
    ):
        self.mat = UsdShade.Material.Define(stage, path)
        sh = UsdShade.Shader.Define(stage, f"{path}/Shader")
        sh.CreateIdAttr("UsdPreviewSurface")
        reader = UsdShade.Shader.Define(stage, f"{path}/st")
        reader.CreateIdAttr("UsdPrimvarReader_float2")
        reader.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")
        tex = UsdShade.Shader.Define(stage, f"{path}/tex")
        tex.CreateIdAttr("UsdUVTexture")
        tex.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(texture)
        tex.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
        tex.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
        tex.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(
            reader.ConnectableAPI(), "result"
        )
        tex.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
        tex.CreateOutput("a", Sdf.ValueTypeNames.Float)
        sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(
            tex.ConnectableAPI(), "rgb"
        )
        sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(rough)
        sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metal)
        if alpha:
            sh.CreateInput("opacity", Sdf.ValueTypeNames.Float).ConnectToSource(
                tex.ConnectableAPI(), "a"
            )
        if emissive_scale:
            sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(
                tex.ConnectableAPI(), "rgb"
            )
        self.mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")

    def bind(self, prim: Usd.Prim) -> None:
        UsdShade.MaterialBindingAPI.Apply(prim).Bind(
            self.mat, UsdShade.Tokens.strongerThanDescendants
        )


def add_quad(
    stage: Usd.Stage, path: str, corners, repeat=(1.0, 1.0), material=None
) -> UsdGeom.Mesh:
    """A flat quad (corners in order around the face, counter-clockwise seen from the front) with
    UVs running 0..repeat, so a texture can tile or stretch."""
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(*c) for c in corners]))
    mesh.CreateFaceVertexCountsAttr(Vt.IntArray([4]))
    mesh.CreateFaceVertexIndicesAttr(Vt.IntArray([0, 1, 2, 3]))
    mesh.CreateSubdivisionSchemeAttr("none")
    a = Gf.Vec3f(*corners[1]) - Gf.Vec3f(*corners[0])
    b = Gf.Vec3f(*corners[3]) - Gf.Vec3f(*corners[0])
    n = Gf.Cross(a, b).GetNormalized()
    mesh.CreateNormalsAttr(Vt.Vec3fArray([n] * 4))
    mesh.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)
    st = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar(
        "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying
    )
    ru, rv = repeat
    st.Set(Vt.Vec2fArray([Gf.Vec2f(0, 0), Gf.Vec2f(ru, 0), Gf.Vec2f(ru, rv), Gf.Vec2f(0, rv)]))
    if material is not None:
        material.bind(mesh.GetPrim())
    return mesh

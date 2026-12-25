"""Make Blender USD exports referenceable from Isaac and verify them (run with Isaac's python).

usage: python post_usd.py <asset.usd> [<asset.usd> ...]
For each asset whose root prim has the same name as the file: set it as the default prim, force
Z up / meters, check triangles and normals, then call the plant-twin fix_usd_materials.fix() that
moves the materials under the default prim and caps emissive strength. Writes <asset>_isaac.usd.
"""

import sys
from pathlib import Path

from pxr import Usd, UsdGeom

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "landing" / "tools" / "plant-twin"))
import fix_usd_materials  # noqa: E402


def prepare(path: Path) -> None:
    stage = Usd.Stage.Open(str(path))
    root = stage.GetPrimAtPath("/" + path.stem)
    if not root:
        raise SystemExit(f"{path}: no root prim /{path.stem}")
    stage.SetDefaultPrim(root)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    # RTX gives clear glass a full Fresnel reflection of the bright roof unless the index of
    # refraction is near 1: the reflections smothered the spindle behind the window.
    for prim in stage.Traverse():
        if prim.GetTypeName() == "Material" and prim.GetName().startswith("glass"):
            for shader in prim.GetChildren():
                ior = shader.GetAttribute("inputs:ior")
                if ior:
                    ior.Set(1.03)
                    shader.GetAttribute("inputs:roughness").Set(0.35)
    stage.GetRootLayer().Save()
    cache = UsdGeom.BBoxCache(0, [UsdGeom.Tokens.default_], True)
    rng = cache.ComputeWorldBound(root).ComputeAlignedRange()
    meshes = [p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh)]
    no_normals = [p for p in meshes if not UsdGeom.Mesh(p).GetNormalsAttr().HasValue()]
    tris = sum(sum(c - 2 for c in UsdGeom.Mesh(p).GetFaceVertexCountsAttr().Get()) for p in meshes)
    print(
        f"POST {path.name} meshes={len(meshes)} tris={tris} no_normals={len(no_normals)}"
        f" bbox_min={tuple(round(v, 3) for v in rng.GetMin())}"
        f" bbox_max={tuple(round(v, 3) for v in rng.GetMax())}",
        flush=True,
    )


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        asset = Path(arg)
        prepare(asset)
        fix_usd_materials.fix(asset)

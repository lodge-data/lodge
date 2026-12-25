"""Shared Blender library for the machining-cell assets.

Conventions (same as landing/tools/plant-twin/blender/fabkit): meters, Z up, asset origin at the
floor centre, geometry authored in WORLD coordinates. `part()` shifts the vertices into the local
frame of the parent pivot, so a moving part rotates and slides about its true pivot.

No textures: every material is a constant Principled BSDF, so the USD export is self-contained.
Run inside Blender 5.0.1: blender -b --python build_vmc.py
"""

import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix
from mathutils import Vector as V
from mathutils.bvhtree import BVHTree

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
OUT = os.environ.get("MC_OUT", os.path.expanduser("~/lodge-film-work/machining-cell/assets"))
PI = math.pi
S = dict(parts=[], origin={}, mats={}, coll=None, cutters=[])

# key: dict(base, metal, rough, emit, emit_s, alpha, coat). Colours are linear RGB.
MATS = {
    "enclosure": dict(base=(0.74, 0.76, 0.77), rough=0.42, coat=0.25),
    "enclosure_dark": dict(base=(0.045, 0.05, 0.055), rough=0.5),
    "panel_grey": dict(base=(0.28, 0.30, 0.32), rough=0.5, metal=0.2),
    "cast": dict(base=(0.17, 0.19, 0.21), metal=0.6, rough=0.55),
    "steel": dict(base=(0.60, 0.61, 0.62), metal=1.0, rough=0.34),
    "steel_dark": dict(base=(0.16, 0.17, 0.18), metal=0.9, rough=0.42),
    "stainless": dict(base=(0.78, 0.79, 0.80), metal=0.45, rough=0.48),
    "chrome": dict(base=(0.80, 0.80, 0.82), metal=1.0, rough=0.1),
    "glass": dict(base=(0.20, 0.24, 0.26), rough=0.10, alpha=0.05, spec=0.02),
    "enclosure_b": dict(base=(0.66, 0.68, 0.70), rough=0.45, coat=0.2),
    "grime_a": dict(base=(0.04, 0.035, 0.03), rough=0.9, alpha=0.60),
    "grime_b": dict(base=(0.04, 0.035, 0.03), rough=0.9, alpha=0.36),
    "grime_c": dict(base=(0.04, 0.035, 0.03), rough=0.9, alpha=0.18),
    "oil_streak": dict(base=(0.02, 0.018, 0.015), rough=0.3, alpha=0.5),
    "brushed": dict(base=(0.68, 0.69, 0.70), metal=1.0, rough=0.4),
    "bellows": dict(base=(0.025, 0.025, 0.03), rough=0.75),
    "conduit_orange": dict(base=(0.75, 0.28, 0.02), rough=0.5),
    "hazard_black": dict(base=(0.015, 0.015, 0.015), rough=0.6),
    "chips": dict(base=(0.45, 0.46, 0.47), metal=1.0, rough=0.5),
    "rubber": dict(base=(0.015, 0.015, 0.016), rough=0.8),
    "black": dict(base=(0.01, 0.01, 0.012), rough=0.55),
    "accent_teal": dict(base=(0.02, 0.38, 0.42), rough=0.4, coat=0.3),
    "accent_blue": dict(base=(0.03, 0.14, 0.50), rough=0.4, coat=0.3),
    "accent_orange": dict(base=(0.85, 0.30, 0.03), rough=0.4, coat=0.3),
    "accent_grey": dict(base=(0.20, 0.22, 0.25), rough=0.4, coat=0.3),
    "yellow": dict(base=(0.85, 0.62, 0.02), rough=0.45),
    "red": dict(base=(0.75, 0.02, 0.01), rough=0.4),
    "green": dict(base=(0.02, 0.5, 0.06), rough=0.4),
    "screen": dict(base=(0.01, 0.015, 0.02), rough=0.15, emit=(0.08, 0.28, 0.5), emit_s=0.9),
    "led_white": dict(base=(0.8, 0.8, 0.8), emit=(1.0, 0.97, 0.9), emit_s=2.5),
    "lamp_off_red": dict(base=(0.30, 0.02, 0.015), rough=0.2, alpha=0.8),
    "lamp_off_amber": dict(base=(0.34, 0.16, 0.01), rough=0.2, alpha=0.8),
    "lamp_off_green": dict(base=(0.02, 0.22, 0.04), rough=0.2, alpha=0.8),
    "lamp_off_blue": dict(base=(0.02, 0.06, 0.30), rough=0.2, alpha=0.8),
    "granite_black": dict(base=(0.012, 0.012, 0.014), rough=0.1, coat=0.6),
    "granite_grey": dict(base=(0.16, 0.16, 0.17), rough=0.2, coat=0.3),
    "galv": dict(base=(0.55, 0.57, 0.58), metal=0.9, rough=0.5),
    "rack_blue": dict(base=(0.03, 0.16, 0.50), rough=0.45),
    "rack_orange": dict(base=(0.85, 0.28, 0.02), rough=0.45),
    "tote_blue": dict(base=(0.04, 0.20, 0.55), rough=0.55),
    "tote_grey": dict(base=(0.30, 0.32, 0.33), rough=0.55),
    "tote_red": dict(base=(0.55, 0.04, 0.03), rough=0.55),
    "wood": dict(base=(0.38, 0.26, 0.14), rough=0.7),
    "cardboard": dict(base=(0.45, 0.33, 0.20), rough=0.8),
    "oil": dict(base=(0.03, 0.025, 0.02), rough=0.3),
    "blank_manifold": dict(base=(0.55, 0.57, 0.60), metal=0.9, rough=0.55),
    "blank_bracket": dict(base=(0.78, 0.55, 0.25), metal=0.9, rough=0.5),
    "blank_shaft": dict(base=(0.42, 0.46, 0.52), metal=0.9, rough=0.5),
    "blank_valve_body": dict(base=(0.56, 0.28, 0.18), metal=0.85, rough=0.55),
    "machined": dict(base=(0.86, 0.87, 0.88), metal=1.0, rough=0.22),
}


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.unit_settings.system = "METRIC"
    sc.unit_settings.scale_length = 1.0
    sc.unit_settings.length_unit = "METERS"
    S.update(parts=[], origin={}, mats={}, coll=sc.collection, cutters=[])


def mat(key):
    if key in S["mats"]:
        return S["mats"][key]
    spec = MATS[key]
    m = bpy.data.materials.new(key)
    m.use_nodes = True
    nt = m.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    b = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(b.outputs["BSDF"], out.inputs["Surface"])
    b.inputs["Base Color"].default_value = (*spec["base"], 1)
    b.inputs["Metallic"].default_value = spec.get("metal", 0.0)
    b.inputs["Roughness"].default_value = spec.get("rough", 0.5)
    if "spec" in spec:
        b.inputs["Specular IOR Level"].default_value = spec["spec"]
    if spec.get("coat"):
        b.inputs["Coat Weight"].default_value = spec["coat"]
        b.inputs["Coat Roughness"].default_value = 0.08
    if "emit" in spec:
        b.inputs["Emission Color"].default_value = (*spec["emit"], 1)
        b.inputs["Emission Strength"].default_value = spec.get("emit_s", 1.0)
    if "alpha" in spec:
        b.inputs["Alpha"].default_value = spec["alpha"]
        m.surface_render_method = "BLENDED"
    S["mats"][key] = m
    return m


def empty(name, loc=(0, 0, 0), parent=None, size=0.08):
    """A pivot. `loc` is in WORLD coordinates."""
    o = bpy.data.objects.new(name, None)
    o.empty_display_type = "PLAIN_AXES"
    o.empty_display_size = size
    S["coll"].objects.link(o)
    parent_world = S["origin"].get(parent.name, V((0, 0, 0))) if parent else V((0, 0, 0))
    S["origin"][name] = V(loc)
    if parent:
        o.parent = parent
    o.location = V(loc) - parent_world
    return o


def origin_of(o):
    return S["origin"].get(o.name, V((0, 0, 0))) if o else V((0, 0, 0))


def rotx(deg):
    return Matrix.Rotation(math.radians(deg), 3, "X")


def roty(deg):
    return Matrix.Rotation(math.radians(deg), 3, "Y")


def rotz(deg):
    return Matrix.Rotation(math.radians(deg), 3, "Z")


class B:
    """bmesh geometry accumulator."""

    def __init__(self):
        self.bm = bmesh.new()

    def box(self, c, s, rot=None):
        m = (
            Matrix.Translation(V(c))
            @ (rot.to_4x4() if rot is not None else Matrix.Identity(4))
            @ Matrix.Diagonal((s[0], s[1], s[2], 1.0))
        )
        bmesh.ops.create_cube(self.bm, size=1.0, matrix=m)
        return self

    def boxp(self, p0, p1):
        p0, p1 = V(p0), V(p1)
        return self.box((p0 + p1) / 2, (abs(p1.x - p0.x), abs(p1.y - p0.y), abs(p1.z - p0.z)))

    def cyl(self, p0, p1, r, r2=None, seg=24, cap=True):
        p0, p1 = V(p0), V(p1)
        d = p1 - p0
        if d.length < 1e-9:
            return self
        up = "Y" if abs(d.normalized().y) < 0.99 else "X"
        rot = d.to_track_quat("Z", up).to_matrix().to_4x4()
        m = Matrix.Translation((p0 + p1) / 2) @ rot
        bmesh.ops.create_cone(
            self.bm,
            cap_ends=cap,
            cap_tris=False,
            segments=seg,
            radius1=r,
            radius2=(r if r2 is None else r2),
            depth=d.length,
            matrix=m,
        )
        return self

    def sphere(self, c, r, seg=16):
        bmesh.ops.create_uvsphere(
            self.bm,
            u_segments=seg,
            v_segments=max(seg // 2, 6),
            radius=r,
            matrix=Matrix.Translation(V(c)),
        )
        return self

    def prism(self, origin, u_axis, v_axis, pts2d, t0, t1):
        """Extrude the polygon pts2d (u, v), drawn in the u_axis/v_axis plane, from t0 to t1."""
        u_axis, v_axis = V(u_axis).normalized(), V(v_axis).normalized()
        n = u_axis.cross(v_axis).normalized()
        o = V(origin)
        lo = [self.bm.verts.new(o + u_axis * u + v_axis * v + n * t0) for (u, v) in pts2d]
        hi = [self.bm.verts.new(o + u_axis * u + v_axis * v + n * t1) for (u, v) in pts2d]
        count = len(pts2d)
        self.bm.faces.new(lo[::-1])
        self.bm.faces.new(hi)
        for i in range(count):
            j = (i + 1) % count
            self.bm.faces.new([lo[i], lo[j], hi[j], hi[i]])
        return self


def part(name, b, matkey="enclosure", parent=None, bevel=0.002, segments=2, cut=None):
    """Turn a builder into a mesh object, parented to a pivot, in that pivot's local frame.

    `cut` is a second builder subtracted from the part with an exact boolean."""
    bm = b.bm
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    org = origin_of(parent)
    if org.length > 0:
        bmesh.ops.translate(bm, vec=-org, verts=bm.verts)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    o = bpy.data.objects.new(name, me)
    S["coll"].objects.link(o)
    if parent:
        o.parent = parent
    me.materials.append(mat(matkey))
    if cut is not None:
        cb = cut.bm
        bmesh.ops.recalc_face_normals(cb, faces=cb.faces)
        if org.length > 0:
            bmesh.ops.translate(cb, vec=-org, verts=cb.verts)
        cm = bpy.data.meshes.new(name + "_cut")
        cb.to_mesh(cm)
        cb.free()
        co = bpy.data.objects.new(name + "_cutter", cm)
        S["coll"].objects.link(co)
        co.parent = parent
        S["cutters"].append(co)
        bo = o.modifiers.new("cut", "BOOLEAN")
        bo.operation = "DIFFERENCE"
        bo.solver = "EXACT"
        bo.object = co
    if bevel > 0:
        mod = o.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = segments
        mod.limit_method = "ANGLE"
        mod.angle_limit = math.radians(40)
        mod.harden_normals = True
        mod.use_clamp_overlap = True
        wn = o.modifiers.new("wn", "WEIGHTED_NORMAL")
        wn.mode = "FACE_AREA"
        wn.weight = 50
    tm = o.modifiers.new("tri", "TRIANGULATE")
    tm.quad_method = "BEAUTY"
    tm.ngon_method = "BEAUTY"
    S["parts"].append(o)
    return o


def finalize():
    """Apply every modifier in one depsgraph pass."""
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    for o in S["parts"]:
        ev = o.evaluated_get(dg)
        new_me = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
        old = o.data
        o.modifiers.clear()
        o.data = new_me
        bpy.data.meshes.remove(old)
        new_me.name = o.name
    for co in S["cutters"]:
        me = co.data
        bpy.data.objects.remove(co)
        bpy.data.meshes.remove(me)
    S["cutters"] = []


def world_bounds():
    bpy.context.view_layer.update()
    mn, mx, tris = V((1e9,) * 3), V((-1e9,) * 3), 0
    for o in bpy.data.objects:
        if o.type != "MESH":
            continue
        o.data.calc_loop_triangles()
        tris += len(o.data.loop_triangles)
        for v in o.data.vertices:
            w = o.matrix_world @ v.co
            for i in range(3):
                mn[i], mx[i] = min(mn[i], w[i]), max(mx[i], w[i])
    return mn, mx, tris


def report():
    mn, mx, tris = world_bounds()
    size = tuple(round(mx[i] - mn[i], 3) for i in range(3))
    print(
        f"BBOX min={tuple(round(x, 3) for x in mn)} max={tuple(round(x, 3) for x in mx)}"
        f" size={size} tris={tris}"
    )


def export_usd(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    bpy.ops.object.select_all(action="SELECT")
    props = bpy.ops.wm.usd_export.get_rna_type().properties.keys()
    kw = dict(
        filepath=path,
        selected_objects_only=False,
        export_animation=False,
        export_hair=False,
        export_uvmaps=False,
        export_normals=True,
        export_materials=True,
        generate_preview_surface=True,
        export_textures_mode="NEW",
        overwrite_textures=True,
        relative_paths=True,
        use_instancing=False,
        convert_orientation=False,
        export_global_forward_selection="NEGATIVE_Y",
        export_global_up_selection="Z",
        convert_scene_units="METERS",
        root_prim_path="/",
        evaluation_mode="RENDER",
    )
    bpy.ops.wm.usd_export(**{k: v for k, v in kw.items() if k in props})


def save_all(name, sidecar=None, strict_audit=True):
    finalize()
    report()
    audit(strict=strict_audit)
    os.makedirs(f"{OUT}/blend", exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=f"{OUT}/blend/{name}.blend")
    export_usd(f"{OUT}/usd/{name}.usd")
    if sidecar is not None:
        with open(f"{OUT}/usd/{name}.json", "w", encoding="utf-8") as fh:
            json.dump(sidecar, fh, indent=1)


# --------------------------------------------------------------------------------------------------
# audit: every mesh island must touch a chain of islands that reaches the floor (no floating parts)
# --------------------------------------------------------------------------------------------------

TOL = 0.006


def _islands():
    bpy.context.view_layer.update()
    islands = []
    for o in bpy.data.objects:
        if o.type != "MESH":
            continue
        me, mw = o.data, o.matrix_world
        parent = list(range(len(me.vertices)))

        def find(x, parent=parent):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for p in me.polygons:
            r0 = find(p.vertices[0])
            for v in p.vertices[1:]:
                r = find(v)
                if r != r0:
                    parent[r] = r0
        groups, polys = {}, {}
        for v in range(len(me.vertices)):
            groups.setdefault(find(v), []).append(v)
        for p in me.polygons:
            polys.setdefault(find(p.vertices[0]), []).append(tuple(p.vertices))
        co = [mw @ v.co for v in me.vertices]
        for root, verts in groups.items():
            if root not in polys:
                continue
            index = {v: i for i, v in enumerate(verts)}
            pts = [co[v] for v in verts]
            faces = [tuple(index[v] for v in poly) for poly in polys[root]]
            mn = V((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
            mx = V((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
            islands.append(dict(obj=o.name, pts=pts, polys=faces, mn=mn, mx=mx, bvh=None))
    return islands


def _bvh(isl):
    if isl["bvh"] is None:
        isl["bvh"] = BVHTree.FromPolygons(isl["pts"], isl["polys"], all_triangles=False)
    return isl["bvh"]


def _samples(isl):
    """Vertices plus face centres, so a flat face resting on another counts as touching."""
    if "samples" not in isl:
        pts = isl["pts"]
        centres = [sum((pts[i] for i in poly), V((0, 0, 0))) / len(poly) for poly in isl["polys"]]
        both = pts + centres
        isl["samples"] = both[:: max(1, len(both) // 160)]
    return isl["samples"]


def _touch(a, b):
    for ax in range(3):
        if a["mn"][ax] > b["mx"][ax] + TOL or b["mn"][ax] > a["mx"][ax] + TOL:
            return False
    for src, dst in ((a, b), (b, a)):
        bvh = _bvh(dst)
        for v in _samples(src):
            hit = bvh.find_nearest(v)
            if hit[0] is not None and hit[3] <= TOL:
                return True
            if _inside(v, bvh):
                return True
    return False


def _inside(pt, bvh):
    count, origin = 0, pt.copy()
    for _ in range(12):
        hit = bvh.ray_cast(origin, V((0, 0, 1)))
        if hit[0] is None:
            break
        count += 1
        origin = hit[0] + V((0, 0, 1e-5))
    return count % 2 == 1


def audit(strict=True):
    """Print floating islands. Raise when strict and any exist."""
    isl = _islands()
    order = sorted(range(len(isl)), key=lambda k: isl[k]["mn"].x)
    adj = [[] for _ in isl]
    for ai, a in enumerate(order):
        for b in order[ai + 1 :]:
            if isl[b]["mn"].x > isl[a]["mx"].x + TOL:
                break
            if _touch(isl[a], isl[b]):
                adj[a].append(b)
                adj[b].append(a)
    ground = [k for k, i in enumerate(isl) if i["mn"].z <= TOL]
    seen, stack = set(ground), list(ground)
    while stack:
        for nxt in adj[stack.pop()]:
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    floaters = [isl[k] for k in range(len(isl)) if k not in seen]
    for f in floaters[:60]:
        print(
            "FLOATER",
            f["obj"],
            "x %.2f..%.2f y %.2f..%.2f z %.2f..%.2f"
            % (f["mn"].x, f["mx"].x, f["mn"].y, f["mx"].y, f["mn"].z, f["mx"].z),
        )
    print(f"AUDIT islands={len(isl)} floaters={len(floaters)}")
    if strict and floaters:
        raise SystemExit(f"audit failed: {len(floaters)} floating islands")
    return len(floaters)

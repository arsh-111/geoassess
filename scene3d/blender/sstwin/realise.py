"""Build a resolved scene spec in Blender and export one GLB per tile and layer.

Runs inside Blender (``bpy``). Placement decisions are all in the spec (made by
``sensorsense.scene3d.spec``); this module only turns them into meshes, PBR materials,
baked terrain textures and glTF files.
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

from . import geom

T0 = time.time()


def log(*a) -> None:
    print(f"[scene3d {time.time() - T0:7.1f}s]", *a, flush=True)


def lin(hexcol: str, alpha: float = 1.0) -> tuple:
    h = hexcol.lstrip("#")
    out = []
    for i in (0, 2, 4):
        v = int(h[i:i + 2], 16) / 255
        out.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    return (*out, alpha)


# ----------------------------------------------------------------------------- materials
class Materials:
    def __init__(self, spec: dict, sources: Path):
        self.spec, self.sources, self.cache = spec, sources, {}

    def texdir(self, sid: str) -> Path:
        return self.sources / self.spec["sources"][sid]["dir"]

    def image(self, path: Path, data: bool) -> bpy.types.Image:
        img = bpy.data.images.load(str(path), check_existing=True)
        img.colorspace_settings.name = "Non-Color" if data else "sRGB"
        return img

    def scale(self, name: str) -> float:
        return float(self.spec["materials"].get(name, {}).get("scale_m") or 3.0)

    def get(self, name: str) -> bpy.types.Material:
        if name in self.cache:
            return self.cache[name]
        m = self.spec["materials"][name]
        mat = bpy.data.materials.new(name)
        nt = mat.node_tree
        bsdf = nt.nodes["Principled BSDF"]
        if m.get("source"):
            d = self.texdir(m["source"])
            col = nt.nodes.new("ShaderNodeTexImage")
            col.image = self.image(d / "diff.jpg", False)
            nt.links.new(col.outputs["Color"], bsdf.inputs["Base Color"])
            rough = nt.nodes.new("ShaderNodeTexImage")
            rough.image = self.image(d / "rough.jpg", True)
            nt.links.new(rough.outputs["Color"], bsdf.inputs["Roughness"])
            nor = nt.nodes.new("ShaderNodeTexImage")
            nor.image = self.image(d / "nor_gl.jpg", True)
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nt.links.new(nor.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        else:
            bsdf.inputs["Base Color"].default_value = lin(m.get("color") or "#808080")
            bsdf.inputs["Roughness"].default_value = m.get("roughness") or 0.7
        bsdf.inputs["Metallic"].default_value = m.get("metallic", 0.0)
        if m.get("alpha", 1.0) < 1.0:
            bsdf.inputs["Alpha"].default_value = m["alpha"]
            mat.surface_render_method = "BLENDED"
        if m.get("emissive"):
            bsdf.inputs["Emission Color"].default_value = lin(m["emissive"])
            bsdf.inputs["Emission Strength"].default_value = 1.0
        self.cache[name] = mat
        return mat


# ----------------------------------------------------------------------------- meshes
def make_mesh(name: str, verts, faces, *, uv=None, uv_per_loop=None, mat_idx=None,
              smooth=False, sharp_angle=None) -> bpy.types.Mesh:
    me = bpy.data.meshes.new(name)
    verts = np.asarray(verts, np.float32).reshape(-1, 3)
    if isinstance(faces, np.ndarray):
        loops = faces.astype(np.int32).ravel()
        sizes = np.full(len(faces), faces.shape[1], np.int32)
    else:
        sizes = np.fromiter((len(f) for f in faces), np.int32, len(faces))
        loops = np.fromiter((i for f in faces for i in f), np.int32, int(sizes.sum()))
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(np.int32)
    me.vertices.add(len(verts))
    me.vertices.foreach_set("co", verts.ravel())
    me.loops.add(len(loops))
    me.loops.foreach_set("vertex_index", loops)
    me.polygons.add(len(sizes))
    me.polygons.foreach_set("loop_start", starts)
    if uv is not None or uv_per_loop is not None:
        arr = uv_per_loop if uv_per_loop is not None else np.asarray(uv, np.float32)[loops]
        layer = me.uv_layers.new(name="UVMap")
        layer.data.foreach_set("uv", np.asarray(arr, np.float32).ravel())
    if mat_idx is not None:
        me.polygons.foreach_set("material_index", np.asarray(mat_idx, np.int32))
    me.update()
    if smooth:
        me.shade_smooth()
    else:
        me.shade_flat()
    if sharp_angle is not None:
        me.shade_smooth()
        me.set_sharp_from_angle(angle=sharp_angle)
    return me


def part_mesh(name: str, part: geom.Part, mats: Materials) -> bpy.types.Mesh:
    names = list(dict.fromkeys(part.mats))
    idx = np.array([names.index(m) for m in part.mats], np.int32)
    scale = np.array([mats.scale(n) for n in names])
    sizes = np.array([len(f) for f in part.faces])
    loops = np.fromiter((i for f in part.faces for i in f), np.int32, int(sizes.sum()))
    face_of_loop = np.repeat(np.arange(len(part.faces)), sizes)
    uv = part.UV[loops] / scale[idx[face_of_loop]][:, None]
    me = make_mesh(name, part.V, part.faces, uv_per_loop=uv, mat_idx=idx,
                   sharp_angle=math.radians(35))
    for n in names:
        me.materials.append(mats.get(n))
    return me


def link(obj, coll):
    coll.objects.link(obj)
    return obj


def new_coll(name: str) -> bpy.types.Collection:
    c = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(c)
    return c


def instance_group(name: str, meshes: list, matrices: list, coll) -> list:
    """One Empty per mesh, children = linked duplicates -> EXT_mesh_gpu_instancing on export."""
    out = []
    for k, me in enumerate(meshes):
        empty = link(bpy.data.objects.new(f"{name}_{k}", None), coll)
        out.append(empty)
        for j, M in enumerate(matrices):
            ob = link(bpy.data.objects.new(f"{name}_{k}_{j}", me), coll)
            ob.parent = empty
            ob.matrix_world = Matrix(M.tolist())
            out.append(ob)
    return out


# ----------------------------------------------------------------------------- models
class Models:
    """Open-licence source models, imported once, decimated and split into variants."""

    def __init__(self, spec: dict, sources: Path, stash):
        self.spec, self.sources, self.stash, self.cache = spec, sources, stash, {}

    def variants(self, sid: str, target: int, size: float | None) -> list[list]:
        key = (sid, target, size)
        if key in self.cache:
            return self.cache[key]
        before = set(bpy.data.objects)
        path = next((self.sources / self.spec["sources"][sid]["dir"]).glob("*.gltf"))
        bpy.ops.import_scene.gltf(filepath=str(path))
        new = [o for o in bpy.data.objects if o not in before]
        out = []
        for ob in [o for o in new if o.type == "MESH"]:
            me = ob.data.copy()
            me.transform(ob.matrix_world)
            v = np.empty(len(me.vertices) * 3, np.float32)
            me.vertices.foreach_get("co", v)
            v = v.reshape(-1, 3)
            lo, hi = v.min(0), v.max(0)
            s = (size / float((hi - lo).max())) if size else 1.0
            me.transform(Matrix.Scale(s, 4) @ Matrix.Translation(
                (-(lo[0] + hi[0]) / 2, -(lo[1] + hi[1]) / 2, -lo[2])))
            import bmesh
            bm = bmesh.new()   # scanned meshes come as loose triangles: weld so decimation works
            bm.from_mesh(me)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4 * max(size or 1.0, 1.0))
            bm.to_mesh(me)
            bm.free()
            tris = sum(len(p.vertices) - 2 for p in me.polygons)
            tmp = link(bpy.data.objects.new("tmp", me), self.stash)
            if tris > target:
                mod = tmp.modifiers.new("dec", "DECIMATE")
                mod.ratio = max(target / tris, 0.002)
                mod.use_collapse_triangulate = True
                with bpy.context.temp_override(object=tmp, active_object=tmp):
                    bpy.ops.object.modifier_apply(modifier="dec")
            out.append(_split_by_material(tmp.data))
            bpy.data.objects.remove(tmp)
        for o in new:
            bpy.data.objects.remove(o)
        log(f"model {sid}: {len(out)} variant(s)")
        self.cache[key] = out
        return out


def _split_by_material(me) -> list:
    if len(me.materials) <= 1:
        return [me]
    import bmesh
    parts = []
    for k, mat in enumerate(me.materials):
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.material_index != k], context="FACES")
        if not bm.faces:
            bm.free()
            continue
        for f in bm.faces:
            f.material_index = 0
        sub = bpy.data.meshes.new(f"{me.name}_{k}")
        bm.to_mesh(sub)
        bm.free()
        sub.materials.append(mat)
        parts.append(sub)
    return parts


# ----------------------------------------------------------------------------- terrain
class Terrain:
    def __init__(self, spec: dict, spec_dir: Path, mats: Materials, quality: float):
        t = spec["terrain"]
        g = t["grid"]
        self.spec, self.t, self.g, self.mats, self.q = spec, t, g, mats, quality
        nx, ny = g["nx"], g["ny"]
        self.H = np.fromfile(spec_dir / t["files"]["heights"], "<f4").reshape(ny, nx)
        self.M = np.fromfile(spec_dir / t["files"]["masks"], np.uint8).reshape(ny, nx, 4)
        k = len(t["strata"]) - 1
        self.S = np.fromfile(spec_dir / t["files"]["strata"], "<f4").reshape(ny, nx, k)
        self.split = t["tiles"]["split"]
        self.levels = int(round(math.log2(self.split))) + 1

    def xy(self, i, j):
        return self.g["east0"] + self.g["step"] * i, self.g["north0"] + self.g["step"] * j

    # -- meshes
    def grid_mesh(self, name, i0, i1, j0, j1, stride, skirt):
        ii, jj = np.arange(i0, i1 + 1, stride), np.arange(j0, j1 + 1, stride)
        E, N = np.meshgrid(*self.xy(ii, jj))
        Z = self.H[np.ix_(jj, ii)]
        ny, nx = Z.shape
        verts = np.column_stack([E.ravel(), N.ravel(), Z.ravel()])
        U, V = np.meshgrid((ii - i0) / (i1 - i0), (jj - j0) / (j1 - j0))
        uv = np.column_stack([U.ravel(), V.ravel()])
        idx = np.arange(nx * ny).reshape(ny, nx)
        faces = np.stack([idx[:-1, :-1], idx[:-1, 1:], idx[1:, 1:], idx[1:, :-1]], -1).reshape(-1, 4)
        faces = [list(f) for f in faces]
        if skirt:
            ring = np.concatenate([idx[0, :], idx[1:, -1], idx[-1, -2::-1], idx[-2:0:-1, 0]])
            ring = np.append(ring, ring[0])
            base = len(verts)
            top = verts[ring]
            low = top - [0, 0, skirt]
            verts = np.concatenate([verts, top, low])
            uv = np.concatenate([uv, uv[ring], uv[ring]])
            m = len(ring)
            # ring runs counter-clockwise seen from above: outward = top->next->low
            faces += [[base + k, base + m + k, base + m + k + 1, base + k + 1] for k in range(m - 1)]
        return make_mesh(name, verts, faces, uv=uv, smooth=True)

    def source(self, coll):
        g = self.g
        me = self.grid_mesh("terrain_source", 0, g["nx"] - 1, 0, g["ny"] - 1, 1, 0)
        ob = link(bpy.data.objects.new("terrain_source", me), coll)
        me.materials.append(self.bake_material())
        return ob

    def bake_material(self) -> bpy.types.Material:
        """Blend of the surface materials by slope, masks and noise, evaluated only by the
        bake (the exported tiles carry the baked result)."""
        s = self.t["surface"]
        g = self.g
        mat = bpy.data.materials.new("terrain_bake")
        nt = mat.node_tree
        N, L = nt.nodes, nt.links
        bsdf = N["Principled BSDF"]
        tc = N.new("ShaderNodeTexCoord")

        def math_node(op, a, b=None, clamp=False):
            n = N.new("ShaderNodeMath")
            n.operation, n.use_clamp = op, clamp
            for k, v in enumerate([a, b]):
                if v is None:
                    continue
                if isinstance(v, (int, float)):
                    n.inputs[k].default_value = v
                else:
                    L.new(v, n.inputs[k])
            return n.outputs[0]

        def ramp(x, lo, hi):
            n = N.new("ShaderNodeMapRange")
            n.interpolation_type = "SMOOTHSTEP"
            L.new(x, n.inputs["Value"])
            n.inputs["From Min"].default_value, n.inputs["From Max"].default_value = lo, hi
            return n.outputs["Result"]

        def noise(size, detail=4.0):
            n = N.new("ShaderNodeTexNoise")
            L.new(tc.outputs["Object"], n.inputs["Vector"])
            n.inputs["Scale"].default_value = 1.0 / size
            n.inputs["Detail"].default_value = detail
            return n.outputs["Fac"]

        def textures(name):
            m = self.spec["materials"][name]
            d = self.mats.texdir(m["source"])
            mp = N.new("ShaderNodeVectorMath")
            mp.operation = "SCALE"
            L.new(tc.outputs["Object"], mp.inputs[0])
            mp.inputs["Scale"].default_value = 1.0 / self.mats.scale(name)
            out = []
            for f, data in (("diff.jpg", False), ("nor_gl.jpg", True)):
                t = N.new("ShaderNodeTexImage")
                t.image = self.mats.image(d / f, data)
                L.new(mp.outputs[0], t.inputs["Vector"])
                out.append(t.outputs["Color"])
            return out

        def mix(a, b, w):
            n = N.new("ShaderNodeMix")
            n.data_type = "RGBA"
            L.new(w, n.inputs["Factor"])
            L.new(a, n.inputs["A"])
            L.new(b, n.inputs["B"])
            return n.outputs["Result"]

        # masks over the whole extent: node k sits at the centre of pixel k
        img = bpy.data.images.new("terrain_masks", g["nx"], g["ny"], alpha=True)
        img.colorspace_settings.name = "Non-Color"
        img.pixels.foreach_set((self.M.astype(np.float32) / 255).ravel())
        mp = N.new("ShaderNodeMapping")
        L.new(tc.outputs["Object"], mp.inputs["Vector"])
        mp.inputs["Scale"].default_value = (1 / (g["step"] * g["nx"]), 1 / (g["step"] * g["ny"]), 1)
        mp.inputs["Location"].default_value = ((0.5 - g["east0"] / g["step"]) / g["nx"],
                                               (0.5 - g["north0"] / g["step"]) / g["ny"], 0)
        mt = N.new("ShaderNodeTexImage")
        mt.image, mt.interpolation, mt.extension = img, "Cubic", "EXTEND"
        L.new(mp.outputs[0], mt.inputs["Vector"])
        sep = N.new("ShaderNodeSeparateColor")
        L.new(mt.outputs["Color"], sep.inputs["Color"])
        jitter = math_node("SUBTRACT", noise(9.0, 6.0), 0.5)

        def masked(x, lo=0.25, hi=0.6):
            return ramp(math_node("ADD", x, math_node("MULTIPLY", jitter, 0.5)), lo, hi)

        g0, g1, g2 = (textures(n) for n in s["ground"] + s["ground"][:3 - len(s["ground"])])
        col, nor = mix(g0[0], g1[0], ramp(noise(110.0, 3.0), 0.42, 0.6)), \
            mix(g0[1], g1[1], ramp(noise(110.0, 3.0), 0.42, 0.6))
        w2 = ramp(noise(45.0, 4.0), 0.5, 0.64)
        col, nor = mix(col, g2[0], w2), mix(nor, g2[1], w2)
        geo = N.new("ShaderNodeNewGeometry")
        nz = N.new("ShaderNodeSeparateXYZ")
        L.new(geo.outputs["Normal"], nz.inputs[0])
        lo_deg, hi_deg = s["rock_slope_deg"]
        steep = ramp(math_node("ADD", nz.outputs["Z"], math_node("MULTIPLY", jitter, 0.12)),
                     math.cos(math.radians(lo_deg)), math.cos(math.radians(hi_deg)))
        rock = textures(s["rock"])
        col, nor = mix(col, rock[0], steep), mix(nor, rock[1], steep)
        for chan, name in (("Red", s["drawdown"]), ("Green", s["submerged"]),
                           ("Blue", s["channel"])):
            tx, w = textures(name), masked(sep.outputs[chan])
            col, nor = mix(col, tx[0], w), mix(nor, tx[1], w)
        tx, w = textures(s["disturbed"]), masked(mt.outputs["Alpha"], 0.2, 0.55)
        col, nor = mix(col, tx[0], w), mix(nor, tx[1], w)
        macro = N.new("ShaderNodeMapRange")
        L.new(noise(160.0, 2.0), macro.inputs["Value"])
        macro.inputs["To Min"].default_value, macro.inputs["To Max"].default_value = 0.8, 1.12
        tint = N.new("ShaderNodeMix")
        tint.data_type, tint.blend_type = "RGBA", "MULTIPLY"
        tint.inputs["Factor"].default_value = 1.0
        L.new(col, tint.inputs["A"])
        cm = N.new("ShaderNodeCombineColor")
        for k in range(3):
            L.new(macro.outputs["Result"], cm.inputs[k])
        L.new(cm.outputs["Color"], tint.inputs["B"])
        L.new(tint.outputs["Result"], bsdf.inputs["Base Color"])
        nm = N.new("ShaderNodeNormalMap")
        L.new(nor, nm.inputs["Color"])
        L.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        return mat

    def tile_material(self, name, px, npx):
        mat = bpy.data.materials.new(name)
        nt = mat.node_tree
        bsdf = nt.nodes["Principled BSDF"]
        bsdf.inputs["Roughness"].default_value = 0.93
        col = bpy.data.images.new(f"{name}_col", px, px)
        nor = bpy.data.images.new(f"{name}_nor", npx, npx)
        nor.colorspace_settings.name = "Non-Color"
        tc = nt.nodes.new("ShaderNodeTexImage")
        tc.image, tc.extension = col, "EXTEND"
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image, tn.extension = nor, "EXTEND"
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(tc.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        return mat, tc, tn

    def tiles(self, coll, source, bake=True):
        """Quadtree: level 0 = whole extent at the coarsest stride, last level = full DEM."""
        g, out = self.g, []
        px = max(64, int(self.t["tiles"]["leaf_texture_px"] * self.q))
        npx = max(64, int(self.t["tiles"]["leaf_normal_px"] * self.q))
        for lev in range(self.levels):
            n = 2 ** lev
            stride = 2 ** (self.levels - 1 - lev)
            cx, cy = (g["nx"] - 1) // n, (g["ny"] - 1) // n
            for ty in range(n):
                for tx in range(n):
                    name = f"terrain_{lev}_{tx}_{ty}"
                    i0, j0 = tx * cx, ty * cy
                    me = self.grid_mesh(name, i0, i0 + cx, j0, j0 + cy, stride,
                                        skirt=1.5 * stride + 1)
                    ob = link(bpy.data.objects.new(name, me), coll)
                    mat, tc, tn = self.tile_material(name, px, npx)
                    me.materials.append(mat)
                    if bake:
                        self.bake(source, ob, mat, tc, tn, extrusion=self.cage(i0, i0 + cx, j0, j0 + cy, stride))
                    out.append({"layer": "terrain", "name": name, "level": lev, "x": tx, "y": ty,
                                "objects": [ob]})
            log(f"terrain level {lev}: {n * n} tile(s)")
        return out

    def cage(self, i0, i1, j0, j1, stride) -> float:
        """Bake cage: must exceed how far the full DEM rises above the coarse tile surface,
        else rays miss (black texels in pits and at embankment toes)."""
        if stride == 1:
            return 0.3
        fine = self.H[j0:j1 + 1, i0:i1 + 1]
        coarse = fine[::stride, ::stride]
        up = np.kron(coarse, np.ones((stride, stride)))[:fine.shape[0], :fine.shape[1]]
        return float(np.abs(fine - up).max()) + 2.0

    def bake(self, source, tile, mat, tc, tn, extrusion):
        sc = bpy.context.scene
        bpy.ops.object.select_all(action="DESELECT")
        source.select_set(True)
        tile.select_set(True)
        bpy.context.view_layer.objects.active = tile
        bake = dict(use_selected_to_active=True, cage_extrusion=extrusion, max_ray_distance=0.0,
                    margin=4, use_clear=True)
        mat.node_tree.nodes.active = tc
        bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, **bake)
        mat.node_tree.nodes.active = tn
        bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT", **bake)
        sc.render.bake.use_selected_to_active = False

    def geology(self, coll):
        """Perimeter walls with the strata bands and the stratum boundary surfaces inside."""
        g, H, S = self.g, self.H, self.S
        base = self.t["base_up"]
        strata = self.t["strata"]
        nx, ny = g["nx"], g["ny"]
        st = 2
        ring = ([(i, 0) for i in range(0, nx, st)] + [(nx - 1, j) for j in range(0, ny, st)]
                + [(i, ny - 1) for i in range(nx - 1, -1, -st)] + [(0, j) for j in range(ny - 1, -1, -st)])
        ring = list(dict.fromkeys(ring)) + [ring[0]]
        part = geom.Part()
        chain = 0.0
        prev = None
        cols = []
        for i, j in ring:
            e, n = self.xy(i, j)
            levels = [H[j, i]] + [max(H[j, i] - d, base + 0.5) for d in S[j, i]] + [base]
            if prev is not None:
                chain += math.hypot(e - prev[0], n - prev[1])
            cols.append((e, n, chain, levels))
            prev = (e, n)
        for (e0, n0, c0, l0), (e1, n1, c1, l1) in zip(cols, cols[1:], strict=False):
            for k, s in enumerate(strata):
                verts = [[e0, n0, l0[k]], [e0, n0, l0[k + 1]], [e1, n1, l1[k + 1]], [e1, n1, l1[k]]]
                uv = [[c0, l0[k]], [c0, l0[k + 1]], [c1, l1[k + 1]], [c1, l1[k]]]
                part.add(verts, [[0, 1, 2, 3]], uv, s["material"])
        (x0, y0), (x1, y1) = self.xy(0, 0), self.xy(nx - 1, ny - 1)
        part.add([[x0, y0, base], [x0, y1, base], [x1, y1, base], [x1, y0, base]], [[0, 1, 2, 3]],
                 [[x0, y0], [x0, y1], [x1, y1], [x1, y0]], strata[-1]["material"])
        me = part_mesh("geology_walls", part, self.mats)
        objs = [link(bpy.data.objects.new("geology_walls", me), coll)]
        st = 4
        ii, jj = np.arange(0, nx, st), np.arange(0, ny, st)
        if ii[-1] != nx - 1:
            ii = np.append(ii, nx - 1)
        if jj[-1] != ny - 1:
            jj = np.append(jj, ny - 1)
        E, N = np.meshgrid(*self.xy(ii, jj))
        idx = np.arange(len(ii) * len(jj)).reshape(len(jj), len(ii))
        faces = np.stack([idx[:-1, :-1], idx[:-1, 1:], idx[1:, 1:], idx[1:, :-1]], -1).reshape(-1, 4)
        for k in range(S.shape[2]):
            Z = np.maximum(H - S[..., k], base + 0.5)[np.ix_(jj, ii)]
            mname = strata[k + 1]["material"]
            sc = self.mats.scale(mname)
            me = make_mesh(f"stratum_{k}", np.column_stack([E.ravel(), N.ravel(), Z.ravel()]),
                           faces, uv=np.column_stack([E.ravel(), N.ravel()]) / sc, smooth=True)
            m = self.mats.get(mname).copy()
            m.name = f"{mname}_boundary"
            m.use_backface_culling = False
            me.materials.append(m)
            objs.append(link(bpy.data.objects.new(f"stratum_{k}", me), coll))
        return [{"layer": "geology", "name": "geology", "objects": objs}]


# ----------------------------------------------------------------------------- structures
def structures(spec, mats, models, coll):
    part = geom.Part()
    objs = []
    for p in spec["primitives"]:
        if p.get("layer", "structure") != "structure":
            continue
        if p["type"] == "instances":
            shape = p["shape"]
            if isinstance(shape, dict):
                meshes = [part_mesh(f"{p['id']}_shape", geom.build(shape), mats)]
            else:
                meshes = models.variants(shape, 300, None)[0]
            M = [geom.instance_matrix(r) for r in p["rows"]]
            objs += instance_group(p["id"], meshes, M, coll)
        else:
            part.extend(geom.build(p))
    me = part_mesh("structure", part, mats)
    objs.insert(0, link(bpy.data.objects.new("structure", me), coll))
    for sc in spec["scatter"]:
        if sc["layer"] == "structure":
            objs += scatter_objects(sc, None, models, coll, spec)
    log(f"structure: {len(part.faces)} faces, {len(objs)} objects")
    return [{"layer": "structure", "name": "structure", "objects": objs}]


def scatter_rows(spec, sc, spec_dir: Path) -> np.ndarray:
    return np.fromfile(spec_dir / sc["file"], "<f4").reshape(-1, 8)


def scatter_objects(sc, rows, models, coll, spec, prefix=""):
    rows = scatter_rows(spec, sc, SPEC_DIR) if rows is None else rows
    objs = []
    for mi, sid in enumerate(sc["models"]):
        variants = models.variants(sid, sc["target_triangles"], sc.get("model_size_m"))
        sel = rows[rows[:, 7].astype(int) == mi]
        for vi, meshes in enumerate(variants):
            pick = sel[np.arange(len(sel)) % len(variants) == vi]
            if len(pick):
                objs += instance_group(f"{prefix}{sc['id']}_{mi}_{vi}", meshes,
                                       [geom.instance_matrix(r) for r in pick], coll)
    return objs


def vegetation(spec, models, coll, split):
    ext = spec["extent"]
    out = []
    w = (ext["east"][1] - ext["east"][0]) / split
    h = (ext["north"][1] - ext["north"][0]) / split
    allrows = [(sc, scatter_rows(spec, sc, SPEC_DIR)) for sc in spec["scatter"]
               if sc["layer"] == "vegetation"]
    for ty in range(split):
        for tx in range(split):
            objs = []
            for sc, rows in allrows:
                ix = np.clip(((rows[:, 0] - ext["east"][0]) // w).astype(int), 0, split - 1)
                iy = np.clip(((rows[:, 1] - ext["north"][0]) // h).astype(int), 0, split - 1)
                sel = rows[(ix == tx) & (iy == ty)]
                if len(sel):
                    objs += scatter_objects(sc, sel, models, coll, spec, prefix=f"v{tx}{ty}_")
            if objs:
                out.append({"layer": "vegetation", "name": f"vegetation_{tx}_{ty}", "x": tx,
                            "y": ty, "objects": objs})
    log(f"vegetation: {len(out)} tile(s)")
    return out


# ----------------------------------------------------------------------------- lighting
def sky_harmonics(path: Path) -> list[list[float]]:
    """L2 spherical-harmonic radiance coefficients of the HDRI in local ENU (x east, y north,
    z up), sun disc clamped (the sun is a separate directional light), normalised so the
    ambient term is moderate."""
    img = bpy.data.images.load(str(path))
    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    rgb = px.reshape(h, w, 4)[..., :3].astype(np.float64)
    lum = rgb @ [0.2126, 0.7152, 0.0722]
    cap = np.percentile(lum, 99.0)
    rgb *= np.minimum(1.0, cap / np.maximum(lum, 1e-9))[..., None]
    u = (np.arange(w) + 0.5) / w
    v = (np.arange(h) + 0.5) / h
    lon, lat = np.meshgrid((u - 0.5) * 2 * np.pi, (v - 0.5) * np.pi)
    x, y, z = -np.cos(lon) * np.cos(lat), np.sin(lon) * np.cos(lat), np.sin(lat)
    dw = np.cos(lat) * (2 * np.pi / w) * (np.pi / h)
    basis = [0.282095 * np.ones_like(x), 0.488603 * y, 0.488603 * z, 0.488603 * x,
             1.092548 * x * y, 1.092548 * y * z, 0.315392 * (3 * z * z - 1), 1.092548 * x * z,
             0.546274 * (x * x - y * y)]
    coeffs = np.array([(rgb * (b * dw)[..., None]).sum((0, 1)) for b in basis])
    coeffs *= 0.6 / max(float(coeffs[0] @ [0.2126, 0.7152, 0.0722]), 1e-9)
    bpy.data.images.remove(img)
    return [[round(float(c), 5) for c in row] for row in coeffs]


# ----------------------------------------------------------------------------- export
def export(item: dict, out: Path, spec: dict) -> dict:
    bpy.ops.object.select_all(action="DESELECT")
    for o in item["objects"]:
        o.select_set(True)
    o_ = spec["output"]
    path = out / item["layer"] / f"{item['name']}.glb"
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(path), export_format="GLB", use_selection=True, export_yup=True,
        export_apply=True, export_texcoords=True, export_normals=True, export_tangents=False,
        export_materials="EXPORT", export_image_format=o_["image_format"],
        export_image_quality=o_["image_quality"], export_gpu_instances=True,
        export_animations=False, export_skins=False, export_morph=False, export_cameras=False,
        export_lights=False, export_extras=False)
    lo = np.full(3, np.inf)
    hi = np.full(3, -np.inf)
    tris = 0
    for o in item["objects"]:
        if o.type != "MESH":
            continue
        corners = np.array([o.matrix_world @ __import__("mathutils").Vector(c) for c in o.bound_box])
        lo, hi = np.minimum(lo, corners.min(0)), np.maximum(hi, corners.max(0))
        tris += sum(len(p.vertices) - 2 for p in o.data.polygons)
    rec = {k: v for k, v in item.items() if k != "objects"}
    rec.update(file=f"{item['layer']}/{item['name']}.glb", min=lo.round(3).tolist(),
               max=hi.round(3).tolist(), triangles=int(tris))
    return rec


SPEC_DIR = Path(".")


def preview(out: Path, hdri: Path | None, spec: dict) -> None:
    """A Cycles still from the south-west for a quick visual check (not shipped)."""
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 24
    sc.cycles.use_denoising = True
    sc.render.resolution_x, sc.render.resolution_y = 1280, 720
    world = bpy.data.worlds.new("w")
    sc.world = world
    if hdri:
        env = world.node_tree.nodes.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(str(hdri))
        world.node_tree.links.new(env.outputs["Color"], world.node_tree.nodes["Background"].inputs[0])
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy = 4.0
    lt = spec["lighting"]
    az, el = math.radians(lt["sun_azimuth_deg"]), math.radians(lt["sun_elevation_deg"])
    d = np.array([math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)])
    sun.rotation_euler = (np.array([0, 0, 1.0]) @ np.eye(3), )[0] * 0
    sun.matrix_world = Matrix.Identity(4)
    sun.rotation_mode = "QUATERNION"
    sun.rotation_quaternion = __import__("mathutils").Vector(d).to_track_quat("Z", "Y")
    sc.collection.objects.link(sun)
    for name, loc, target in (("sw", (-420, -260, 230), (0, 20, 25)),
                              ("crest", (120, -90, 75), (-20, 30, 35)),
                              ("downstream", (60, 330, 90), (0, 40, 25))):
        cam = bpy.data.objects.new(name, bpy.data.cameras.new(name))
        cam.data.lens = 28
        cam.data.clip_end = 5000
        cam.location = loc
        direction = __import__("mathutils").Vector(target) - cam.location
        cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        sc.collection.objects.link(cam)
        sc.camera = cam
        sc.render.filepath = str(out / f"preview_{name}.png")
        bpy.ops.render.render(write_still=True)
        log(f"preview {name}")


def run() -> None:
    global SPEC_DIR
    argv = sys.argv[sys.argv.index("--") + 1:]
    spec_dir, sources, out = (Path(a).resolve() for a in argv[:3])
    flags = argv[3:]
    quality = float(next((f.split("=")[1] for f in flags if f.startswith("--quality=")), 1.0))
    SPEC_DIR = spec_dir
    spec = json.loads((spec_dir / "spec.json").read_text("utf-8"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 1
    out.mkdir(parents=True, exist_ok=True)
    mats = Materials(spec, sources)
    stash = new_coll("stash")
    models = Models(spec, sources, stash)
    items = []
    terrain = Terrain(spec, spec_dir, mats, quality)
    src = terrain.source(new_coll("source"))
    items += terrain.tiles(new_coll("terrain"), src, bake="--no-bake" not in flags)
    src.hide_render = True
    items += terrain.geology(new_coll("geology"))
    items += structures(spec, mats, models, new_coll("structure"))
    items += vegetation(spec, models, new_coll("vegetation"), terrain.split)
    records = [export(it, out, spec) for it in items]
    log(f"exported {len(records)} GLB(s)")
    hdri = None
    lighting = dict(spec["lighting"])
    if lighting.get("hdri"):
        hdri = next((sources / spec["sources"][lighting["hdri"]]["dir"]).glob("*.hdr"))
        lighting["spherical_harmonics"] = sky_harmonics(hdri)
    (out / "blender_outputs.json").write_text(json.dumps(
        {"items": records, "lighting": lighting, "blender": bpy.app.version_string}, indent=1),
        "utf-8")
    if "--preview" in flags:
        for it in items:          # Cesium shows one LOD at a time; render the finest only
            if it["layer"] == "terrain" and it["level"] < terrain.levels - 1:
                for o in it["objects"]:
                    o.hide_render = True
        preview(out, hdri, spec)
    log("done")

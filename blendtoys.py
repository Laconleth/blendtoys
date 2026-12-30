# SPDX-FileCopyrightText: 2026 Laconleth (https://github.com/Laconleth)
# SPDX-License-Identifier: GPL-3.0-or-later

bl_info = {
    "name": "BlendToys by @laconleth",
    "author": "@laconleth",
    "version": (2, 2, 1),
    "blender": (4, 1, 0),
    "location": "3D Viewport > Sidebar (N) > BlendToys",
    "description": "Modelling tools: merge without breaking the shading, select similar parts",
    "doc_url": "https://github.com/Laconleth",
    "category": "Mesh",
}

import math
import os
from concurrent.futures import ThreadPoolExecutor

import blf
import bmesh
import bpy
import bpy.utils.previews
import gpu
import numpy as np
from bpy.props import BoolProperty, FloatProperty
from mathutils import Matrix, bvhtree, kdtree

GITHUB_URL = "https://github.com/Laconleth"
LINK_TEXT = "@laconleth"
LINK_COLOR = (0.36, 0.64, 1.0)
MODIFIER_NAME = "BlendToys Weighted Normal"
OLD_MODIFIER_NAME = "Düzeltici Weighted Normal"  # 2.0 öncesinde işlenmiş objeler için
SOURCE_TOLERANCE = math.radians(3)
STEEP = math.radians(70)
SOURCE_NAME = "duzeltici_kaynak_normal"  # işlem sırasında kullanılan geçici veri
GUESS_NAME = "duzeltici_karar"  # yüzün keskinliği neyle belirlendi, tekrar basınca aynı kalsın
BY_ANGLE, BY_SOURCE = 1, 2
MARK_NAME = "duzeltici_keskin"  # eklentinin kendi keskinleştirdiği kenarlar


def safe_distance(bm, wanted):
    """Mesafeyi en kısa gerçek kenarın %40'ıyla sınırla ki detaylar çökmesin."""
    if not bm.verts:
        return wanted
    size = max(
        max(v.co[i] for v in bm.verts) - min(v.co[i] for v in bm.verts)
        for i in range(3)
    )
    tiny = size * 1e-5  # bundan kısa kenar detay değil, artıktır
    shortest = min((l for l in (e.calc_length() for e in bm.edges) if l > tiny), default=None)
    return wanted if shortest is None else min(wanted, shortest * 0.4)


def weld(bm, dist, remove_duplicates, remove_walls):
    """Birleştir. remove_doubles üst üste binen yüzleri kendiliğinden sildiği için
    korunacaklarsa önce ayrılıp kendi aralarında birleştirilirler."""
    target = bmesh.ops.find_doubles(bm, verts=bm.verts[:], dist=dist)["targetmap"]
    bm.normal_update()
    first, extra, wall_keys = {}, [], set()
    for face in bm.faces:
        key = frozenset(target.get(v, v) for v in face.verts)
        if len(key) < 3:
            continue
        if key in first:
            extra.append(face)
            if face.normal.dot(first[key].normal) < 0:
                wall_keys.add(key)
        else:
            first[key] = face

    if extra and not remove_duplicates:
        geom = bmesh.ops.split(bm, geom=extra)["geom"]
        apart = {g for g in geom if isinstance(g, bmesh.types.BMVert)}
        main = [v for v in bm.verts if v not in apart]
        bmesh.ops.remove_doubles(bm, verts=main, dist=dist)
        bmesh.ops.remove_doubles(bm, verts=list(apart), dist=dist)
        return 0, 0

    # Zaten aynı vertexleri paylaşan çiftleri remove_doubles silmez
    if extra:
        bmesh.ops.delete(bm, geom=extra, context="FACES_ONLY")
    walls = [first[k] for k in wall_keys]
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=dist)
    return len(extra), delete_walls(bm, {f for f in walls if f.is_valid}) if remove_walls else 0


def delete_walls(bm, faces):
    """İki parçanın birleştiği yerde içeride kalan, çevresi tamamen kapalı yüzleri sil."""
    doomed = []
    while faces:
        stack, group = [faces.pop()], []
        while stack:
            face = stack.pop()
            group.append(face)
            for edge in face.edges:
                for other in edge.link_faces:
                    if other in faces:
                        faces.remove(other)
                        stack.append(other)
        members = set(group)
        rim = [e for f in group for e in f.edges if sum(x in members for x in e.link_faces) == 1]
        if rim and all(len(e.link_faces) > 2 for e in rim):
            doomed += group
    if doomed:
        bmesh.ops.delete(bm, geom=doomed, context="FACES")
    return len(doomed)


def islands(bm):
    todo = set(bm.faces)
    while todo:
        stack = [todo.pop()]
        island = []
        while stack:
            face = stack.pop()
            island.append(face)
            for edge in face.edges:
                for other in edge.link_faces:
                    if other in todo:
                        todo.remove(other)
                        stack.append(other)
        yield island


def fix_normals(bm):
    """Yönleri tutarlı yap. Açık parçalarda çoğunluğun eski yönünü koru.

    Yönü değişen yüzleri döndürür."""
    bm.normal_update()
    old = {f: f.normal.copy() for f in bm.faces}
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    for island in islands(bm):
        if any(e.is_boundary for f in island for e in f.edges):
            if sum(f.normal.dot(old[f]) * f.calc_area() for f in island) < 0:
                bmesh.ops.reverse_faces(bm, faces=island)
    bm.normal_update()
    return {f for f in bm.faces if f.normal.dot(old[f]) < 0}


def store_source_normals(mesh):
    """Köşe normallerini, birleştirmeden sağ çıksınlar diye mesh verisine yaz."""
    values = [0.0] * (len(mesh.loops) * 3)
    mesh.corner_normals.foreach_get("vector", values)
    old = mesh.attributes.get(SOURCE_NAME)
    if old:
        mesh.attributes.remove(old)
    mesh.attributes.new(SOURCE_NAME, "FLOAT_VECTOR", "CORNER").data.foreach_set("vector", values)


def restore_source_normals(mesh):
    attribute = mesh.attributes[SOURCE_NAME]
    values = [0.0] * (len(mesh.loops) * 3)
    attribute.data.foreach_get("vector", values)
    mesh.attributes.remove(attribute)
    mesh.normals_split_custom_set(list(zip(values[::3], values[1::3], values[2::3])))


def source_sharp_edges(bm, layer, guess, imported, untouched, reversed_faces):
    """Orijinal gölgelendirmede iki yanı farklı görünen kenarlar keskindir.

    Üç durumda parça güvenilir bilgi taşımaz, yüzleri ikinci değerde döner ve açıya bakılır:
    hiç yumuşak geçişi yoksa (düz gölgeli), dik köşeleri dahil her yeri yumuşaksa (önceden
    birleştirilip bozulmuş) ya da önceki basışta zaten açıyla belirlenmişse.

    imported: modelin kendi normalleri var. untouched: üst üste vertexleri de duruyor,
    yani henüz birleştirilmemiş; böyle modelde yumuşak dik köşe bilerek yapılmıştır."""
    normals = {}
    for face in bm.faces:
        # Yalnızca bizim çevirdiğimiz yüzde yönü düzelt. Çevirmediğimiz yüzde normal yüzeye
        # ters bakıyorsa model öyle yapılmıştır, dokunursak olmayan bir keskinlik doğar
        flip = -1.0 if face in reversed_faces and sum(
            l[layer].dot(face.normal) for l in face.loops) < 0 else 1.0
        for loop in face.loops:
            normals[loop] = loop[layer] = loop[layer] * flip

    sharp, unknown = set(), set()
    for island in islands(bm):
        found, informed, steep = set(), False, False
        for edge in {e for f in island for e in f.edges}:
            if len(edge.link_faces) != 2:
                continue
            a, b = edge.link_loops
            # Yönleri tutarlı komşu yüzlerde kenarın uçları ters sırada gelir
            pairs = ((a, b.link_loop_next), (a.link_loop_next, b)) if a.vert != b.vert else (
                (a, b), (a.link_loop_next, b.link_loop_next))
            if any(normals[x].angle(normals[y], 0.0) > SOURCE_TOLERANCE for x, y in pairs):
                found.add(edge)
            elif edge.calc_face_angle(0.0) > SOURCE_TOLERANCE:
                informed = True
                steep = steep or edge.calc_face_angle(0.0) > STEEP
        earlier = {f[guess] for f in island}
        if BY_ANGLE in earlier:
            trusted = False
        elif BY_SOURCE in earlier or not steep:
            trusted = informed
        elif imported:
            trusted = untouched or bool(found)
        else:
            trusted = any(not e.smooth for f in island for e in f.edges)
        if trusted:
            sharp |= found
        else:
            unknown.update(island)
    return sharp, unknown


def repair(obj, op):
    mesh = obj.data
    imported = mesh.has_custom_normals
    keep_normals = not op.clear_normals and imported
    if op.from_source or keep_normals:
        store_source_normals(mesh)
    if mesh.has_custom_normals:
        with bpy.context.temp_override(object=obj, active_object=obj):
            bpy.ops.mesh.customdata_custom_splitnormals_clear()

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        # Önceki basışta bizim keskinleştirdiklerimizi geri al, yoksa açı değişse de kilitli kalırlar
        mark = bm.edges.layers.int.get(MARK_NAME) or bm.edges.layers.int.new(MARK_NAME)
        guess = bm.faces.layers.int.get(GUESS_NAME) or bm.faces.layers.int.new(GUESS_NAME)
        for edge in bm.edges:
            # Orijinalden alınmış olanlar kalır, açıyla bulunanlar yeniden hesaplanır
            if op.from_source and edge.link_faces and all(f[guess] == BY_SOURCE for f in edge.link_faces):
                continue
            if edge[mark]:
                edge.smooth = True
                edge[mark] = 0
        before = len(bm.verts)
        # Mesafe dünya biriminde girilir, objenin scale'ine göre çevir
        scale = max(abs(s) for s in obj.matrix_world.to_scale()) or 1.0
        wanted = op.distance / scale
        dist = safe_distance(bm, wanted) if op.safe else wanted
        duplicates, walls = weld(bm, dist, op.remove_duplicates, op.remove_walls)
        merged = before - len(bm.verts)

        reversed_faces = set()
        if op.recalc_normals:
            reversed_faces = fix_normals(bm)
        bm.normal_update()

        layer = bm.loops.layers.float_vector.get(SOURCE_NAME)
        source_sharp, unknown = source_sharp_edges(
            bm, layer, guess, imported, imported and merged > 0, reversed_faces) if layer else (set(), set())
        if not op.from_source:
            unknown = set(bm.faces)

        for face in bm.faces:
            face.smooth = True
            face[guess] = BY_ANGLE if face in unknown else BY_SOURCE
        for edge in bm.edges:
            count = len(edge.link_faces)
            if count == 2 and edge.link_faces[0] not in unknown:
                sharp = edge in source_sharp
            else:
                sharp = count > 2 or (count == 2 and edge.calc_face_angle(0.0) > op.angle)
            if sharp:
                if edge.smooth or not op.keep_sharp:
                    edge[mark] = 1
                edge.smooth = False
            elif not op.keep_sharp:
                edge.smooth = True
        if layer and not keep_normals:
            bm.loops.layers.float_vector.remove(layer)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    if keep_normals:
        restore_source_normals(mesh)

    if op.weighted:
        mod = (obj.modifiers.get(MODIFIER_NAME) or obj.modifiers.get(OLD_MODIFIER_NAME)
               or obj.modifiers.new(MODIFIER_NAME, "WEIGHTED_NORMAL"))
        mod.name = MODIFIER_NAME
        mod.keep_sharp = True
    return merged, duplicates + walls, dist < wanted


class MESH_OT_blendtoys_merge(bpy.types.Operator):
    bl_idname = "mesh.blendtoys_merge"
    bl_label = "Merge & Fix"
    bl_description = "Merges vertices on every selected mesh object and fixes the shading"
    bl_options = {"REGISTER", "UNDO"}

    distance: FloatProperty(
        name="Distance", default=0.0001, min=0.0, soft_max=0.1, precision=5, unit="LENGTH",
        description="Vertices closer than this are merged")
    safe: BoolProperty(
        name="Protect Details", default=True,
        description="Lowers the distance automatically when it is too large for the shortest edges")
    from_source: BoolProperty(
        name="Sharp Edges from Original", default=True,
        description="Reads sharp edges from the shading the model had before merging instead of "
                    "guessing them by angle. Flat shaded parts still use the angle")
    angle: FloatProperty(
        name="Sharp Angle", default=math.radians(30), min=0.0, max=math.pi, subtype="ANGLE",
        description="Edges steeper than this stay sharp. Only used where the original shading gives no information")
    keep_sharp: BoolProperty(
        name="Keep Existing Sharp Edges", default=True,
        description="Leaves edges that were already marked sharp untouched")
    recalc_normals: BoolProperty(name="Fix Normals", default=True)
    clear_normals: BoolProperty(
        name="Clear Custom Normals", default=True,
        description="Removes the custom normals of imported models. Turn off to keep the original "
                    "shading exactly, but the model gets harder to edit later")
    remove_duplicates: BoolProperty(
        name="Remove Duplicate Faces", default=True,
        description="Removes overlapping faces that share the same vertices. Turn off for models that are double sided on purpose")
    remove_walls: BoolProperty(
        name="Remove Inner Walls", default=False,
        description="Removes the face left between two stacked parts. Needs Remove Duplicate Faces")
    weighted: BoolProperty(
        name="Add Weighted Normal", default=False,
        description="Adds a modifier that makes large flat surfaces look cleaner")

    @classmethod
    def poll(cls, context):
        return any(o.type == "MESH" for o in context.selected_objects) or (
            context.mode == "EDIT_MESH")

    def execute(self, context):
        editing = context.mode == "EDIT_MESH"
        if editing:
            objects = list(context.objects_in_mode)
            bpy.ops.object.mode_set(mode="OBJECT")
        elif context.mode == "OBJECT":
            objects = [o for o in context.selected_objects if o.type == "MESH"]
        else:
            self.report({"WARNING"}, "Switch to Object Mode or Edit Mode")
            return {"CANCELLED"}

        done, skipped, merged, duplicates, limited = set(), 0, 0, 0, False
        try:
            for obj in objects:
                if obj.data in done:
                    continue
                if not obj.data.is_editable:
                    skipped += 1
                    continue
                m, d, l = repair(obj, self)
                done.add(obj.data)
                merged, duplicates, limited = merged + m, duplicates + d, limited or l
        finally:
            if editing:
                bpy.ops.object.mode_set(mode="EDIT")

        if not done:
            self.report({"WARNING"}, "No editable mesh")
            return {"CANCELLED"}
        text = f"{merged} vertices merged, {duplicates} extra faces removed"
        if limited:
            text += ", distance lowered to protect details"
        if skipped:
            text += f", {skipped} linked objects skipped"
        self.report({"INFO"}, text)
        return {"FINISHED"}


def find_parts(bm, uv_layer):
    """Yüzleri parçalara ayır. uv_layer verilirse UV'si kopuk yerler de ayrı parça sayılır."""
    todo = {f for f in bm.faces if not f.hide}
    for first in bm.faces:  # sırası hep aynı olsun ki tekrar çalışınca seçim yer değiştirmesin
        if first not in todo:
            continue
        todo.remove(first)
        stack = [first]
        part = []
        while stack:
            face = stack.pop()
            part.append(face)
            for loop in face.loops:
                for other in loop.edge.link_loops:
                    if other.face not in todo:
                        continue
                    if uv_layer and not uv_joined(loop, other, uv_layer):
                        continue
                    todo.remove(other.face)
                    stack.append(other.face)
        yield part


def uv_joined(a, b, uv_layer):
    a_next, b_next = a.link_loop_next, b.link_loop_next
    if a.vert != b.vert:
        b, b_next = b_next, b
    return ((a[uv_layer].uv - b[uv_layer].uv).length < 1e-5
            and (a_next[uv_layer].uv - b_next[uv_layer].uv).length < 1e-5)


def part_spread(faces, matrix):
    """Parçanın üç ana yöndeki yayılımı. Dönük ya da aynalı kopyada değişmez."""
    points = np.array([v.co[:] for v in {v for f in faces for v in f.verts}])
    points = (points - points.mean(axis=0)) @ matrix.T
    values = np.linalg.eigvalsh(points.T @ points / len(points))
    return np.sqrt(np.clip(values, 0, None))


def surface_of(points, polygons):
    """Yüzeyin alanı, ortası ve üç yöndeki yayılımı. Yüzlerin nasıl bölündüğünden etkilenmez."""
    corners, owner = [], []
    for n, poly in enumerate(polygons):
        for k in range(1, len(poly) - 1):
            corners.append((poly[0], poly[k], poly[k + 1]))
            owner.append(n)
    tri = points[np.array(corners)]
    owner = np.array(owner)
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal = np.zeros((len(polygons), 3))
    np.add.at(normal, owner, cross)
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-20)[:, None]
    area = (cross * normal[owner]).sum(axis=1) / 2
    total = max(float(area.sum()), 1e-20)
    middle = (tri.sum(axis=1) * area[:, None]).sum(axis=0) / 3 / total
    tri = tri - middle
    both = np.einsum("n,nki,nkj->ij", area, tri, tri)
    summed = tri.sum(axis=1)
    both += np.einsum("n,ni,nj->ij", area, summed, summed)
    spread = np.sqrt(np.clip(np.linalg.eigvalsh(both / 12 / total), 0, None))
    return total, middle, spread


class PartShape:
    """Parçaları eşlemek için gereken bilgiler: noktalar ortalanmış ve boyları eşitlenmiş."""

    def __init__(self, faces, matrix):
        by_index = lambda item: item.index
        self.face_list = sorted(faces, key=by_index)
        self.faces = set(faces)
        self.verts = sorted({v for f in faces for v in f.verts}, key=by_index)
        self.edges = sorted({e for f in faces for e in f.edges}, key=by_index)
        self.row = {v: i for i, v in enumerate(self.verts)}
        self.polygons = [[self.row[v] for v in f.verts] for f in self.face_list]
        points = np.array([v.co[:] for v in self.verts]) @ matrix.T
        self.area, middle, self.spread = surface_of(points, self.polygons)
        self.points = (points - middle) / (float(np.linalg.norm(self.spread)) or 1.0)
        self.middles = np.array([self.points[poly].mean(axis=0) for poly in self.polygons])
        self.areas = [f.calc_area() / self.area for f in self.face_list]
        self._surface = self._cloud = None

    @property
    def surface(self):
        if self._surface is None:
            self._surface = bvhtree.BVHTree.FromPolygons(self.points.tolist(), self.polygons)
        return self._surface

    @property
    def cloud(self):
        if self._cloud is None:
            self._cloud = kdtree.KDTree(len(self.points))
            for n, point in enumerate(self.points):
                self._cloud.insert(point, n)
            self._cloud.balance()
        return self._cloud

    def loops(self):
        return (l for f in self.face_list for l in f.loops)

    def ends(self, loop, flip=False):
        a, b = loop.vert, loop.link_loop_next.vert
        return (b, a) if flip else (a, b)

    def kind(self, loop, flip=False):
        a, b = self.ends(loop, flip)
        return len(loop.face.verts), len(a.link_edges), len(b.link_edges)

    def place(self, loop, flip=False):
        """Kenarın iki ucu ve yüzün ortası. Yüz de lazım, yoksa kenarın öbür yanıyla karışır."""
        a, b = self.ends(loop, flip)
        middle = self.points[[self.row[v] for v in loop.face.verts]].mean(axis=0)
        return np.array((self.points[self.row[a]], self.points[self.row[b]], middle))

    def across(self, loop):
        """Kenarın öbür yanındaki tek yüz. Üç yüzün birleştiği kenarda belirsiz olduğu için yok."""
        others = [l for l in loop.edge.link_loops if l != loop and l.face in self.faces]
        return others[0] if len(others) == 1 else None


def natural_side(a, b, axes):
    """b, a'nın düz kopyası mı yoksa aynalanmışı mı? Simetrik parçada hangi yüzün seçileceğini bu belirler."""
    sample = a.points[::max(1, len(a.points) // 100)]
    best, best_error = np.eye(3), math.inf
    for mirror in (None, 0, 1, 2):
        turn = np.eye(3)
        if mirror is not None:
            axis = axes[:, mirror] / (np.linalg.norm(axes[:, mirror]) or 1.0)
            turn -= 2 * np.outer(axis, axis)
        error = sum(b.cloud.find(point)[2] for point in sample @ turn) / len(sample)
        if error < best_error - 0.01:
            best, best_error = turn, error
    return best


def first_good(options):
    """Sıradaki ilk iyi uyan. Eşit derecede uyanlardan hep en az döneni kalır."""
    limit = max(2e-3, 1.5 * min(error for error, _ in options))
    return next(o for o in options if o[0] <= limit)


def walk_parts(a, b, start_a, start_b, flip):
    """İki parçayı aynı anda yüz yüz gez. Yapı aynıysa vertex, kenar ve yüz karşılıklarını döndürür."""
    verts, edges, faces = {}, {}, {start_a.face: start_b.face}
    stack = [(start_a, start_b, flip)]
    while stack:
        la, lb, flip = stack.pop()
        if len(la.face.verts) != len(lb.face.verts):
            return None, len(faces)
        for _ in la.face.verts:
            for va, vb in zip(a.ends(la), b.ends(lb, flip)):
                if verts.setdefault(va, vb) != vb:
                    return None, len(faces)
            if edges.setdefault(la.edge, lb.edge) != lb.edge:
                return None, len(faces)
            oa, ob = a.across(la), b.across(lb)
            if (oa is None) != (ob is None):
                return None, len(faces)
            if oa is not None:
                if oa.face not in faces:
                    faces[oa.face] = ob.face
                    stack.append((oa, ob, verts[oa.vert] != ob.vert))
                elif faces[oa.face] != ob.face:
                    return None, len(faces)
            la, lb = la.link_loop_next, lb.link_loop_prev if flip else lb.link_loop_next
    whole = (len(verts) == len(a.verts) == len(set(verts.values()))
             and len(faces) == len(a.faces) == len(set(faces.values())))
    return ((verts, edges, faces) if whole else None), len(faces)


def fit_error(a, b):
    """b noktaları a'nın üstüne döndürülünce (gerekirse aynalanınca) kalan en büyük fark."""
    a, b = a - a.mean(axis=0), b - b.mean(axis=0)
    u, _, v = np.linalg.svd(b.T @ a)
    return float(np.sqrt((((b @ (u @ v)) - a) ** 2).sum(axis=1).max()))


def match_by_structure(a, b, side):
    """Yüzleri aynı dizilmiş parçalar. (fark, karşılıklar) döndürür."""
    kinds = {}
    for loop in a.loops():
        kinds.setdefault(a.kind(loop), []).append(loop)
    start = min(kinds.values(), key=len)[0]
    kind, place = a.kind(start), a.place(start) @ side
    options = sorted(
        ((round(float(((b.place(l, flip) - place) ** 2).sum()), 6), i, flip, l)
         for i, l in enumerate(b.loops()) for flip in (False, True) if b.kind(l, flip) == kind),
        key=lambda o: o[:3])
    good, budget = [], max(20 * len(a.faces), 20000)
    for _, _, flip, loop in options:
        found, visited = walk_parts(a, b, start, loop, flip)
        budget -= visited
        if found:
            verts = found[0]
            good.append((fit_error(a.points, b.points[[b.row[verts[v]] for v in a.verts]]), found))
            if good[-1][0] < 2e-3:
                break
        if budget < 0:
            break
    return first_good(good) if good else (math.inf, None)


def match_by_surface(a, b, side, limit):
    """Yüzleri farklı bölünmüş olsa da yüzeyi aynı olan parçalar. (fark, dönüş) döndürür."""
    def frame(x, y, hand):
        x = x / np.linalg.norm(x)
        z = np.cross(x, y)
        z /= np.linalg.norm(z)
        return np.array((x, np.cross(z, x), z * hand))

    def gap(points, surface, stop):
        worst = 0.0
        for point in points:
            distance = surface.find_nearest(point)[3]
            worst = max(worst, math.inf if distance is None else distance)
            if worst > stop:
                break
        return worst

    pa, pb = a.points, b.points
    ra, rb = np.linalg.norm(pa, axis=1), np.linalg.norm(pb, axis=1)
    i = int(ra.argmax())
    j = int(np.linalg.norm(np.cross(pa, pa[i]), axis=1).argmax())
    if np.linalg.norm(np.cross(pa[i], pa[j])) < 1e-6:
        return math.inf, None
    near = max(0.02, limit)
    aim_i, aim_j = pa[i] @ side, pa[j] @ side
    pairs = []
    for m in np.flatnonzero(np.abs(rb - ra[i]) < near):
        far = np.linalg.norm(pb - pb[m], axis=1) - np.linalg.norm(pa[j] - pa[i])
        for n in np.flatnonzero((np.abs(rb - ra[j]) < near) & (np.abs(far) < near)):
            if np.linalg.norm(np.cross(pb[m], pb[n])) > 1e-6:
                off = ((pb[m] - aim_i) ** 2).sum() + ((pb[n] - aim_j) ** 2).sum()
                pairs.append((round(float(off), 6), int(m), int(n)))
    good = []
    for _, m, n in sorted(pairs)[:80]:
        turns = [frame(pa[i], pa[j], 1).T @ frame(pb[m], pb[n], hand) for hand in (1, -1)]
        for turn in sorted(turns, key=lambda t: round(float(((t - side) ** 2).sum()), 6)):
            error = gap(pa @ turn, b.surface, limit)
            if error <= limit:
                error = max(error, gap(pb @ turn.T, a.surface, limit))
            if error <= limit:
                good.append((error, turn))
                if error < 2e-3:
                    return first_good(good)
    return first_good(good) if good else (math.inf, None)


def faces_at(part, point, area, inside):
    """Bu noktadaki yüz. Üst üste binen yüzlerde alana bakılır.

    inside: aranan yüz bunun bir parçası olabilir, o yüzden onu içine alabilen en küçük yüz seçilir.
    """
    distance = part.surface.find_nearest(point)[3]
    if distance is None:
        return set()
    near = {hit[2] for hit in part.surface.find_nearest_range(point, distance + 0.003)}
    def score(n):
        ratio = part.areas[n] / max(area, 1e-20)
        off = float(np.linalg.norm(part.middles[n] - point))
        if inside:
            return (ratio < 0.9, round(ratio if ratio >= 0.9 else -ratio, 2), off, n)
        return (round(abs(math.log(max(ratio, 1e-9))), 1), off, n)
    return {min(near, key=score)} if near else set()


def carry_by_surface(a, b, turn, groups):
    """Seçili vertex, kenar ve yüzlerin b'de aynı yere denk gelenleri."""
    verts, edges, faces = groups
    def nearest(vert):
        _, n, distance = b.cloud.find(a.points[a.row[vert]] @ turn)
        return b.verts[n] if distance < 0.05 else None

    chosen = [v for v in map(nearest, verts) if v]
    if edges:
        between = {frozenset(e.verts): e for e in b.edges}
        chosen += [e for e in (between.get(frozenset(map(nearest, e.verts))) for e in edges) if e]
    if faces:
        number = {f: n for n, f in enumerate(a.face_list)}
        wanted = {number[f] for f in faces}
        hits = set()
        for n in wanted:
            hits |= faces_at(b, a.middles[n] @ turn, a.areas[n], False)
        # Kaynaktaki tek yüz burada birkaç yüze bölünmüş olabilir
        back = b.points @ turn.T
        for n, middle in enumerate(b.middles @ turn.T):
            if n in hits or not faces_at(a, middle, b.areas[n], True) & wanted:
                continue
            # Kenarından azıcık değen yüz sayılmasın: köşelerine doğru da bak
            probes = [middle + (back[v] - middle) * 0.7 for v in b.polygons[n]]
            inside = sum(bool(faces_at(a, probe, b.areas[n], True) & wanted) for probe in probes)
            if inside >= 0.75 * len(probes):
                hits.add(n)
        chosen += [b.face_list[n] for n in sorted(hits)]
    return chosen


def carry_selection(a, b, axes, groups, turn=None):
    """a'da seçili olanların b'deki karşılıkları. Eşleştirilemezse None."""
    if turn is None:
        side = natural_side(a, b, axes)
        error, maps = match_by_structure(a, b, side)
        if error >= 0.02:
            surface_error, turn = match_by_surface(a, b, side, 0.05)
            if surface_error >= error:
                turn = None
        if turn is None:
            if maps is None:
                return None
            return [table[i] for table, items in zip(maps, groups) for i in items]
    return carry_by_surface(a, b, turn, groups)


def selected_patches(faces, groups):
    """Seçimi bitişik yüz öbeklerine ayır. Yüzü seçilmemiş kenar ve vertexlerde çevresindeki yüzler alınır."""
    verts, edges, picked = groups
    inside, todo = set(faces), set(picked)
    covered = {i for f in picked for i in (*f.verts, *f.edges)}
    loose = [e for e in edges if e not in covered]
    covered.update(v for e in loose for v in e.verts)
    for item in loose + [v for v in verts if v not in covered]:
        todo.update(f for f in item.link_faces if f in inside)
    for first in sorted(todo, key=lambda f: f.index):
        if first not in todo:
            continue
        todo.remove(first)
        patch, stack = [], [first]
        while stack:
            face = stack.pop()
            patch.append(face)
            for edge in face.edges:
                for other in edge.link_faces:
                    if other in todo:
                        todo.remove(other)
                        stack.append(other)
        yield patch


def bend(face, other):
    """İki komşu yüz arasındaki açı. Dışa ve içe kıvrım ayrı sayılır."""
    angle = face.normal.angle(other.normal, 0.0)
    outward = (other.calc_center_median() - face.calc_center_median()).dot(face.normal) <= 0
    return angle if outward else -angle


def walk_patch(patch, inside, start_a, start_b, flip):
    """patch'i start_b'den başlayarak parçanın başka bir yerine yüz yüz oturt. Oturmuyorsa None."""
    verts, edges, faces = {}, {}, {start_a.face: start_b.face}
    stack = [(start_a, start_b, flip)]
    while stack:
        la, lb, flip = stack.pop()
        if len(la.face.verts) != len(lb.face.verts):
            return None
        for _ in la.face.verts:
            ends = (lb.link_loop_next.vert, lb.vert) if flip else (lb.vert, lb.link_loop_next.vert)
            for va, vb in zip((la.vert, la.link_loop_next.vert), ends):
                if verts.setdefault(va, vb) != vb:
                    return None
            if edges.setdefault(la.edge, lb.edge) != lb.edge:
                return None
            oa = [l for l in la.edge.link_loops if l != la and l.face in inside]
            ob = [l for l in lb.edge.link_loops if l != lb and l.face in inside]
            if len(oa) != len(ob):
                return None
            if len(oa) == 1:
                oa, ob = oa[0], ob[0]
                # Komşu yüzle açısı da tutmalı, yoksa düz bir yüz her yere uyar
                if abs(bend(la.face, oa.face) - bend(lb.face, ob.face)) > 0.2:
                    return None
                if oa.face in patch:
                    if oa.face not in faces:
                        faces[oa.face] = ob.face
                        stack.append((oa, ob, verts[oa.vert] != ob.vert))
                    elif faces[oa.face] != ob.face:
                        return None
            la, lb = la.link_loop_next, lb.link_loop_prev if flip else lb.link_loop_next
    if len(set(faces.values())) != len(patch) or len(set(verts.values())) != len(verts):
        return None
    return verts, edges, faces


def repeats_of(patch, faces, matrix, limit, any_size):
    """Aynı parçanın içinde patch ile aynı olan öbür yerler. Her biri için karşılıkları verir."""
    patch, inside = set(patch), set(faces)
    if len(patch) * 2 > len(inside):
        return
    def outline(face):
        points = np.array([v.co[:] for v in face.verts]) @ matrix.T
        return float(np.linalg.norm(points - np.roll(points, 1, axis=0), axis=1).sum())

    around = {f: outline(f) for f in inside}
    def alike(face):
        return [f for f in faces if len(f.verts) == len(face.verts)
                and (any_size or abs(around[f] - around[face]) <= 2 * limit * max(around[f], around[face]) + 1e-6)]

    first = max(sorted(patch, key=lambda f: f.index), key=lambda f: (len(f.verts), around[f]))
    start = first.loops[0]
    order, budget = None, max(20 * len(inside), 200000)
    seen = {frozenset(patch)}
    for face in sorted(alike(first), key=lambda f: f.index):
        good = {}  # aynı yüzden başlayan birden çok yer olabilir
        for loop in face.loops:
            for flip in (False, True):
                budget -= len(patch)
                maps = walk_patch(patch, inside, start, loop, flip)
                place = maps and frozenset(maps[2].values())
                if maps is None or place in seen:
                    continue
                if order is None:
                    order = list(maps[0])
                    source = np.array([v.co[:] for v in order]) @ matrix.T
                    source -= source.mean(axis=0)
                    size = np.linalg.norm(source, axis=1).max()
                target = np.array([maps[0][v].co[:] for v in order]) @ matrix.T
                target -= target.mean(axis=0)
                other = np.linalg.norm(target, axis=1).max()
                if any_size:
                    target *= size / max(other, 1e-20)
                error = fit_error(source, target)
                if error > limit * max(size, 0 if any_size else other) + 1e-6:
                    continue
                if place not in good or error < good[place][0] - 1e-7:
                    good[place] = error, maps
        seen.update(good)
        for _, maps in good.values():
            yield maps
        if budget < 0:
            return


def shape_of(part, shapes):
    if id(part) not in shapes:
        shapes[id(part)] = PartShape(part[0], part[2])
    return shapes[id(part)]


class MESH_OT_blendtoys_similar(bpy.types.Operator):
    bl_idname = "mesh.blendtoys_similar"
    bl_label = "Similar Selection"
    bl_description = "Finds and selects parts similar to the selected one. Selecting a single face of the part is enough"
    bl_options = {"REGISTER", "UNDO"}

    area: BoolProperty(
        name="Area", default=True,
        description="On: only parts with the same shape and size. "
                    "Off: every part with the same structure, even if the size differs")
    tolerance: FloatProperty(
        name="Tolerance", default=2.0, min=0.01, soft_max=20.0, max=100.0, precision=2, subtype="PERCENTAGE",
        description="How much the size of the parts may differ. Lower it to tell apart parts of slightly different thickness")
    uv_islands: BoolProperty(
        name="By UV Island", default=False,
        description="Compares UV islands instead of connected parts")
    same_part: BoolProperty(
        name="Within Same Part", default=False,
        description="Also selects matching places on the selected part itself, like the opposite end of a bar. "
                    "Always done when no other similar part is found")
    use_vert: BoolProperty(
        name="Vertex", default=True,
        description="Select the matching vertices on every similar part. With all three on, whole parts are selected")
    use_edge: BoolProperty(
        name="Edge", default=True,
        description="Select the matching edges on every similar part. With all three on, whole parts are selected")
    use_face: BoolProperty(
        name="Face", default=True,
        description="Select the matching faces on every similar part. With all three on, whole parts are selected")

    @classmethod
    def poll(cls, context):
        return context.mode == "EDIT_MESH"

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "area")
        row = layout.row()
        row.enabled = self.area
        row.prop(self, "tolerance")
        layout.prop(self, "uv_islands")
        row = layout.row()
        row.enabled = not (self.use_vert and self.use_edge and self.use_face)
        row.prop(self, "same_part")
        col = layout.column(heading="Select")
        col.prop(self, "use_vert")
        col.prop(self, "use_edge")
        col.prop(self, "use_face")

    def execute(self, context):
        kinds = (self.use_vert, self.use_edge, self.use_face)
        if not any(kinds):
            self.report({"WARNING"}, "Turn on Vertex, Edge or Face")
            return {"FINISHED"}

        settings = context.tool_settings
        meshes, parts, sources = [], [], {}
        seen = set()
        for obj in context.objects_in_mode_unique_data:
            if obj.type != "MESH" or obj.data in seen:
                continue
            seen.add(obj.data)
            bm = bmesh.from_edit_mesh(obj.data)
            for group in (bm.verts, bm.edges, bm.faces):
                group.index_update()
            meshes.append((obj.data, bm))
            uv_layer = bm.loops.layers.uv.active if self.uv_islands else None
            matrix = np.array(obj.matrix_world.to_3x3())
            for faces in find_parts(bm, uv_layer):
                shape = (len(faces), len({e for f in faces for e in f.edges}),
                         len({v for f in faces for v in f.verts}))
                part = (faces, shape, matrix)
                if self.is_source(faces, settings.mesh_select_mode):
                    sources.setdefault(shape, []).append(part)
                else:
                    parts.append(part)

        if not sources:
            self.report({"WARNING"}, "Select a part or one of its faces first")
            return {"CANCELLED"}

        spreads = {shape: np.array([part_spread(f, m) for f, _, m in group])
                   for shape, group in sources.items()} if self.area else {}
        shapes = {}  # hesaplanan parçalar bir daha hesaplanmasın
        found = []  # (kaynak, benzer parça, dönüş)
        for part in parts:
            group = sources.get(part[1])
            if group:
                nearest = self.nearest_size(part_spread(part[0], part[2]), spreads[part[1]]) if self.area else 0
                if nearest is not None:
                    found.append((group[nearest], part, None))
                    continue
            else:
                match = self.same_surface(part, sources, shapes)
                if match:
                    found.append(match)
        count = len(found) + sum(map(len, sources.values()))
        repeats = 0

        if all(kinds):
            chosen = [f for group in sources.values() for faces, _, _ in group for f in faces]
            chosen += [f for _, part, _ in found for f in part[0]]
            failed = 0
        else:
            chosen, failed, repeats = self.matching_items(sources, found, kinds, shapes)
            if not chosen:
                self.report({"WARNING"}, "Nothing of the chosen type is selected")
                return {"FINISHED"}
            settings.mesh_select_mode = kinds

        for mesh, bm in meshes:
            for group in (bm.faces, bm.edges, bm.verts):
                for item in group:
                    item.select = False
            bm.select_history.clear()
        for item in chosen:
            item.select_set(True)
        for mesh, bm in meshes:
            if not all(kinds):
                bm.select_mode = {name for name, on in zip(("VERT", "EDGE", "FACE"), kinds) if on}
                bm.select_flush_mode()
            if hasattr(bm, "uv_select_sync_valid"):
                bm.uv_select_sync_valid = False  # UV penceresi yeni seçimi mesh'ten alsın
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        if failed:
            self.report({"WARNING"}, f"{count - failed} parts selected, {failed} skipped: could not match their layout")
        else:
            text = f"{count} parts selected" if count > 1 or not repeats else ""
            if repeats:
                text += (", " if text else "") + f"{repeats} matching places found on the same part"
            self.report({"INFO"}, text)
        return {"FINISHED"}

    def same_surface(self, part, sources, shapes):
        """Yüz sayısı farklı ama aynı parça mı? Aynı modelin yüzleri farklı bölünmüş kopyalarını bulur."""
        limit = self.tolerance / 100
        for shape, group in sources.items():
            if not shape[2] / 2 <= part[1][2] <= shape[2] * 2:
                continue
            for source in group:
                a, b = shape_of(source, shapes), shape_of(part, shapes)
                size = max(a.spread.max(), b.spread.max())
                if np.abs(a.spread - b.spread).max() > limit * size + 1e-6:
                    continue
                if abs(a.area - b.area) > max(2 * limit, 0.01) * max(a.area, b.area):
                    continue
                side = natural_side(a, b, source[2])
                _, turn = match_by_surface(a, b, side, min(0.01 + limit, 0.1))
                if turn is not None:
                    return source, part, turn
        return None

    def matching_items(self, sources, found, kinds, shapes):
        """Kaynakta seçili olanlar ve benzer parçalardaki karşılıkları."""
        def selected(faces):
            groups = ({v for f in faces for v in f.verts}, {e for f in faces for e in f.edges}, faces)
            return [[i for i in group if i.select] if on else [] for on, group in zip(kinds, groups)]

        picked = {id(source): selected(source[0]) for group in sources.values() for source in group}
        repeats = 0
        if self.same_part or not found:
            limit = self.tolerance / 100 if self.area else 0.02
            for source in (source for group in sources.values() for source in group):
                faces, _, matrix = source
                groups = picked[id(source)]
                extra = [[], [], []]
                for patch in selected_patches(faces, groups):
                    for maps in repeats_of(patch, faces, matrix, limit, not self.area):
                        new = [[table[i] for i in items if i in table] for table, items in zip(maps, groups)]
                        if any(not i.select for items in new for i in items):
                            repeats += 1
                        for old, more in zip(extra, new):
                            old += more
                picked[id(source)] = [list(dict.fromkeys(old + more)) for old, more in zip(groups, extra)]
        chosen = [item for groups in picked.values() for items in groups for item in items]
        failed = 0
        for source, part, turn in found:
            groups = picked[id(source)]
            if not any(groups):
                continue
            items = carry_selection(shape_of(source, shapes), shape_of(part, shapes), source[2], groups, turn)
            if items is None:
                failed += 1
                continue
            chosen += items
        return chosen, failed, repeats

    def nearest_size(self, spread, wanted):
        gap = np.abs(wanted - spread).max(axis=1)
        limit = self.tolerance / 100 * np.maximum(wanted.max(axis=1), spread.max()) + 1e-6
        fits = np.flatnonzero(gap <= limit)
        return int(fits[gap[fits].argmin()]) if len(fits) else None

    @staticmethod
    def is_source(faces, mode):
        if any(f.select for f in faces):
            return True
        if mode[1] and any(e.select for f in faces for e in f.edges):
            return True
        return bool(mode[0]) and any(v.select for f in faces for v in f.verts)


CLUSTER = 128  # birlikte hesaplanan nokta sayısı ve öbek büyüklüğü
LEAF = 12  # yakındaki öbekler bu kadar üçgenlik parçalara bölünerek bakılır


def connected_groups(corners, count):
    """Köşe paylaşan üçgenlere aynı numarayı ver."""
    label = np.arange(count)
    while True:
        low = label[corners].min(axis=1)
        new = label.copy()
        for k in range(3):
            np.minimum.at(new, corners[:, k], low)
        new = new[new]
        if (new == label).all():
            return label[corners[:, 0]]
        label = new


def split_near(points, items, most=CLUSTER):
    """Yakın olanları en fazla most kadarlık öbeklere ayır."""
    stack = [items]
    while stack:
        items = stack.pop()
        if len(items) <= most:
            yield items
            continue
        spot = points[items]
        axis = int(np.ptp(spot, axis=0).argmax())
        order = items[np.argsort(spot[:, axis], kind="stable")]
        stack += [order[:len(order) // 2], order[len(order) // 2:]]


def clusters_of(points, group):
    """Büyük parçalar kendi öbeklerinde, küçükler komşularıyla birlikte."""
    _, number, size = np.unique(group, return_inverse=True, return_counts=True)
    small = size[number] <= CLUSTER
    order = np.argsort(number, kind="stable")
    ends = np.cumsum(size)
    for n in np.flatnonzero(size > CLUSTER):
        for items in split_near(points, order[ends[n] - size[n]:ends[n]]):
            yield items, group[items[0]]
    if small.any():
        for items in split_near(points, np.flatnonzero(small)):
            yield items, -1


class Surroundings:
    """Bir noktanın, kendi parçası dışındaki yüzeylerle ne kadar sarıldığını hesaplar (0: açıkta, 1: tam içeride)."""

    def __init__(self, tri, group):
        # Ters çevrilmiş parçalar da düzgün sayılsın: hacmi eksi çıkanı çevir
        _, number = np.unique(group, return_inverse=True)
        total = np.bincount(number)
        middle = tri.mean(axis=1)
        center = np.stack([np.bincount(number, middle[:, k]) / total for k in range(3)], axis=1)
        local = tri - center[number][:, None]
        volume = np.bincount(number, np.einsum("ij,ij->i", local[:, 0], np.cross(local[:, 1], local[:, 2])))
        flip = volume[number] < 0
        tri = tri.copy()
        tri[flip] = tri[flip][:, ::-1]
        self.tri, self.group = tri, group
        cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]) / 2
        area = np.linalg.norm(cross, axis=1) + 1e-20

        def outline(lists):
            order = np.concatenate(lists)
            start = np.cumsum([0] + [len(i) for i in lists[:-1]])
            weight = np.add.reduceat(area[order], start)
            center = np.add.reduceat(middle[order] * area[order][:, None], start) / weight[:, None]
            number = np.repeat(np.arange(len(lists)), [len(i) for i in lists])
            reach = np.linalg.norm(tri[order] - center[number][:, None], axis=2).max(axis=1)
            return center, np.maximum.reduceat(reach, start), np.add.reduceat(cross[order], start)

        tops, owner, leaves, home = [], [], [], []
        for items, who in clusters_of(middle, group):
            for leaf in split_near(middle, items, LEAF):
                leaves.append(leaf)
                home.append(len(tops))
            tops.append(items)
            owner.append(who)
        self.owner, self.home, self.leaves = np.array(owner), np.array(home), leaves
        self.top, self.leaf = outline(tops), outline(leaves)

    def around(self, points, group):
        result = np.zeros(len(points))

        def work(batch):
            items, owner = batch
            spot = points[items]
            center = spot.mean(axis=0)
            reach = np.linalg.norm(spot - center, axis=1).max()

            def is_far(cells):
                return np.linalg.norm(cells[0] - center, axis=1) - reach > 2 * cells[1]

            use = self.owner != owner if owner >= 0 else np.ones(len(self.owner), bool)
            top_far = is_far(self.top)
            near = (use & ~top_far)[self.home]
            leaf_far = is_far(self.leaf)
            total = np.zeros(len(items))
            for cells, chosen in ((self.top, use & top_far), (self.leaf, near & leaf_far)):
                away = (cells[0][chosen] - center).astype(np.float32)[None] - (spot - center).astype(np.float32)[:, None]
                square = np.einsum("nki,nki->nk", away, away)
                push = cells[2][chosen].astype(np.float32)
                total += (np.einsum("nki,ki->nk", away, push) / (square * np.sqrt(square))).sum(axis=1)
            exact = np.flatnonzero(near & ~leaf_far)
            if len(exact):
                exact = np.concatenate([self.leaves[n] for n in exact])
                angle = solid_angles((spot - center).astype(np.float32), (self.tri[exact] - center).astype(np.float32))
                angle[group[items][:, None] == self.group[exact][None]] = 0
                total += angle.sum(axis=1)
            result[items] = total / (4 * math.pi)

        # Yalnızca sayı hesabı, Blender verisine dokunmuyor; o yüzden çekirdeklere bölünebilir
        with ThreadPoolExecutor(max(1, min(8, (os.cpu_count() or 2) - 2))) as pool:
            list(pool.map(work, clusters_of(points, group)))
        return result


def solid_angles(points, tri):
    a, b, c = (tri[None, :, k] - points[:, None] for k in range(3))
    la, lb, lc = (np.sqrt(np.einsum("nki,nki->nk", v, v)) for v in (a, b, c))
    top = np.einsum("nki,nki->nk", a, np.cross(b, c))
    bottom = (la * lb * lc + np.einsum("nki,nki->nk", a, b) * lc
              + np.einsum("nki,nki->nk", b, c) * la + np.einsum("nki,nki->nk", c, a) * lb)
    return 2 * np.arctan2(top, bottom)


class MESH_OT_blendtoys_interior(bpy.types.Operator):
    bl_idname = "mesh.blendtoys_interior"
    bl_label = "Interior Selection"
    bl_description = "Selects faces hidden inside other parts, so you can delete them. Nothing has to be selected first"
    bl_options = {"REGISTER", "UNDO"}

    enclosure: FloatProperty(
        name="Enclosure", default=50.0, min=5.0, max=99.0, precision=0, subtype="PERCENTAGE",
        description="How much a face must be surrounded to count as inside. "
                    "Lower it when the outer part has large openings, raise it if visible faces get selected")
    partial: BoolProperty(
        name="Include Partly Inside", default=False,
        description="Also selects faces that are cut by the outer part. Deleting those can leave visible holes")
    other_objects: BoolProperty(
        name="Use Other Objects", default=True,
        description="Also checks against the other visible objects. Off: only parts of the objects being edited")

    @classmethod
    def poll(cls, context):
        return context.mode == "EDIT_MESH"

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "enclosure")
        layout.prop(self, "partial")
        layout.prop(self, "other_objects")

    def execute(self, context):
        edited, tris, groups, first = [], [], [], 0
        in_mode = [o for o in context.objects_in_mode_unique_data if o.type == "MESH"]
        for obj in in_mode:
            bm = bmesh.from_edit_mesh(obj.data)
            for items in (bm.verts, bm.faces):
                items.index_update()
            points = to_world(np.array([v.co[:] for v in bm.verts]).reshape(-1, 3), obj.matrix_world)
            loops = [t for t in bm.calc_loop_triangles() if not t[0].face.hide]
            corners = np.array([[l.vert.index for l in t] for t in loops], int).reshape(-1, 3)
            group = weld_groups(points, corners) + first
            face_group = np.zeros(len(bm.faces), int)
            face_group[[t[0].face.index for t in loops]] = group
            first += len(points)
            edited.append((obj, bm, points, face_group))
            tris.append(points[corners])
            groups.append(group)
        if self.other_objects:
            depsgraph = context.evaluated_depsgraph_get()
            for obj in context.visible_objects:
                if obj.type != "MESH" or obj.mode == "EDIT" or obj.display_type in {"WIRE", "BOUNDS"}:
                    continue
                shown = obj.evaluated_get(depsgraph)
                mesh = shown.to_mesh()
                mesh.calc_loop_triangles()
                points = np.empty(len(mesh.vertices) * 3)
                mesh.vertices.foreach_get("co", points)
                corners = np.empty(len(mesh.loop_triangles) * 3, np.int32)
                mesh.loop_triangles.foreach_get("vertices", corners)
                shown.to_mesh_clear()
                points = to_world(points.reshape(-1, 3), obj.matrix_world)
                corners = corners.reshape(-1, 3)
                tris.append(points[corners])
                groups.append(weld_groups(points, corners) + first)
                first += len(points)
        tris, groups = np.concatenate(tris), np.concatenate(groups)
        if not len(tris):
            self.report({"WARNING"}, "No faces to check")
            return {"CANCELLED"}

        world = Surroundings(tris, groups)
        size = float(np.ptp(tris.reshape(-1, 3), axis=0).max())
        limit = self.enclosure / 100
        count = 0
        for obj, bm, points, face_group in edited:
            hits = self.inside_faces(bm, points, face_group, world, limit, size * 1e-5, obj.matrix_world)
            for items in (bm.faces, bm.edges, bm.verts):
                for item in items:
                    item.select = False
            bm.select_history.clear()
            bm.faces.ensure_lookup_table()
            for n in hits:
                bm.faces[n].select_set(True)
            count += len(hits)
        context.tool_settings.mesh_select_mode = (False, False, True)
        for obj, bm, _, _ in edited:
            bm.select_mode = {"FACE"}
            bm.select_flush_mode()
            if hasattr(bm, "uv_select_sync_valid"):
                bm.uv_select_sync_valid = False
            bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        self.report({"INFO"}, f"{count} interior faces selected" if count else "No interior faces found")
        return {"FINISHED"}

    def inside_faces(self, bm, points, face_group, world, limit, nudge, matrix):
        """Ortası ve bütün köşeleri içeride kalan yüzler. partial açıksa birinin içeride olması yeter."""
        faces = [f for f in bm.faces if not f.hide]
        if not faces:
            return []
        number = np.array([f.index for f in faces])
        turn = np.array(matrix.to_3x3().inverted_safe())
        normal = np.array([f.normal[:] for f in faces]) @ turn
        # Yüzün hemen önüne bak: başka parçaya yapışık yüz içeride, onunla aynı hizadaki yüz dışarıda sayılsın
        normal *= nudge / np.maximum(np.linalg.norm(normal, axis=1), 1e-20)[:, None]
        corners = [[v.index for v in f.verts] for f in faces]
        middle = np.array([points[k].mean(axis=0) for k in corners]) + normal
        inside = world.around(middle, face_group[number]) > limit
        check = np.flatnonzero(~inside if self.partial else inside)
        if len(check):
            owner = np.concatenate([np.full(len(corners[n]), n) for n in check])
            spots = points[np.concatenate([corners[n] for n in check])] + normal[owner]
            spots += (middle[owner] - spots) * 0.03
            around = world.around(spots, face_group[number[owner]]) > limit
            if self.partial:
                inside[owner[around]] = True
            else:
                inside[owner[~around]] = False
        return number[inside].tolist()


def to_world(points, matrix):
    matrix = np.array(matrix)
    return points @ matrix[:3, :3].T + matrix[:3, 3]


def weld_groups(points, corners):
    """Bağlı parçalar. Merge atılmamış modelde üst üste duran vertexler de bağlı sayılır."""
    if not len(corners):
        return np.zeros(0, int)
    step = max(float(np.ptp(points, axis=0).max()) * 1e-5, 1e-9)
    _, same = np.unique(np.round(points / step).astype(np.int64), axis=0, return_inverse=True)
    same = same.reshape(-1)
    return connected_groups(same[corners], len(points))


class WM_OT_blendtoys_github(bpy.types.Operator):
    bl_idname = "wm.blendtoys_github"
    bl_label = "Open GitHub Profile"
    bl_description = "Opens in your browser: " + GITHUB_URL
    bl_options = {"INTERNAL"}

    def execute(self, context):
        return bpy.ops.wm.url_open(url=GITHUB_URL)


class VIEW3D_PT_blendtoys(bpy.types.Panel):
    bl_label = ""  # başlığı draw_header çiziyor, isim tıklanabilsin diye
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "BlendToys"

    def draw_header(self, context):
        row = self.layout.row(align=True)
        row.label(text="BlendToys by")
        scale = context.preferences.system.ui_scale
        if link["scale"] != scale and not bpy.app.timers.is_registered(build_link_icons):
            bpy.app.timers.register(build_link_icons, first_interval=0.0)
        if link["icons"] is None or link["scale"] != scale:
            row.operator("wm.blendtoys_github", text=LINK_TEXT, emboss=False)
            return
        tiles = row.row(align=True)
        tiles.ui_units_x = 0.8 * link["count"]  # simge 16, birim 20: her parçaya tam simge kadar yer
        for i in range(link["count"]):
            tiles.operator("wm.blendtoys_github", text="", emboss=False,
                           icon_value=link["icons"][str(i)].icon_id)

    def draw(self, context):
        pass


class VIEW3D_PT_blendtoys_merge(bpy.types.Panel):
    bl_label = "Merge Tool"
    bl_parent_id = "VIEW3D_PT_blendtoys"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "BlendToys"

    def draw(self, context):
        col = self.layout.column()
        col.scale_y = 1.5
        col.operator("mesh.blendtoys_merge", icon="AUTOMERGE_ON")
        self.layout.label(text="Settings: bottom left after clicking")


class VIEW3D_PT_blendtoys_selection(bpy.types.Panel):
    bl_label = "Selection Tool"
    bl_parent_id = "VIEW3D_PT_blendtoys"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "BlendToys"

    def draw(self, context):
        col = self.layout.column()
        col.scale_y = 1.5
        col.operator("mesh.blendtoys_similar", icon="SELECT_SUBTRACT")
        col.operator("mesh.blendtoys_interior", icon="SELECT_INTERSECT")
        if context.mode != "EDIT_MESH":
            self.layout.label(text="Works in Edit Mode")


def clear_similar_menu():
    """Eklentinin menüye koyduğu her satırı kaldırır, eski kopyadan kalan varsa onu da."""
    menu = bpy.types.VIEW3D_MT_edit_mesh_select_similar
    for draw in list(menu._dyn_ui_initialize()):
        if getattr(draw, "__name__", "") == draw_similar_menu.__name__:
            menu.remove(draw)


def draw_similar_menu(self, context):
    """Edit Mode'daki Shift+G menüsünün altına eklenir."""
    self.layout.separator()
    self.layout.label(text="Selection Tool")
    self.layout.operator("mesh.blendtoys_similar")
    self.layout.operator("mesh.blendtoys_interior")


# Blender panelde renkli yazıya izin vermiyor. Mavi yazı, arayüz fontuyla ekran ölçeğine
# birebir çizilip yan yana simgelere bölünür; ölçek değişince yeniden çizilir.
link = {"icons": None, "scale": None, "count": 0}


def free_link_icons():
    if link["icons"] is not None:
        bpy.utils.previews.remove(link["icons"])
    link.update(icons=None, scale=None, count=0)


def build_link_icons():
    free_link_icons()
    scale = bpy.context.preferences.system.ui_scale
    link["scale"] = scale  # hata olursa da tekrar tekrar deneme, düz yazıya düş
    size = round(16 * scale)
    blf.size(0, 11 * scale)
    text_width = round(blf.dimensions(0, LINK_TEXT)[0])
    count = math.ceil((text_width + 1) / size)
    width = size * count

    offscreen = gpu.types.GPUOffScreen(width, size)
    try:
        with offscreen.bind():
            frame = gpu.state.active_framebuffer_get()
            frame.clear(color=(0.0, 0.0, 0.0, 1.0))
            with gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
                gpu.matrix.load_matrix(Matrix.Identity(4))
                gpu.matrix.load_projection_matrix(Matrix((
                    (2 / width, 0, 0, -1), (0, 2 / size, 0, -1), (0, 0, -1, 0), (0, 0, 0, 1))))
                gpu.state.blend_set("ALPHA")
                blf.color(0, 1.0, 1.0, 1.0, 1.0)
                blf.position(0, 0, round(4.2 * scale), 0)
                blf.draw(0, LINK_TEXT)
                gpu.state.blend_set("NONE")
            buffer = frame.read_color(0, 0, width, size, 4, 0, "FLOAT")
    finally:
        offscreen.free()
    buffer.dimensions = width * size * 4
    mask = list(buffer)[::4]
    line = round(1.5 * scale)  # altı çizili olsun ki link olduğu anlaşılsın
    for y in range(line, line + max(1, int(scale))):
        mask[y * width:y * width + text_width] = [1.0] * text_width

    icons = bpy.utils.previews.new()
    for i in range(count):
        pixels = []
        for y in range(size):
            for a in mask[y * width + i * size:y * width + (i + 1) * size]:
                pixels += (*(c * a for c in LINK_COLOR), a)  # simgeler premultiplied alpha ister
        icon = icons.new(str(i))
        icon.icon_size = (size, size)
        icon.icon_pixels_float = pixels
    link.update(icons=icons, count=count)
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


classes = (
    MESH_OT_blendtoys_merge,
    MESH_OT_blendtoys_similar,
    MESH_OT_blendtoys_interior,
    WM_OT_blendtoys_github,
    VIEW3D_PT_blendtoys,
    VIEW3D_PT_blendtoys_merge,
    VIEW3D_PT_blendtoys_selection,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    clear_similar_menu()
    bpy.types.VIEW3D_MT_edit_mesh_select_similar.append(draw_similar_menu)


def unregister():
    clear_similar_menu()
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    if bpy.app.timers.is_registered(build_link_icons):
        bpy.app.timers.unregister(build_link_icons)
    free_link_icons()


if __name__ == "__main__":
    register()

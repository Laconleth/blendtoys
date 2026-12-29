# SPDX-FileCopyrightText: 2026 Laconleth (https://github.com/Laconleth)
# SPDX-License-Identifier: GPL-3.0-or-later

bl_info = {
    "name": "BlendToys by @laconleth",
    "author": "@laconleth",
    "version": (2, 0, 0),
    "blender": (4, 1, 0),
    "location": "3D Viewport > N paneli > BlendToys",
    "description": "Modelleme araçları: güvenli birleştirme ve benzer parça seçimi",
    "doc_url": "https://github.com/Laconleth",
    "category": "Mesh",
}

import math

import blf
import bmesh
import bpy
import bpy.utils.previews
import gpu
import numpy as np
from bpy.props import BoolProperty, FloatProperty
from mathutils import Matrix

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
    bl_label = "Birleştir ve Düzelt"
    bl_description = "Seçili mesh objelerinin tamamını birleştirir ve gölgelendirmesini düzeltir"
    bl_options = {"REGISTER", "UNDO"}

    distance: FloatProperty(
        name="Mesafe", default=0.0001, min=0.0, soft_max=0.1, precision=5, unit="LENGTH",
        description="Bundan yakın vertexler birleşir")
    safe: BoolProperty(
        name="Detayı koru", default=True,
        description="Mesafe modeldeki en kısa kenara göre fazlaysa otomatik düşürür")
    from_source: BoolProperty(
        name="Keskinliği orijinalden al", default=True,
        description="Keskin kenarları açıyla tahmin etmez, modelin birleştirmeden önceki "
                    "gölgelendirmesinden okur. Düz gölgeli parçalarda yine açı kullanılır")
    angle: FloatProperty(
        name="Keskinlik açısı", default=math.radians(30), min=0.0, max=math.pi, subtype="ANGLE",
        description="Bundan dik kenarlar keskin kalır. Yalnızca orijinalden bilgi alınamayan yerde kullanılır")
    keep_sharp: BoolProperty(
        name="Eski keskin kenarları koru", default=True,
        description="Önceden Mark Sharp yapılmış kenarlara dokunmaz")
    recalc_normals: BoolProperty(name="Normalleri düzelt", default=True)
    clear_normals: BoolProperty(
        name="Eski normal verisini sil", default=True,
        description="İçe aktarılan modelin özel normallerini siler. Kapatırsan orijinal gölgelendirme "
                    "birebir korunur ama sonradan düzenlemesi zorlaşır")
    remove_duplicates: BoolProperty(
        name="Çift yüzleri sil", default=True,
        description="Aynı vertexleri kullanan üst üste yüzleri siler. Bilerek çift yüzlü modellerde kapat")
    remove_walls: BoolProperty(
        name="İç duvarları da sil", default=False,
        description="Üst üste konmuş iki parçanın arasında kalan yüzü siler. Çift yüzleri sil açıkken çalışır")
    weighted: BoolProperty(
        name="Weighted Normal ekle", default=False,
        description="Büyük düz yüzeyleri daha temiz gösteren modifier ekler")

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
            self.report({"WARNING"}, "Object Mode veya Edit Mode'a geç")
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
            self.report({"WARNING"}, "Düzenlenebilir mesh yok")
            return {"CANCELLED"}
        text = f"{merged} vertex birleşti, {duplicates} fazla yüz silindi"
        if limited:
            text += ", detay bozulmasın diye mesafe düşürüldü"
        if skipped:
            text += f", {skipped} bağlı (linked) obje atlandı"
        self.report({"INFO"}, text)
        return {"FINISHED"}


def find_parts(bm, uv_layer):
    """Yüzleri parçalara ayır. uv_layer verilirse UV'si kopuk yerler de ayrı parça sayılır."""
    todo = {f for f in bm.faces if not f.hide}
    while todo:
        stack = [todo.pop()]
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


class MESH_OT_blendtoys_similar(bpy.types.Operator):
    bl_idname = "mesh.blendtoys_similar"
    bl_label = "Similar Selection"
    bl_description = "Seçili parçanın benzerlerini bulup seçer. Parçanın tek bir yüzü seçili olsa yeter"
    bl_options = {"REGISTER", "UNDO"}

    area: BoolProperty(
        name="Area", default=True,
        description="Açık: yalnızca aynı şekil ve boydaki parçalar. "
                    "Kapalı: yapısı aynı olan her parça, büyüklüğü farklı olsa da")
    tolerance: FloatProperty(
        name="Tolerans", default=2.0, min=0.01, soft_max=20.0, max=100.0, precision=2, subtype="PERCENTAGE",
        description="Parçaların ölçüsü en fazla bu kadar farklı olabilir. Düşürürsen kalınlığı az farklı olanları da ayırır")
    uv_islands: BoolProperty(
        name="UV adasına göre", default=False,
        description="Bağlı parçalar yerine UV adalarını karşılaştırır")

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

    def execute(self, context):
        meshes, parts, sources = [], [], []
        seen = set()
        for obj in context.objects_in_mode_unique_data:
            if obj.type != "MESH" or obj.data in seen:
                continue
            seen.add(obj.data)
            bm = bmesh.from_edit_mesh(obj.data)
            meshes.append((obj.data, bm))
            uv_layer = bm.loops.layers.uv.active if self.uv_islands else None
            matrix = np.array(obj.matrix_world.to_3x3())
            for faces in find_parts(bm, uv_layer):
                shape = (len(faces), len({e for f in faces for e in f.edges}),
                         len({v for f in faces for v in f.verts}))
                parts.append((faces, shape, matrix))
                if self.is_source(faces, context.tool_settings.mesh_select_mode):
                    sources.append((faces, shape, matrix))

        if not sources:
            self.report({"WARNING"}, "Önce bir parça ya da parçanın bir yüzünü seç")
            return {"CANCELLED"}

        wanted = {}
        for faces, shape, matrix in sources:
            spreads = wanted.setdefault(shape, {})
            if self.area:
                spread = part_spread(faces, matrix)
                spreads[tuple(spread.round(6))] = spread
        wanted = {shape: np.array(list(s.values())) for shape, s in wanted.items()}
        found = [faces for faces, shape, matrix in parts
                 if shape in wanted and (not self.area or self.same_size(
                     part_spread(faces, matrix), wanted[shape]))]
        for mesh, bm in meshes:
            for group in (bm.faces, bm.edges, bm.verts):
                for item in group:
                    item.select = False
            bm.select_history.clear()
        for faces in found:
            for face in faces:
                face.select_set(True)
        for mesh, bm in meshes:
            if hasattr(bm, "uv_select_sync_valid"):
                bm.uv_select_sync_valid = False  # UV penceresi yeni seçimi mesh'ten alsın
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        self.report({"INFO"}, f"{len(found)} parça seçildi")
        return {"FINISHED"}

    def same_size(self, spread, wanted):
        gap = np.abs(wanted - spread).max(axis=1)
        return bool((gap <= self.tolerance / 100 * np.maximum(wanted.max(axis=1), spread.max()) + 1e-6).any())

    @staticmethod
    def is_source(faces, mode):
        if any(f.select for f in faces):
            return True
        if mode[1] and any(e.select for f in faces for e in f.edges):
            return True
        return bool(mode[0]) and any(v.select for f in faces for v in f.verts)


class WM_OT_blendtoys_github(bpy.types.Operator):
    bl_idname = "wm.blendtoys_github"
    bl_label = "GitHub profilini aç"
    bl_description = "Tıklayınca tarayıcıda açılır: " + GITHUB_URL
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
        self.layout.label(text="Ayarlar: tıkladıktan sonra sol altta")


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
        if context.mode != "EDIT_MESH":
            self.layout.label(text="Edit Mode'da bir parça seç")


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

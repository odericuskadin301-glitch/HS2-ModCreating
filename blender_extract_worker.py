"""在 Blender 后台进程中运行：扫描衣物对象 / 提取 1-5 个材质衣物的 FBX 与基础颜色贴图。

由 blend_extract.py 以 ``blender -b <blend> --factory-startup --python 本文件 -- <job.json>`` 启动。
只读取 .blend（不保存、不改动原工程），按衣物对象名导出选中网格 + 其 Armature 的 FBX，并复制/写出
该网格实际使用材质的基础颜色贴图。多材质对象会在内存中按材质拆成多个单材质网格（不保存 .blend），
一起导出到同一个 FBX。结果 JSON 写到 job 指定的 result_json，供主程序读取。
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import traceback
from collections import Counter
from pathlib import Path

import bpy

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tga", ".bmp", ".webp", ".tif", ".tiff")
MAX_MATERIALS = 5


def _write_result(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def _safe_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(".")
    return cleaned or "garment"


def _get_armature(obj):
    for mod in obj.modifiers:
        if mod.type == "ARMATURE" and mod.object is not None:
            return mod.object
    parent = obj.parent
    while parent is not None:
        if parent.type == "ARMATURE":
            return parent
        parent = parent.parent
    return None


def _used_slots(obj) -> list[dict]:
    counts = Counter(int(p.material_index) for p in obj.data.polygons)
    result = []
    for idx, count in counts.items():
        name = None
        if 0 <= idx < len(obj.material_slots):
            mat = obj.material_slots[idx].material
            name = mat.name if mat else None
        result.append({"index": idx, "name": name, "polygons": count})
    result.sort(key=lambda x: (-x["polygons"], x["index"]))
    return result


def _scan(job: dict) -> dict:
    candidates = []
    for obj in bpy.data.objects:
        if obj.type != "MESH" or not obj.data or len(obj.data.polygons) == 0:
            continue
        arm = _get_armature(obj)
        if arm is None:
            continue
        used = _used_slots(obj)
        candidates.append({
            "name": obj.name,
            "vertices": len(obj.data.vertices),
            "polygons": len(obj.data.polygons),
            "armature": arm.name,
            "armature_bones": len(arm.data.bones),
            "materials_used": [u["name"] for u in used if u["name"]],
            "material_slots": len(obj.material_slots),
            "used_slots": used,
            "hidden": bool(obj.hide_get()) if obj.name in bpy.context.view_layer.objects else None,
        })
    candidates.sort(key=lambda c: (-c["vertices"], c["name"].lower()))
    return {"ok": True, "blend": bpy.data.filepath, "candidates": candidates}


def _find_garment(name: str):
    name = (name or "").strip()
    if not name:
        raise ValueError("衣物名称为空")
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    exact = [o for o in meshes if o.name == name]
    if len(exact) == 1:
        return exact[0]
    ci = [o for o in meshes if o.name.lower() == name.lower()]
    if len(ci) == 1:
        return ci[0]
    sub = [o for o in meshes if name.lower() in o.name.lower()]
    if len(sub) == 1:
        return sub[0]
    if not sub:
        rigged = [o.name for o in meshes if _get_armature(o) is not None]
        raise ValueError(f"未找到衣物网格对象 {name!r}；带骨架的候选：{rigged[:40]}")
    raise ValueError(f"衣物名称 {name!r} 匹配到多个对象：{[o.name for o in sub][:20]}，请写完整对象名")


def _iter_image_nodes(tree, seen):
    if tree is None:
        return
    key = tree.as_pointer()
    if key in seen:
        return
    seen.add(key)
    for node in tree.nodes:
        if node.type == "TEX_IMAGE" and node.image is not None:
            yield node
    for node in tree.nodes:
        if node.type == "GROUP" and node.node_tree is not None:
            yield from _iter_image_nodes(node.node_tree, seen)


def _choose_texture_image(material):
    """返回 (image, reason)。优先 Principled Base Color 直连贴图，其次按名称/尺寸打分。"""
    if material is None or not material.use_nodes or material.node_tree is None:
        raise ValueError(f"材质 {material.name if material else '?'} 没有节点树")
    tree = material.node_tree
    for node in tree.nodes:
        if node.type == "BSDF_PRINCIPLED":
            socket = node.inputs.get("Base Color")
            if socket is not None:
                for link in socket.links:
                    src = link.from_node
                    if src.type == "TEX_IMAGE" and src.image is not None:
                        return src.image, f"principled_base_color:{src.name}"

    nodes = list(_iter_image_nodes(tree, set()))
    if not nodes:
        raise ValueError(f"材质 {material.name!r} 的节点树中没有图片贴图节点")
    scored = []
    for node in nodes:
        img = node.image
        text = f"{node.name} {node.label} {img.name}".lower()
        score = 0.0
        if any(k in text for k in ("base", "diffuse", "albedo", "color", "colour", "maintex", "main_tex", "_d")):
            score += 10.0
        if any(k in text for k in ("toon", "normal", "bump", "mask", "rough", "metal", "spec", "occlusion",
                                   "height", "emission", "light", "shadow")):
            score -= 15.0
        try:
            width, height = img.size
            if width and height:
                score += min(max(width, height), 4096) / 1024.0 * 0.5
        except Exception:
            pass
        try:
            if img.users > 0:
                score += 0.1
        except Exception:
            pass
        scored.append((score, node))
    scored.sort(key=lambda item: -item[0])
    best_score, best = scored[0]
    return best.image, f"node_score:{best.name}:{best_score:.2f}"


def _export_texture(image, out_dir: Path, stem: str) -> tuple[Path, str, str]:
    """复制原始图片文件（保留像素/颜色），或在无可用原文件时由 Blender 写出 PNG。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    src_text = ""
    if image.filepath:
        try:
            src_text = bpy.path.abspath(image.filepath)
        except Exception:
            src_text = image.filepath
    src_path = Path(src_text) if src_text else None
    ext = src_path.suffix.lower() if src_path is not None else ""
    if src_path is not None and src_path.is_file() and ext in IMAGE_EXTS:
        out_path = out_dir / f"{stem}_tex{ext}"
        if out_path.exists():
            out_path.unlink()
        shutil.copy2(str(src_path), str(out_path))
        if out_path.stat().st_size <= 0:
            raise ValueError(f"复制贴图失败（空文件）：{src_path}")
        return out_path, "copied_source", str(src_path)

    out_path = out_dir / f"{stem}_tex.png"
    if out_path.exists():
        out_path.unlink()
    img_copy = image.copy()
    try:
        img_copy.filepath_raw = str(out_path)
        img_copy.file_format = "PNG"
        try:
            img_copy.save()
        except Exception:
            img_copy.filepath_raw = str(out_path)
            img_copy.save_render(str(out_path), scene=bpy.context.scene)
    finally:
        try:
            bpy.data.images.remove(img_copy)
        except Exception:
            pass
    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise ValueError(f"写出贴图失败：{image.name}（{image.filepath!r}）")
    return out_path, "saved_by_blender", src_text


def _split_by_material(obj, used: list[dict], stem: str):
    """在内存中复制并按材质拆分对象；不保存 .blend。返回按 used 顺序命名的网格对象。"""
    for other in bpy.context.view_layer.objects:
        try:
            other.select_set(False)
        except Exception:
            pass
    dup = obj.copy()
    dup.data = obj.data.copy()
    base_name = f"{obj.name}__hs2_split_tmp"
    dup.name = base_name
    dup.data.name = base_name
    for coll in obj.users_collection:
        coll.objects.link(dup)
    try:
        dup.hide_set(False)
    except Exception:
        pass
    dup.hide_viewport = False
    dup.hide_render = False
    dup.hide_select = False
    dup.select_set(True)
    bpy.context.view_layer.objects.active = dup
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.separate(type="MATERIAL")
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")

    parts = [
        o for o in bpy.context.view_layer.objects
        if o.type == "MESH" and o is not obj and (o == dup or o.name.startswith(base_name + "."))
    ]
    if len(parts) != len(used):
        raise RuntimeError(
            f"按材质拆分 {obj.name!r} 得到 {len(parts)} 个网格，预期 {len(used)} 个；"
            "请检查对象是否含蒙皮之外的修改器或重复材质"
        )

    # 通过材质数据块身份和面数匹配拆分后的部件，避免材质重名造成错配
    ordered = []
    for entry in used:
        mat = obj.material_slots[entry["index"]].material
        matches = []
        for part in parts:
            part_used = _used_slots(part)
            if len(part_used) != 1:
                continue
            slot = part_used[0]
            part_mat = part.material_slots[slot["index"]].material if 0 <= slot["index"] < len(part.material_slots) else None
            if (mat is not None and part_mat is not None and mat.as_pointer() == part_mat.as_pointer()
                    and int(slot["polygons"]) == int(entry["polygons"])):
                matches.append(part)
        if len(matches) != 1:
            raise RuntimeError(
                f"拆分 {obj.name!r} 后无法唯一匹配材质 {entry.get('name')!r}（{entry['polygons']} 面）"
            )
        ordered.append(matches[0])

    result = []
    for index, part in enumerate(ordered, 1):
        part.name = f"{stem}__mat{index:02d}"
        part.data.name = part.name
        result.append(part)
    return result


def _export_fbx(objects, armature, out_path: Path) -> None:
    if not isinstance(objects, (list, tuple)):
        objects = [objects]
    for other in bpy.context.view_layer.objects:
        try:
            other.select_set(False)
        except Exception:
            pass
    for target in (*objects, armature):
        try:
            target.hide_set(False)
        except Exception:
            pass
        target.hide_viewport = False
        target.hide_render = False
        target.hide_select = False
        target.select_set(True)
    bpy.context.view_layer.objects.active = armature
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    # FBX_SCALE_NONE + add_leaf_bones=True 与正常显示的同款 mod 的 glove.fbx 一致：
    # SB3U 导入后 Armature localScale=10、245 帧（187 骨 + 57 _end + Armature）、1 网格。
    bpy.ops.export_scene.fbx(
        filepath=str(out_path),
        use_selection=True,
        object_types={"ARMATURE", "MESH"},
        apply_scale_options="FBX_SCALE_NONE",
        axis_forward="-Z",
        axis_up="Y",
        add_leaf_bones=True,
        bake_anim=False,
        use_mesh_modifiers=False,
        use_custom_props=False,
        path_mode="AUTO",
        embed_textures=False,
    )
    if not out_path.is_file() or out_path.stat().st_size <= 0:
        raise RuntimeError(f"FBX 导出失败：{out_path}")


def _extract(job: dict) -> dict:
    out_dir = Path(job["output_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    obj = _find_garment(job.get("garment", ""))
    if not obj.data or len(obj.data.polygons) == 0:
        raise ValueError(f"衣物对象 {obj.name!r} 没有面数据")
    used = _used_slots(obj)
    used_named = [u for u in used if u["name"]]
    names = [u["name"] or f"<slot {u['index']} 空材质>" for u in used]
    if len(used) != len(used_named) or not used:
        raise ValueError(
            f"衣物 {obj.name!r} 的实际材质中存在空材质槽（{', '.join(names)}）；"
            "请先为所有实际使用的材质槽指定材质"
        )
    if len(used) > MAX_MATERIALS:
        raise ValueError(
            f"衣物 {obj.name!r} 实际使用了 {len(used)} 个材质（{', '.join(names)}）；"
            f"当前模块最多支持 {MAX_MATERIALS} 个材质，请先在 Blender 中合并材质后再提取"
        )
    materials = []
    for entry in used:
        mat = obj.material_slots[entry["index"]].material
        if mat is None:
            raise ValueError(f"衣物 {obj.name!r} 的材质槽 {entry['index']} 为空")
        materials.append(mat)

    armature = _get_armature(obj)
    if armature is None:
        raise ValueError(f"衣物 {obj.name!r} 未找到 Armature 修改器或父级 Armature（需带骨骼权重）")

    stem = _safe_name(obj.name)
    if len(used) == 1:
        parts = [obj]
    else:
        parts = _split_by_material(obj, used, stem)

    textures = []
    for index, (entry, mat) in enumerate(zip(used, materials), 1):
        try:
            image, tex_reason = _choose_texture_image(mat)
        except ValueError as exc:
            raise ValueError(f"材质 {mat.name!r} 未找到可用的基础颜色贴图：{exc}") from exc
        tex_stem = stem if len(used) == 1 else f"{stem}__mat{index:02d}"
        texture_path, tex_method, tex_source = _export_texture(image, out_dir, tex_stem)
        textures.append({
            "material": mat.name,
            "texture_name": image.name,
            "texture_file": str(texture_path),
            "texture_source": tex_source,
            "texture_method": tex_method,
            "texture_reason": tex_reason,
            "texture_size": list(image.size) if image.size else None,
        })

    # 检查顶点组与骨架骨骼的对应关系（仅提示，不阻止导出）
    bone_names = {b.name for b in armature.data.bones}
    vg_names = [g.name for g in obj.vertex_groups]
    missing_groups = [g for g in vg_names if g not in bone_names]

    fbx_path = out_dir / f"{stem}.fbx"
    _export_fbx(parts, armature, fbx_path)

    meshes = []
    for index, (part, entry, tex) in enumerate(zip(parts, used, textures), 1):
        meshes.append({
            "index": index,
            "name": part.name,
            "material": entry["name"],
            "polygons": len(part.data.polygons),
            "vertices": len(part.data.vertices),
            "texture_file": tex["texture_file"],
            "texture_name": tex["texture_name"],
            "texture_method": tex["texture_method"],
        })

    first = textures[0]

    return {
        "ok": True,
        "blend": bpy.data.filepath,
        "object": obj.name,
        "vertices": len(obj.data.vertices),
        "polygons": len(obj.data.polygons),
        "armature": armature.name,
        "armature_bones": len(armature.data.bones),
        "material": materials[0].name,
        "materials": [m.name for m in materials],
        "material_count": len(used),
        "materials_used": used,
        "texture_count": len(textures),
        "textures": textures,
        "meshes": meshes,
        "texture_name": first["texture_name"],
        "texture_file": first["texture_file"],
        "texture_source": first["texture_source"],
        "texture_method": first["texture_method"],
        "texture_reason": first["texture_reason"],
        "texture_size": first["texture_size"],
        "fbx_file": str(fbx_path),
        "fbx_size": fbx_path.stat().st_size,
        "fbx_scale": "FBX_SCALE_NONE",
        "leaf_bones": True,
        "vertex_groups": vg_names,
        "vertex_groups_not_in_armature": missing_groups,
    }


def main() -> None:
    argv = sys.argv
    marker = argv.index("--") if "--" in argv else len(argv)
    job_path = Path(argv[marker + 1])
    job = json.loads(job_path.read_text(encoding="utf-8-sig"))
    result_path = Path(job["result_json"])
    try:
        mode = job.get("mode", "extract")
        if mode == "scan":
            result = _scan(job)
        elif mode == "extract":
            result = _extract(job)
        else:
            result = {"ok": False, "error": f"未知模式：{mode}"}
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()}
    _write_result(result_path, result)
    print("BLENDER_EXTRACT_DONE", job.get("mode", "extract"), "ok=" + str(bool(result.get("ok"))))


if __name__ == "__main__":
    main()

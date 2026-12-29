"""Blender-side worker for HS2 high-heel weight preprocessing.

Executed by Blender's own Python, never imported by the PySide6 application::

    blender --factory-startup --background file.blend --python-exit-code 3 \
        --python heel_weight_worker.py -- config.json report.json

Two branches in one pass (so a single staged .blend is produced):
  * high heel (heel_model): record the six foot-bone local X rotations BEFORE any
    modification, resolve bones flexibly, then on isolated copies bake the posed
    body -> transfer world-space BVH weights -> bake the pose as rest -> reverse
    the six angles -> bake the foot shape back to the normal rest shape, and bind
    the result to the ORIGINAL armature with explicit matrices.
  * normal models: clear the original armature pose and transfer weights directly
    from o_body_cf_0's world-space surface (reuses blender_skin_worker sampling).

All geometry matching is done in WORLD space. Object matrices of the original
armature/body/shoe are snapshotted and restored explicitly; no operator
parent_clear(parent_set)/keep_transform chain is used to guess world transforms.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import traceback
from collections import defaultdict

import bpy
from mathutils import Matrix

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import blender_skin_worker as skin
import heel_bones


def info(message: str) -> None:
    print(f"WEIGHT_INFO {message}", flush=True)


def warn(message: str) -> None:
    print(f"WEIGHT_WARN {message}", flush=True)


def _select_only(obj) -> None:
    view_layer = bpy.context.view_layer
    for other in view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    view_layer.objects.active = obj


def _dup_isolated(obj, new_name: str):
    """Duplicate object with independent data, unparented, same world matrix, no modifiers."""
    new = obj.copy()
    new.data = obj.data.copy() if obj.data is not None else None
    bpy.context.scene.collection.objects.link(new)
    new.name = new_name
    new.parent = None
    new.parent_type = "OBJECT"
    new.matrix_parent_inverse = Matrix.Identity(4)
    new.matrix_world = obj.matrix_world.copy()
    for mod in list(new.modifiers):
        new.modifiers.remove(mod)
    return new


def _copy_pose(src_arm, dst_arm) -> None:
    for src_pb, dst_pb in zip(src_arm.pose.bones, dst_arm.pose.bones):
        dst_pb.rotation_mode = src_pb.rotation_mode
        dst_pb.rotation_euler = src_pb.rotation_euler.copy()
        dst_pb.rotation_quaternion = src_pb.rotation_quaternion.copy()
        dst_pb.rotation_axis_angle = tuple(src_pb.rotation_axis_angle)
        dst_pb.location = src_pb.location.copy()
        dst_pb.scale = src_pb.scale.copy()
        dst_pb.matrix_basis = src_pb.matrix_basis.copy()


def _matrix_equal(a, b, tol: float = 1e-5) -> bool:
    return all(abs(a[i][j] - b[i][j]) <= tol for i in range(4) for j in range(4))


def _world_bbox_scale(obj) -> float:
    mw = obj.matrix_world
    xs, ys, zs = [], [], []
    for v in obj.data.vertices:
        p = mw @ v.co
        xs.append(p.x); ys.append(p.y); zs.append(p.z)
    if not xs:
        return 1.0
    return max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 1e-4)


def _world_vertex_positions(obj) -> list:
    mw = obj.matrix_world
    return [mw @ v.co for v in obj.data.vertices]


def _max_vertex_delta(a: list, b: list) -> float:
    if len(a) != len(b):
        return float("inf")
    return max(((p - q).length for p, q in zip(a, b)), default=0.0)


def _resolve_armature(config: dict, heel_obj):
    """Resolve the armature: explicit > single Armature/Armature.001 > disambiguate."""
    explicit = (config.get("armature") or "").strip()
    candidates = [bpy.data.objects.get(n) for n in ("Armature", "Armature.001")]
    candidates = [o for o in candidates if o is not None and o.type == "ARMATURE"]
    if explicit:
        arm = bpy.data.objects.get(explicit)
        if arm is None or arm.type != "ARMATURE":
            raise ValueError(f"找不到指定的 Armature 对象：{explicit}")
        return arm, "explicit"
    if not candidates:
        raise ValueError("找不到 Armature 或 Armature.001，请在界面显式指定 Armature")
    if len(candidates) == 1:
        return candidates[0], "auto_single"

    # 两个骨架都存在：依次看高跟鞋父级、Armature Modifier、六根脚骨匹配度
    if heel_obj is not None:
        if heel_obj.parent in candidates:
            return heel_obj.parent, "auto_parent"
        mods = [m.object for m in heel_obj.modifiers
                if m.type == "ARMATURE" and getattr(m, "object", None) in candidates]
        if len(mods) == 1:
            return mods[0], "auto_modifier"
        best = []
        for arm in candidates:
            names = set(arm.data.bones.keys())
            hit = sum(1 for n in heel_bones.CANONICAL.values() if n in names)
            best.append((hit, arm))
        best.sort(key=lambda x: -x[0])
        if best[0][0] > best[1][0] and best[0][0] >= 6:
            return best[0][1], "auto_bones"
    raise ValueError("同时存在 Armature 与 Armature.001，无法消歧，请在界面显式指定 Armature")


def _extract_angles(arm, slots: dict[str, heel_bones.BoneMatch],
                    angle_tol_deg: float, off_axis_deg: float) -> tuple[dict, dict, dict, list[str]]:
    """从原始 Armature 的 Pose 读取六个脚骨本地 X 转角并校验左右一致。"""
    warnings: list[str] = []
    quat_limit = math.sin(math.radians(off_axis_deg) / 2.0)
    per_slot_rad: dict[str, float] = {}

    for slot, match in slots.items():
        pb = arm.pose.bones[match.actual]
        q = pb.matrix_basis.to_quaternion().normalized()
        if abs(q.y) > quat_limit or abs(q.z) > quat_limit:
            raise ValueError(
                f"{slot}（{match.actual}）存在明显 Y/Z 轴旋转（q.y={q.y:.5f}, q.z={q.z:.5f}），"
                f"当前仅支持纯 X 轴脚骨旋转，请先整理 Pose"
            )
        theta = 2.0 * math.atan2(q.x, q.w)
        while theta > math.pi:
            theta -= 2.0 * math.pi
        while theta < -math.pi:
            theta += 2.0 * math.pi
        per_slot_rad[slot] = theta
        info(f"记录 {slot}={match.actual}：X={math.degrees(theta):.3f}°")

    angles_rad: dict[str, float] = {}
    angles_deg: dict[str, float] = {}
    for role in ("foot01", "foot02", "toes01"):
        left = math.degrees(per_slot_rad[f"{role}_L"])
        right = math.degrees(per_slot_rad[f"{role}_R"])
        if abs(left - right) > angle_tol_deg:
            raise ValueError(f"{role} 左右脚骨 X 旋转不一致：L={left:.3f}°，R={right:.3f}°（容差 {angle_tol_deg}°）")
        deg = (left + right) / 2.0
        angles_deg[role] = deg
        angles_rad[role] = math.radians(deg)

    if all(abs(v) < 1e-4 for v in angles_deg.values()):
        warnings.append("当前 Armature 没有高跟鞋脚部旋转，可能未摆好姿势（三个角度全为 0）")

    def manifest_number(value: float) -> str:
        if abs(value - round(value)) < 1e-4:
            return str(int(round(value)))
        return f"{value:.4f}".rstrip("0").rstrip(".")

    manifest_fields = {role: manifest_number(deg) for role, deg in angles_deg.items()}
    return angles_rad, angles_deg, manifest_fields, warnings


def _set_local_x_rotation(pb, value_rad: float) -> None:
    """把 PoseBone 的本地姿态设为纯 X 轴旋转 value_rad（保留 rotation_mode）。"""
    mode = pb.rotation_mode
    if mode == "QUATERNION":
        half = value_rad / 2.0
        pb.rotation_quaternion = (math.cos(half), math.sin(half), 0.0, 0.0)
    elif mode == "AXIS_ANGLE":
        pb.rotation_axis_angle = (abs(value_rad), 1.0 if value_rad >= 0 else -1.0, 0.0, 0.0)
    else:
        pb.rotation_euler = (value_rad, 0.0, 0.0)


def _apply_lbs_deformation(obj, arm, bone_weights: list[dict[str, float]]):
    """用 Blender 等价的线性混合蒙皮公式，在世界空间把顶点按 arm 当前 Pose 变形。

    v_world' = arm_world @ (sum_b w_b * pose_b.matrix @ rest_b.matrix_local^-1)
               @ arm_world^-1 @ v_world
    与 Armature Modifier（未启用 preserve_volume / envelopes、无父子链）一致，
    避免 bpy.ops.modifier_apply 与 keep_transform 造成的缩放/旋转误差。
    """
    arm_world = arm.matrix_world.copy()
    arm_world_inv = arm_world.inverted()
    delta = {b.name: arm.pose.bones[b.name].matrix @ b.matrix_local.inverted() for b in arm.data.bones}
    identity = Matrix.Identity(4)
    mw = obj.matrix_world.copy()
    mw_inv = mw.inverted()
    out = []
    for v, row in zip(obj.data.vertices, bone_weights):
        pw = mw @ v.co
        p_arm = arm_world_inv @ pw
        acc = None
        total = 0.0
        for bone, weight in row.items():
            if weight <= 0.0:
                continue
            mat = delta.get(bone, identity)
            part = mat @ p_arm * weight
            acc = part if acc is None else acc + part
            total += weight
        if acc is None:
            acc = p_arm
        elif total > 0.0:
            acc = acc / total
        out.append(mw_inv @ (arm_world @ acc))
    return out


def _normalize_weight_rows(items: list[dict[str, float]]) -> list[dict[str, float]]:
    result = []
    for row in items:
        total = sum(row.values())
        result.append({k: v / total for k, v in row.items()} if total > 0 else {})
    return result


def _run_high_heel(config, arm, body, heel, slots, angles_rad, report, warnings):
    """高跟鞋专用分支：副本上完成 Pose→Rest→反向→烘鞋，显式恢复最终绑定。"""
    max_inf = int(config["max_influences"])
    snap = {
        "arm_world": arm.matrix_world.copy(),
        "body_world": body.matrix_world.copy(),
        "heel_world": heel.matrix_world.copy(),
        "heel_parent": heel.parent,
        "heel_parent_type": heel.parent_type,
        "heel_parent_inverse": heel.matrix_parent_inverse.copy(),
        "heel_matrix_local": heel.matrix_local.copy(),
    }
    bone_names = set(arm.data.bones.keys())
    scale = _world_bbox_scale(heel)
    heel_orig_world = _world_vertex_positions(heel)

    info("高跟鞋分支：只在副本上操作，保存显式世界矩阵快照")
    arm_copy = _dup_isolated(arm, "Armature_copy")
    body_copy = _dup_isolated(body, "o_body_cf_0_copy")
    heel_copy = _dup_isolated(heel, "shoe_copy")
    if not (_matrix_equal(arm_copy.matrix_world, snap["arm_world"]) and
            _matrix_equal(body_copy.matrix_world, snap["body_world"]) and
            _matrix_equal(heel_copy.matrix_world, snap["heel_world"])):
        raise RuntimeError("副本世界矩阵与原件不一致")
    _copy_pose(arm, arm_copy)

    # 1) 把当前高跟姿态下的 body 烘成世界空间静态网格（保留原身体顶点组权重）。
    dg = bpy.context.evaluated_depsgraph_get()
    bev = body.evaluated_get(dg)
    bme = bev.to_mesh()
    try:
        if len(bme.vertices) != len(body.data.vertices):
            raise RuntimeError("身体修改器改变了顶点数，无法逐点对应权重")
        evaluated_local = [v.co.copy() for v in bme.vertices]
    finally:
        bev.to_mesh_clear()
    for v, co in zip(body_copy.data.vertices, evaluated_local):
        v.co = co
    body_copy.data.update()

    # 2) 世界空间 BVH 重心插值：从高跟形态的身体表面向原鞋（世界形态）传递权重。
    info(f"世界空间权重采样：高跟形态身体 -> {heel.name}（{len(heel.data.vertices)} 顶点）")
    body_world, body_tris, bvh, body_weights = skin.build_body_surface(body_copy, bone_names)
    weights, sampling = skin.sample_target(heel_copy, body_world, body_tris, bvh, body_weights, max_inf)
    skin.replace_vertex_groups(heel_copy, weights)

    # 3) 把 arm_copy 的当前 Pose 烘成 Rest（只改副本 data）。
    _select_only(arm_copy)
    bpy.ops.object.mode_set(mode="POSE")
    bpy.ops.pose.armature_apply(selected=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    pose_baked_ok = all(
        (arm.matrix_world @ arm.pose.bones[b.name].head - arm_copy.matrix_world @ arm_copy.data.bones[b.name].head_local).length < 1e-3 * scale
        for b in arm.data.bones
    )
    if not pose_baked_ok:
        raise RuntimeError("副本骨架 Pose→Rest 烘焙后关节世界位置不一致")

    # 4) 在 arm_copy 上反向施加记录的六个脚骨 X 转角。
    for role, value in angles_rad.items():
        for side in ("L", "R"):
            name = slots[f"{role}_{side}"].actual
            _set_local_x_rotation(arm_copy.pose.bones[name], -value)
    bpy.context.view_layer.update()

    # 5) 按 arm_copy 的反向姿态，用解析 LBS 把鞋顶点从高跟形态烘回普通 Rest 形态。
    deformed_local = _apply_lbs_deformation(heel_copy, arm_copy, weights)
    for v, co in zip(heel_copy.data.vertices, deformed_local):
        v.co = co
    heel_copy.data.update()
    heel_copy.matrix_world = snap["heel_world"].copy()

    # 6) 清空原 Armature 全部 Pose。
    skin.clear_pose(arm)
    bpy.context.view_layer.update()

    # 7) 显式绑定回原 Armature：矩阵、父级、父逆、修改器目标全部有确定值。
    heel_copy.parent = snap["heel_parent"]
    heel_copy.parent_type = snap["heel_parent_type"]
    heel_copy.matrix_parent_inverse = snap["heel_parent_inverse"].copy()
    heel_copy.matrix_world = snap["heel_world"].copy()
    arm_mods = [m for m in heel_copy.modifiers if m.type == "ARMATURE"]
    if arm_mods:
        arm_mods[0].object = arm
        for extra in arm_mods[1:]:
            heel_copy.modifiers.remove(extra)
    else:
        mod = heel_copy.modifiers.new(name="Armature", type="ARMATURE")
        mod.object = arm
    for bone in arm.data.bones:
        if bone.name not in heel_copy.vertex_groups:
            heel_copy.vertex_groups.new(name=bone.name)
    bpy.context.view_layer.update()

    final_heel_name = heel.name
    bpy.data.objects.remove(heel, do_unlink=True)
    heel_copy.name = final_heel_name
    bpy.data.objects.remove(arm_copy, do_unlink=True)
    bpy.data.objects.remove(body_copy, do_unlink=True)
    bpy.context.view_layer.update()
    final_heel = bpy.data.objects[final_heel_name]

    # 8) 不变量检查。
    names = [g.name for g in final_heel.vertex_groups]
    sums, influences, positive_bones = [], [], set()
    for v in final_heel.data.vertices:
        s = 0.0
        c = 0
        for ge in v.groups:
            if ge.weight > 0.0:
                n = names[ge.group]
                s += ge.weight
                c += 1
                positive_bones.add(n)
        sums.append(s)
        influences.append(c)

    def mean_surface_distance(points) -> float:
        distances = [bvh.find_nearest(p)[3] for p in points]
        return sum(distances) / len(distances) if distances else 0.0

    orig_fit_mean = mean_surface_distance(heel_orig_world)
    # 复现检查：给原 Armature 重新施加记录的三角度，鞋应回到原高跟贴合形态。
    for role, value in angles_rad.items():
        for side in ("L", "R"):
            _set_local_x_rotation(arm.pose.bones[slots[f"{role}_{side}"].actual], value)
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev = final_heel.evaluated_get(dg)
    me = ev.to_mesh()
    try:
        reproduced_world = [ev.matrix_world @ v.co for v in me.vertices]
    finally:
        ev.to_mesh_clear()
    reproduce_delta = _max_vertex_delta(reproduced_world, heel_orig_world)
    reproduced_fit_mean = mean_surface_distance(reproduced_world)
    skin.clear_pose(arm)
    bpy.context.view_layer.update()

    final_arm_mods = [m for m in final_heel.modifiers if m.type == "ARMATURE"]
    final_parent_restored = (
        final_heel.parent == snap["heel_parent"] and
        final_heel.parent_type == snap["heel_parent_type"] and
        _matrix_equal(final_heel.matrix_world, snap["heel_world"]) and
        _matrix_equal(final_heel.matrix_parent_inverse, snap["heel_parent_inverse"])
    )
    final_modifier_target_correct = (
        len(final_arm_mods) == 1 and final_arm_mods[0].object == arm
    )
    all_finite = all(math.isfinite(v.co[i]) for v in final_heel.data.vertices for i in range(3))
    # 与身体表面的贴合度不应比原始高跟鞋明显变差，且相对顶点误差不允许出现量级/轴向错误。
    fit_ok = reproduced_fit_mean <= max(orig_fit_mean * 1.5 + 0.01, 0.02 * scale)
    reproduce_ok = reproduce_delta <= 0.25 * scale and fit_ok
    checks = {
        "bones_resolved": True,
        "copies_isolated": not any(bpy.data.objects.get(n) for n in ("Armature_copy", "o_body_cf_0_copy", "shoe_copy")),
        "final_parent_restored": final_parent_restored,
        "final_modifier_target_correct": final_modifier_target_correct,
        "weights_normalized": bool(sums) and all(abs(s - 1.0) < 1e-5 for s in sums),
        "influences_within_limit": bool(influences) and all(1 <= c <= max_inf for c in influences),
        "weight_groups_are_armature_bones": all(n in bone_names for n in positive_bones),
        "heel_pose_reproduction_ok": reproduce_ok,
        "all_finite_geometry": all_finite,
    }
    info(f"高跟鞋复现：顶点最大偏差 {reproduce_delta:.6f}（包围盒尺度 {scale:.4f}），"
         f"身体贴合均距 {orig_fit_mean:.6f} -> {reproduced_fit_mean:.6f}")
    if not all(checks.values()):
        raise RuntimeError("高跟鞋分支校验失败：" + ", ".join(k for k, v in checks.items() if not v))

    report["target"][final_heel_name] = {
        "vertices": len(final_heel.data.vertices),
        "positive_bones": sorted(positive_bones),
        "influences_min": min(influences),
        "influences_max": max(influences),
        "weight_sum_min": min(sums),
        "weight_sum_max": max(sums),
        "heel_pose_reproduction_delta": reproduce_delta,
        "heel_pose_reproduction_scale": scale,
        **sampling,
    }
    report["heel_checks"] = checks
    report["heel_matrix_snapshot"] = {
        "arm_world": skin.matrix_snapshot(snap["arm_world"]),
        "body_world": skin.matrix_snapshot(snap["body_world"]),
        "heel_world": skin.matrix_snapshot(snap["heel_world"]),
        "heel_parent_inverse": skin.matrix_snapshot(snap["heel_parent_inverse"]),
    }
    return final_heel, checks


def _run_normal_models(config, arm, body, normal_names, report):
    """普通模型分支：Pose 已清空，直接世界空间传递 o_body_cf_0 权重。"""
    if not normal_names:
        return {}, {}
    max_inf = int(config["max_influences"])
    bone_names = set(arm.data.bones.keys())
    body_world, body_tris, bvh, body_weights = skin.build_body_surface(body, bone_names)
    targets = {}
    checks = {}
    for name in normal_names:
        target = bpy.data.objects[name]
        before_matrices = skin.matrix_snapshot(target.matrix_world)
        info(f"普通模型传递权重：{name}（{len(target.data.vertices)} 顶点）")
        weights, sampling = skin.sample_target(target, body_world, body_tris, bvh, body_weights, max_inf)
        skin.replace_vertex_groups(target, weights)
        names = [g.name for g in target.vertex_groups]
        sums, influences, positive = [], [], set()
        for v in target.data.vertices:
            s = 0.0; c = 0
            for ge in v.groups:
                if ge.weight > 0.0:
                    s += ge.weight; c += 1
                    positive.add(names[ge.group])
            sums.append(s); influences.append(c)
        targets[name] = {
            "vertices": len(target.data.vertices),
            "positive_bones": sorted(positive),
            "influences_min": min(influences),
            "influences_max": max(influences),
            "weight_sum_min": min(sums),
            "weight_sum_max": max(sums),
            **sampling,
        }
        checks[f"normal_{name}_normalized"] = all(abs(s - 1.0) < 1e-5 for s in sums)
        checks[f"normal_{name}_influences"] = all(1 <= c <= max_inf for c in influences)
        checks[f"normal_{name}_real_bones"] = all(n in bone_names for n in positive)
        checks[f"normal_{name}_matrix_unchanged"] = before_matrices == skin.matrix_snapshot(target.matrix_world)
    report["normal_targets"] = targets
    return targets, checks


def run(config: dict, report_path: str) -> None:
    started = time.time()
    source = os.path.normcase(os.path.abspath(bpy.data.filepath))
    expected = os.path.normcase(os.path.abspath(config["source_blend"]))
    if source != expected:
        raise ValueError(f"Blender 打开的文件与任务不一致：{bpy.data.filepath} != {config['source_blend']}")
    output = os.path.abspath(config["output_blend"])
    if os.path.normcase(output) == source:
        raise ValueError("Worker 只能写暂存输出，不能直接覆盖源工程")
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    heel_name = (config.get("heel_model") or "").strip()
    normal_names = list(config.get("normal_models") or [])
    body_name = (config.get("body") or "o_body_cf_0").strip()
    max_inf = int(config.get("max_influences", 4))
    if not 1 <= max_inf <= 4:
        raise ValueError("每顶点最大影响数必须在 1～4")
    angle_tol = float(config.get("angle_tolerance_deg", 0.05))
    off_axis_deg = float(config.get("off_axis_tolerance_deg", 1.0))
    if not heel_name and not normal_names:
        raise ValueError("至少需要填写高跟鞋模型或普通权重模型")

    heel = bpy.data.objects.get(heel_name) if heel_name else None
    if heel_name and (heel is None or heel.type != "MESH"):
        raise ValueError(f"找不到高跟鞋 MESH 模型：{heel_name}")
    body = bpy.data.objects.get(body_name)
    if body is None or body.type != "MESH":
        raise ValueError(f"找不到人体源网格：{body_name}")
    seen = set()
    for name in normal_names:
        if not name or name in seen:
            raise ValueError(f"普通模型列表包含空名或重复项：{normal_names}")
        seen.add(name)
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"找不到普通 MESH 模型：{name}")
        if obj == body or name == heel_name:
            raise ValueError(f"普通模型不能是人体源或高跟鞋模型：{name}")

    arm, arm_source = _resolve_armature(config, heel)
    bone_names = set(arm.data.bones.keys())
    if not bone_names:
        raise ValueError(f"{arm.name} 没有骨骼")

    analyze_only = bool(config.get("analyze_only", False))

    report = {
        "ok": False,
        "worker": "heel_weight_worker",
        "mode": "analyze" if analyze_only else ("high_heel" if heel_name else "normal_only"),
        "source_blend": bpy.data.filepath,
        "stage_blend": output,
        "blender_version": list(bpy.data.version),
        "armature": arm.name,
        "armature_resolved_from": arm_source,
        "body": body.name,
        "heel_model": heel_name or None,
        "normal_models": normal_names,
        "max_influences": max_inf,
        "resolved_bones": {},
        "angles_rad": {},
        "angles_deg": {},
        "manifest_fields": {},
        "warnings": [],
        "target": {},
        "normal_targets": {},
        "checks": {},
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    info(f"Armature={arm.name}（来源 {arm_source}），人体源={body.name}，普通模型={normal_names}，高跟鞋={heel_name or '无'}")

    # 仅解析模式：输出脚骨解析结果与角度，不修改、不保存工程。
    if analyze_only:
        if heel is None:
            raise ValueError("解析模式需要填写高跟鞋模型")
        bone_infos = [
            heel_bones.BoneInfo(
                name=b.name,
                parent=b.parent.name if b.parent else None,
                head=(b.head_local.x, b.head_local.y, b.head_local.z),
                tail=(b.tail_local.x, b.tail_local.y, b.tail_local.z),
            )
            for b in arm.data.bones
        ]
        try:
            slots = heel_bones.resolve_foot_bones(bone_infos, config.get("bone_map") or {})
        except heel_bones.HeelBoneMatchError as exc:
            raise ValueError("脚骨匹配失败：" + heel_bones.format_ambiguity_report(exc)) from exc
        report["resolved_bones"] = {slot: m.to_dict() for slot, m in slots.items()}
        report["armature_bones"] = [b.name for b in arm.data.bones]
        angles_rad, angles_deg, manifest_fields, warnings = _extract_angles(
            arm, slots, angle_tol, off_axis_deg
        )
        report["angles_rad"] = angles_rad
        report["angles_deg"] = angles_deg
        report["manifest_fields"] = manifest_fields
        report["warnings"].extend(warnings)
        report["checks"] = {"bones_resolved": True, "left_right_angles_match": True}
        report["integrity_ok"] = True
        report["ok"] = True
        report["elapsed_seconds"] = round(time.time() - started, 2)
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
        return

    # 高跟鞋分支必须先于清姿态执行，否则会丢失原高跟 Pose。
    if heel is not None:
        bone_infos = [
            heel_bones.BoneInfo(
                name=b.name,
                parent=b.parent.name if b.parent else None,
                head=(b.head_local.x, b.head_local.y, b.head_local.z),
                tail=(b.tail_local.x, b.tail_local.y, b.tail_local.z),
            )
            for b in arm.data.bones
        ]
        overrides = config.get("bone_map") or {}
        try:
            slots = heel_bones.resolve_foot_bones(bone_infos, overrides)
        except heel_bones.HeelBoneMatchError as exc:
            raise ValueError("脚骨匹配失败：" + heel_bones.format_ambiguity_report(exc)) from exc
        report["resolved_bones"] = {slot: m.to_dict() for slot, m in slots.items()}
        info("六根脚骨解析：" + ", ".join(f"{k}={v.actual}({v.match})" for k, v in slots.items()))
        angles_rad, angles_deg, manifest_fields, warnings = _extract_angles(
            arm, slots, angle_tol, off_axis_deg
        )
        report["angles_rad"] = angles_rad
        report["angles_deg"] = angles_deg
        report["manifest_fields"] = manifest_fields
        report["warnings"].extend(warnings)
        for w in warnings:
            warn(w)
        info(f"输出角度：foot01={angles_deg['foot01']}° foot02={angles_deg['foot02']}° toes01={angles_deg['toes01']}°")
        final_heel, heel_checks = _run_high_heel(
            config, arm, body, heel, slots, angles_rad, report, warnings
        )
        report["checks"].update(heel_checks)

    _, normal_checks = _run_normal_models(config, arm, body, normal_names, report)
    report["checks"].update(normal_checks)
    report["integrity_ok"] = all(report["checks"].values())
    if not report["integrity_ok"]:
        raise RuntimeError("完整性校验失败：" + ", ".join(k for k, v in report["checks"].items() if not v))

    os.makedirs(os.path.dirname(output), exist_ok=True)
    save_result = bpy.ops.wm.save_as_mainfile(filepath=output, check_existing=False)
    if "FINISHED" not in save_result:
        raise RuntimeError(f"Blender 保存失败：{save_result}")
    report["ok"] = True
    report["elapsed_seconds"] = round(time.time() - started, 2)
    report["saved_size"] = os.path.getsize(output)
    info(f"完整性校验通过，保存暂存工程：{output}")
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)


def main() -> None:
    argv = sys.argv
    if "--" not in argv:
        raise SystemExit("missing worker arguments after --")
    tail = argv[argv.index("--") + 1:]
    if len(tail) != 2:
        raise SystemExit("usage: ... -- config.json report.json")
    config_path, report_path = tail
    try:
        with open(config_path, "r", encoding="utf-8") as fh:
            config = json.load(fh)
        run(config, report_path)
    except BaseException as exc:
        traceback.print_exc()
        try:
            with open(report_path, "w", encoding="utf-8") as fh:
                json.dump({"ok": False, "error_type": type(exc).__name__,
                           "error": str(exc), "traceback": traceback.format_exc()},
                          fh, ensure_ascii=False, indent=1)
        except Exception:
            pass
        print(f"WEIGHT_ERROR {type(exc).__name__}: {exc}", flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    main()

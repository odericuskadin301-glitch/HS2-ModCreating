"""Blender-side worker for HS2 skin preparation.

This file is executed by Blender's own Python, never imported by the PySide6
application directly::

    blender --factory-startup --background file.blend --python-exit-code 3 \
        --python blender_skin_worker.py -- config.json report.json

The worker clears every PoseBone transform of the named Armature and transfers
weights directly from the evaluated body surface to each listed target mesh.
All surface matching is done in WORLD space. No target vertex, UV, material,
parent/inverse matrix, object transform, or modifier is changed.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import time
import traceback
from collections import defaultdict

import bpy
from mathutils import Matrix
from mathutils.bvhtree import BVHTree


def matrix_snapshot(matrix):
    return [[float(v) for v in row] for row in matrix]


def matrix_max_delta(matrix, identity=None):
    if identity is None:
        identity = Matrix.Identity(4)
    return max(abs(matrix[i][j] - identity[i][j]) for i in range(4) for j in range(4))


def world_vertex_hash(obj):
    h = hashlib.sha256()
    mw = obj.matrix_world
    for v in obj.data.vertices:
        p = mw @ v.co
        h.update(struct.pack("<3d", float(p.x), float(p.y), float(p.z)))
    return h.hexdigest()


def weight_hash(obj):
    h = hashlib.sha256()
    names = [g.name for g in obj.vertex_groups]
    for v in obj.data.vertices:
        for ge in sorted(v.groups, key=lambda item: names[item.group]):
            h.update((names[ge.group] + ":" + format(float(ge.weight), ".9g") + ";").encode("utf-8"))
    return h.hexdigest()


def clear_pose(armature):
    """Equivalent to Pose -> Clear Transform -> All for every bone."""
    for pb in armature.pose.bones:
        pb.matrix_basis = Matrix.Identity(4)
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)


def barycentric(p, a, b, c):
    v0 = b - a
    v1 = c - a
    v2 = p - a
    d00 = v0.dot(v0)
    d01 = v0.dot(v1)
    d11 = v1.dot(v1)
    d20 = v2.dot(v0)
    d21 = v2.dot(v1)
    den = d00 * d11 - d01 * d01
    if abs(den) < 1e-24:
        return 1.0, 0.0, 0.0
    v = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    return 1.0 - v - w, v, w


def build_body_surface(body, bone_names):
    """Return world triangles, BVH and per-body-vertex real-bone weights."""
    dg = bpy.context.evaluated_depsgraph_get()
    bev = body.evaluated_get(dg)
    bme = bev.to_mesh()
    try:
        world = [bev.matrix_world @ v.co for v in bme.vertices]
        bme.calc_loop_triangles()
        tris = [tuple(t.vertices) for t in bme.loop_triangles]
        bvh = BVHTree.FromPolygons(world, tris, all_triangles=True, epsilon=0.0)
    finally:
        bev.to_mesh_clear()

    group_names = [g.name for g in body.vertex_groups]
    weights = []
    for v in body.data.vertices:
        row = {}
        for ge in v.groups:
            name = group_names[ge.group]
            if ge.weight > 0.0 and name in bone_names:
                row[name] = float(ge.weight)
        total = sum(row.values())
        if total <= 0.0:
            raise ValueError(f"人体源顶点 {v.index} 没有匹配 Armature 的有效权重")
        weights.append({name: w / total for name, w in row.items()})
    return world, tris, bvh, weights


def sample_target(target, body_world, body_tris, bvh, body_weights, max_influences):
    weights = []
    distances = []
    triangle_ids = set()
    max_candidates = 0
    for vi, v in enumerate(target.data.vertices):
        # Target data vertices are in target local space. Convert to WORLD only for matching.
        pw = target.matrix_world @ v.co
        loc, _normal, tri_index, distance = bvh.find_nearest(pw)
        if tri_index is None:
            raise ValueError(f"{target.name} 顶点 {vi} 找不到人体源表面")
        distances.append(float(distance))
        triangle_ids.add(tri_index)
        a, b, c = (body_world[j] for j in body_tris[tri_index])
        lam = [max(0.0, float(x)) for x in barycentric(loc, a, b, c)]
        lam_sum = sum(lam)
        if lam_sum <= 0.0:
            raise ValueError(f"{target.name} 顶点 {vi} 的重心坐标为 0")
        lam = [x / lam_sum for x in lam]
        blended = defaultdict(float)
        for body_vertex, multiplier in zip(body_tris[tri_index], lam):
            for bone, weight in body_weights[body_vertex].items():
                blended[bone] += multiplier * weight
        candidates = sorted(((bone, w) for bone, w in blended.items() if w > 1e-8), key=lambda item: -item[1])
        max_candidates = max(max_candidates, len(candidates))
        top = candidates[:max_influences]
        total = sum(w for _, w in top)
        if not top or total <= 0.0:
            raise ValueError(f"{target.name} 顶点 {vi} 插值后没有有效权重")
        weights.append({bone: float(w / total) for bone, w in top})
    return weights, {
        "distance_to_body_surface_min": min(distances),
        "distance_to_body_surface_mean": sum(distances) / len(distances),
        "distance_to_body_surface_max": max(distances),
        "max_weight_candidates_before_limit": max_candidates,
        "nearest_body_triangles_used": len(triangle_ids),
    }


def replace_vertex_groups(target, weights):
    """Replace only vertex groups and weights; leave geometry and transforms untouched."""
    old_group_count = len(target.vertex_groups)
    old_positive_names = sorted({
        target.vertex_groups[ge.group].name
        for v in target.data.vertices for ge in v.groups if ge.weight > 0.0
    })
    for group in list(target.vertex_groups):
        target.vertex_groups.remove(group)
    used = sorted({bone for row in weights for bone in row})
    groups = {bone: target.vertex_groups.new(name=bone) for bone in used}
    for vi, row in enumerate(weights):
        for bone, weight in row.items():
            groups[bone].add([vi], float(weight), "REPLACE")
    target.data.update()
    return old_group_count, old_positive_names


def pose_report(armature):
    return {
        "bone_count": len(armature.pose.bones),
        "nonidentity_count": sum(1 for pb in armature.pose.bones if matrix_max_delta(pb.matrix_basis) > 0.0),
        "max_abs_matrix_basis_delta_from_identity": max(matrix_max_delta(pb.matrix_basis) for pb in armature.pose.bones) if len(armature.pose.bones) else 0.0,
        "max_abs_location": max((max(abs(v) for v in pb.location) for pb in armature.pose.bones), default=0.0),
        "max_abs_rotation_quaternion_from_identity": max((max(abs(pb.rotation_quaternion[i] - (1.0 if i == 0 else 0.0)) for i in range(4)) for pb in armature.pose.bones), default=0.0),
        "max_abs_scale_delta_from_one": max((max(abs(pb.scale[i] - 1.0) for i in range(3)) for pb in armature.pose.bones), default=0.0),
    }


def run(config, report_path):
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

    arm = bpy.data.objects.get(config["armature"])
    body = bpy.data.objects.get(config["body"])
    targets = [bpy.data.objects.get(name) for name in config["targets"]]
    if arm is None or arm.type != "ARMATURE":
        raise ValueError(f"找不到 Armature 对象：{config['armature']}")
    if body is None or body.type != "MESH":
        raise ValueError(f"找不到人体源网格：{config['body']}")
    for name, target in zip(config["targets"], targets):
        if target is None or target.type != "MESH":
            raise ValueError(f"找不到目标网格：{name}")
        if target == body or target == arm:
            raise ValueError(f"目标模型不能是人体源或骨架：{name}")
    if not targets:
        raise ValueError("至少需要一个目标网格名称")
    max_influences = int(config.get("max_influences", 4))
    if not 1 <= max_influences <= 4:
        raise ValueError("每顶点最大影响数必须在 1～4")
    bone_names = set(arm.data.bones.keys())
    if not bone_names:
        raise ValueError("Armature 没有骨骼")

    report = {
        "ok": False,
        "worker": "blender_skin_worker",
        "source_blend": bpy.data.filepath,
        "stage_blend": output,
        "blender_version": list(bpy.data.version),
        "armature": arm.name,
        "body": body.name,
        "target_names": list(config["targets"]),
        "max_influences_requested": max_influences,
        "before": {},
        "after": {},
        "targets": {},
        "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    protected = [arm, body] + targets
    before_matrices = {
        o.name: {
            "world": matrix_snapshot(o.matrix_world),
            "local": matrix_snapshot(o.matrix_local),
            "parent_inverse": matrix_snapshot(o.matrix_parent_inverse),
        }
        for o in protected
    }
    before_vertices = {o.name: world_vertex_hash(o) for o in protected if o.type == "MESH"}
    before_body_weights = weight_hash(body)
    before_modifiers = {
        o.name: [(m.name, m.type, m.object.name if getattr(m, "object", None) else None,
                  bool(getattr(m, "use_vertex_groups", False)), bool(getattr(m, "use_bone_envelopes", False)),
                  bool(getattr(m, "use_deform_preserve_volume", False))) for m in o.modifiers]
        for o in protected if o.type == "MESH"
    }
    report["before"] = {"pose": pose_report(arm), "matrices": before_matrices, "vertex_world_hashes": before_vertices,
                        "body_weight_hash": before_body_weights, "modifiers": before_modifiers}

    print("SKIN_INFO 清空 Armature 全部骨骼 Pose 通道", flush=True)
    clear_pose(arm)
    bpy.context.view_layer.update()
    pose_after = pose_report(arm)
    report["after"]["pose"] = pose_after
    if pose_after["nonidentity_count"] != 0 or pose_after["max_abs_matrix_basis_delta_from_identity"] != 0.0:
        raise RuntimeError("Pose 清空校验失败")

    body_world, body_tris, bvh, body_weights = build_body_surface(body, bone_names)
    print(f"SKIN_INFO 人体源表面：{len(body_world)} 顶点，{len(body_tris)} 三角面", flush=True)
    for name, target in zip(config["targets"], targets):
        print(f"SKIN_INFO 传递权重：{name} （{len(target.data.vertices)} 顶点）", flush=True)
        weights, sampling = sample_target(target, body_world, body_tris, bvh, body_weights, max_influences)
        old_count, old_positive = replace_vertex_groups(target, weights)
        # Read back actual stored weights for reporting/validation.
        names = [g.name for g in target.vertex_groups]
        stats = defaultdict(lambda: [0, 0.0, 0.0])
        sums = []
        influences = []
        for v in target.data.vertices:
            sm = 0.0
            cnt = 0
            for ge in v.groups:
                if ge.weight > 0.0:
                    n = names[ge.group]
                    w = float(ge.weight)
                    stats[n][0] += 1
                    stats[n][1] += w
                    stats[n][2] = max(stats[n][2], w)
                    sm += w
                    cnt += 1
            sums.append(sm)
            influences.append(cnt)
        report["targets"][name] = {
            "vertices": len(target.data.vertices),
            "old_group_count": old_count,
            "old_positive_group_names": old_positive,
            "new_group_count": len(names),
            "positive_bones": {k: {"vertices": v[0], "weight_sum": v[1], "max_weight": v[2]} for k, v in sorted(stats.items(), key=lambda item: -item[1][1])},
            "weight_sum_min": min(sums),
            "weight_sum_max": max(sums),
            "influences_min": min(influences),
            "influences_max": max(influences),
            **sampling,
        }
        print(f"SKIN_INFO {name}: {len(names)} 个真实骨骼组，权重和 {min(sums):.8f}..{max(sums):.8f}", flush=True)

    bpy.context.view_layer.update()
    after_matrices = {
        o.name: {
            "world": matrix_snapshot(o.matrix_world),
            "local": matrix_snapshot(o.matrix_local),
            "parent_inverse": matrix_snapshot(o.matrix_parent_inverse),
        }
        for o in protected
    }
    after_vertices = {o.name: world_vertex_hash(o) for o in protected if o.type == "MESH"}
    after_body_weights = weight_hash(body)
    after_modifiers = {
        o.name: [(m.name, m.type, m.object.name if getattr(m, "object", None) else None,
                  bool(getattr(m, "use_vertex_groups", False)), bool(getattr(m, "use_bone_envelopes", False)),
                  bool(getattr(m, "use_deform_preserve_volume", False))) for m in o.modifiers]
        for o in protected if o.type == "MESH"
    }
    checks = {
        "poses_cleared": pose_after["nonidentity_count"] == 0 and pose_after["max_abs_matrix_basis_delta_from_identity"] == 0.0,
        "matrices_unchanged": before_matrices == after_matrices,
        "all_mesh_world_vertices_unchanged": before_vertices == after_vertices,
        "body_weights_unchanged": before_body_weights == after_body_weights,
        "modifiers_unchanged": before_modifiers == after_modifiers,
        "all_target_weights_normalized": all(abs(item["weight_sum_min"] - 1.0) < 1e-5 and abs(item["weight_sum_max"] - 1.0) < 1e-5 for item in report["targets"].values()),
        "all_influences_within_limit": all(1 <= item["influences_min"] <= item["influences_max"] <= max_influences for item in report["targets"].values()),
        "all_weight_groups_are_armature_bones": all(name in bone_names for item in report["targets"].values() for name in item["positive_bones"]),
    }
    report["after"].update({"matrices": after_matrices, "vertex_world_hashes": after_vertices, "body_weight_hash": after_body_weights, "modifiers": after_modifiers})
    report["checks"] = checks
    report["integrity_ok"] = all(checks.values())
    if not report["integrity_ok"]:
        raise RuntimeError("完整性校验失败：" + ", ".join(k for k, v in checks.items() if not v))
    os.makedirs(os.path.dirname(output), exist_ok=True)
    print(f"SKIN_INFO 完整性校验通过，保存暂存工程：{output}", flush=True)
    result = bpy.ops.wm.save_as_mainfile(filepath=output, check_existing=False)
    if "FINISHED" not in result:
        raise RuntimeError(f"Blender 保存失败：{result}")
    report["ok"] = True
    report["elapsed_seconds"] = round(time.time() - started, 2)
    report["saved_size"] = os.path.getsize(output)
    with open(report_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)


def main():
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
                json.dump({"ok": False, "error_type": type(exc).__name__, "error": str(exc), "traceback": traceback.format_exc()}, fh, ensure_ascii=False, indent=1)
        except Exception:
            pass
        print(f"SKIN_ERROR {type(exc).__name__}: {exc}", flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    main()

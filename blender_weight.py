"""权重处理控制器（纯 Python，不导入 bpy）。

按 heel_model 分流：
  - heel_model 为空：普通模型全部走已有的 blender_skin 清姿态 + 直接传权重流程。
  - heel_model 非空：普通模型走普通流程，高跟鞋模型单独走高跟鞋专用流程，
    两者不能重叠；高跟鞋流程输出 foot01/foot02/toes01 角度。
两者都在同一 Blender 进程（heel_weight_worker.py）中完成，只生成一个暂存工程，
校验结构化报告后原子写回，覆盖原文件前默认备份，并检查源文件处理期间未被改动。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import blender_skin
from blender_skin import (
    SkinToolError,
    emit,
    file_sha256,
    find_default_blender,
    parse_target_names,
)

LogFn = Callable[[str, str], None]


class WeightToolError(SkinToolError):
    """权重处理校验或执行错误，可直接展示给用户。"""


@dataclass
class WeightTask:
    blender_exe: str
    blend_file: str
    armature: str = ""           # 空 = 自动解析 Armature / Armature.001
    body: str = "o_body_cf_0"
    normal_models: list[str] = field(default_factory=list)
    heel_model: str | None = None
    output_file: str | None = None
    backup: bool = True
    heel_bones: dict[str, str] = field(default_factory=dict)  # 0 级手工指定六根脚骨
    max_influences: int = 4
    angle_tolerance_deg: float = 0.05
    off_axis_tolerance_deg: float = 1.0
    timeout_seconds: int = 600


@dataclass
class WeightProcessResult:
    ok: bool
    output_file: str | None = None
    backup_file: str | None = None
    report: dict[str, Any] | None = None
    angles_deg: dict[str, float] = field(default_factory=dict)
    manifest_fields: dict[str, str] = field(default_factory=dict)
    resolved_bones: dict[str, dict[str, Any]] = field(default_factory=dict)
    lines: list[tuple[str, str]] = field(default_factory=list)
    error: str | None = None


def get_weight_worker_path() -> Path:
    """打包版 Worker 放在独立 workers/ 子目录，避免 Blender 命中 _internal 的 3.10 扩展。"""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    for path in (base / "workers" / "heel_weight_worker.py",
                 base / "heel_weight_worker.py"):
        if path.is_file():
            return path
    raise WeightToolError(f"缺少高跟鞋权重 Worker：{base / 'workers' / 'heel_weight_worker.py'}")


def validate_weight_task(task: WeightTask) -> tuple[Path, Path, Path, list[str], str]:
    """校验任务并返回 (blender, source, final, normal_models, heel_model)。"""
    blender = Path(task.blender_exe.strip().strip('"')).expanduser()
    if not task.blender_exe.strip():
        raise WeightToolError("请填写 Blender 可执行文件路径")
    if not blender.is_file():
        raise WeightToolError(f"Blender 可执行文件不存在：{blender}")
    source = Path(task.blend_file.strip().strip('"')).expanduser()
    if not task.blend_file.strip():
        raise WeightToolError("请选择 .blend 工程")
    if not source.is_file():
        raise WeightToolError(f".blend 文件不存在：{source}")
    source = source.resolve()
    if not task.body.strip():
        raise WeightToolError("人体源网格名不能为空")
    normal_models = parse_target_names(task.normal_models)
    heel_model = (task.heel_model or "").strip()
    if not normal_models and not heel_model:
        raise WeightToolError("至少填写一个普通权重模型或高跟鞋模型")
    if not heel_model and not normal_models:
        raise WeightToolError("高跟鞋模型为空时，必须填写普通权重模型")
    if heel_model and heel_model in normal_models:
        raise WeightToolError(f"高跟鞋模型不能同时出现在普通权重模型中：{heel_model}")
    if task.body.strip() in normal_models or task.body.strip() == heel_model:
        raise WeightToolError("人体源网格不能作为待处理模型")
    try:
        max_inf = int(task.max_influences)
    except (TypeError, ValueError) as exc:
        raise WeightToolError("每顶点最大影响数必须为整数") from exc
    if not 1 <= max_inf <= 4:
        raise WeightToolError("每顶点最大影响数必须在 1～4（HS2/Unity 上限为 4）")
    raw_out = (task.output_file or "").strip().strip('"')
    final = Path(raw_out).expanduser().resolve() if raw_out else source
    if final != source and final.exists():
        raise WeightToolError(f"输出文件已存在，未覆盖：{final}")
    if not final.parent.is_dir():
        raise WeightToolError(f"输出目录不存在：{final.parent}")
    if task.timeout_seconds <= 0:
        raise WeightToolError("超时时间必须大于 0")
    if task.angle_tolerance_deg < 0:
        raise WeightToolError("左右角度容差不能为负数")
    return blender, source, final, normal_models, heel_model


def _next_backup_path(source: Path) -> Path:
    return blender_skin._next_backup_path(source)


def _run_worker(blender: Path, source: Path, config: dict, timeout: int,
                lines: list[tuple[str, str]], log: LogFn | None) -> dict:
    """调用 Blender Worker 并返回解析后的报告，失败抛 WeightToolError。"""
    worker = get_weight_worker_path()
    with tempfile.TemporaryDirectory(prefix="hs2_weight_") as temp_dir:
        config_path = Path(temp_dir) / "config.json"
        report_path = Path(temp_dir) / "report.json"
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=1), encoding="utf-8")
        cmd = [str(blender), "--factory-startup", "--background", str(source),
               "--python-exit-code", "3", "--python", str(worker), "--",
               str(config_path), str(report_path)]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            completed = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, creationflags=creationflags,
            )
        except subprocess.TimeoutExpired as exc:
            raise WeightToolError(f"Blender 处理超时（{timeout} 秒）") from exc
        worker_output = (completed.stdout or "") + (("\n" + completed.stderr) if completed.stderr else "")
        for raw_line in worker_output.splitlines():
            line = raw_line.strip()
            if line.startswith("WEIGHT_INFO "):
                emit(log, lines, "info", line[len("WEIGHT_INFO "):])
            elif line.startswith("WEIGHT_WARN "):
                emit(log, lines, "warn", line[len("WEIGHT_WARN "):])
            elif line.startswith("WEIGHT_ERROR "):
                emit(log, lines, "error", line[len("WEIGHT_ERROR "):])
        report = None
        if report_path.is_file():
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise WeightToolError(f"Blender 报告无法读取：{exc}") from exc
        if completed.returncode != 0:
            if isinstance(report, dict) and report.get("error"):
                raise WeightToolError(f"Blender 工作脚本失败：{report['error']}")
            tail = "\n".join(worker_output.splitlines()[-12:]).strip()
            raise WeightToolError(f"Blender 退出码 {completed.returncode}，没有有效报告。\n{tail}")
        if not isinstance(report, dict) or not report.get("ok"):
            raise WeightToolError("Blender 未返回成功报告")
        return report


def analyze_weight(task: WeightTask, log: LogFn | None = None) -> dict:
    """只读解析六根脚骨与三个角度，不修改 .blend，供界面展示与手工覆盖。"""
    lines: list[tuple[str, str]] = []
    blender, source, _final, normal_models, heel_model = validate_weight_task(task)
    if not heel_model:
        raise WeightToolError("解析脚骨与角度需要先填写高跟鞋模型")
    config = {
        "source_blend": str(source),
        "output_blend": str(source) + ".analyze_only.blend",  # 解析模式不会写文件
        "armature": task.armature.strip(),
        "body": task.body.strip(),
        "normal_models": normal_models,
        "heel_model": heel_model,
        "bone_map": dict(task.heel_bones or {}),
        "max_influences": int(task.max_influences),
        "angle_tolerance_deg": float(task.angle_tolerance_deg),
        "off_axis_tolerance_deg": float(task.off_axis_tolerance_deg),
        "analyze_only": True,
    }
    report = _run_worker(blender, source, config, task.timeout_seconds, lines, log)
    for warning in report.get("warnings", []):
        emit(log, lines, "warn", warning)
    return report


def process_weight_task(task: WeightTask, log: LogFn | None = None) -> WeightProcessResult:
    lines: list[tuple[str, str]] = []
    result = WeightProcessResult(ok=False, lines=lines)
    stage: Path | None = None
    backup_path: Path | None = None
    try:
        blender, source, final, normal_models, heel_model = validate_weight_task(task)
        inplace = final == source
        emit(log, lines, "info", f"Blender：{blender}")
        emit(log, lines, "info", f"工程：{source}")
        emit(log, lines, "info",
             f"Armature={'自动解析' if not task.armature.strip() else task.armature.strip()}；"
             f"人体源={task.body.strip()}；普通模型={normal_models or '无'}；高跟鞋={heel_model or '无'}")
        emit(log, lines, "info",
             "流程：高跟鞋分支记录脚骨 X 转角 → 副本 Pose→Rest→反向→烘鞋；"
             "普通模型清姿态 + 世界空间人体表面插值 → 完整性校验")
        source_hash_before = file_sha256(source)
        if task.backup and inplace:
            backup_path = _next_backup_path(source)
            shutil.copy2(source, backup_path)
            result.backup_file = str(backup_path)
            emit(log, lines, "info", f"已创建备份：{backup_path}")

        stage = final.parent / f".{final.stem}.weight_stage_{uuid.uuid4().hex[:10]}.blend"
        config = {
            "source_blend": str(source),
            "output_blend": str(stage),
            "armature": task.armature.strip(),
            "body": task.body.strip(),
            "normal_models": normal_models,
            "heel_model": heel_model or None,
            "bone_map": dict(task.heel_bones or {}),
            "max_influences": int(task.max_influences),
            "angle_tolerance_deg": float(task.angle_tolerance_deg),
            "off_axis_tolerance_deg": float(task.off_axis_tolerance_deg),
        }
        report = _run_worker(blender, source, config, task.timeout_seconds, lines, log)
        if not report.get("integrity_ok") or not all(report.get("checks", {}).values()):
            raise WeightToolError("Blender 完整性检查未通过")
        if not stage.is_file() or stage.stat().st_size == 0:
            raise WeightToolError("Blender 没有生成有效的暂存工程")
        if report.get("saved_size") != stage.stat().st_size:
            raise WeightToolError("暂存工程大小与 Blender 报告不一致")
        if inplace and file_sha256(source) != source_hash_before:
            raise WeightToolError("处理期间原工程被其他程序修改，已中止覆盖，请关闭 Blender GUI 后重试")

        for warning in report.get("warnings", []):
            emit(log, lines, "warn", warning)
        if heel_model:
            angles = report.get("angles_deg", {})
            fields = report.get("manifest_fields", {})
            emit(log, lines, "ok",
                 f"高跟鞋角度：foot01={fields.get('foot01')}° foot02={fields.get('foot02')}° "
                 f"toes01={fields.get('toes01')}°（{angles.get('foot01', 0):.3f}, "
                 f"{angles.get('foot02', 0):.3f}, {angles.get('toes01', 0):.3f}）")
            for name, item in report.get("target", {}).items():
                emit(log, lines, "info",
                     f"{name}：{item['vertices']}顶点，影响 {item['influences_min']}～{item['influences_max']}，"
                     f"权重和 {item['weight_sum_min']:.8f}～{item['weight_sum_max']:.8f}，"
                     f"复现偏差 {item.get('heel_pose_reproduction_delta', 0):.6f}")
        for name, item in report.get("normal_targets", {}).items():
            emit(log, lines, "info",
                 f"{name}：{item['vertices']}顶点，影响 {item['influences_min']}～{item['influences_max']}，"
                 f"权重和 {item['weight_sum_min']:.8f}～{item['weight_sum_max']:.8f}")
        emit(log, lines, "info", f"完整性校验：{len(report['checks'])} 项全部通过")
        try:
            os.replace(stage, final)
        except OSError as exc:
            raise WeightToolError(f"写回目标失败（文件可能正被 Blender/其他程序占用）：{exc}") from exc
        stage = None
        result.ok = True
        result.output_file = str(final)
        result.report = report
        result.angles_deg = dict(report.get("angles_deg", {}))
        result.manifest_fields = dict(report.get("manifest_fields", {}))
        result.resolved_bones = dict(report.get("resolved_bones", {}))
        emit(log, lines, "ok", f"完成：{final}")
    except WeightToolError as exc:
        result.error = str(exc)
        emit(log, lines, "error", f"失败：{exc}")
    except (OSError, ValueError) as exc:
        result.error = str(exc)
        emit(log, lines, "error", f"失败：{exc}")
    finally:
        if stage is not None and stage.exists():
            try:
                stage.unlink()
            except OSError:
                pass
    return result

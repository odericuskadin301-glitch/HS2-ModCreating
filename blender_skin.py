"""Controller for Blender-backed skin preparation used by mobanTool.

The GUI process does not import bpy. It starts a separately installed Blender in
background mode and gives it ``blender_skin_worker.py``. The worker saves a
validated staged copy; this module only replaces the destination after success.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

LogFn = Callable[[str, str], None]


class SkinToolError(Exception):
    """A validation or execution error that can be shown directly in the UI."""


@dataclass
class SkinTransferTask:
    blender_exe: str
    blend_file: str
    targets: list[str] = field(default_factory=lambda: ["shoe"])
    armature: str = "Armature"
    body: str = "o_body_cf_0"
    output_file: str | None = None  # None/empty: atomic in-place update
    max_influences: int = 4
    backup: bool = True
    timeout_seconds: int = 600


@dataclass
class SkinProcessResult:
    ok: bool
    output_file: str | None = None
    backup_file: str | None = None
    report: dict[str, Any] | None = None
    lines: list[tuple[str, str]] = field(default_factory=list)
    error: str | None = None


def emit(log: LogFn | None, lines: list[tuple[str, str]], level: str, message: str) -> None:
    lines.append((level, message))
    if log is not None:
        log(level, message)


def parse_target_names(text: str | list[str] | tuple[str, ...]) -> list[str]:
    """Split comma/Chinese-comma/semicolon/newline separated target names."""
    if not isinstance(text, str):
        raw = [str(x) for x in text]
    else:
        raw = re.split(r"[,，;；\r\n]+", text)
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        name = item.strip()
        if name and name not in seen:
            seen.add(name)
            result.append(name)
    return result


def find_default_blender() -> str:
    """Find a Blender executable without requiring the user to type a path."""
    env = os.environ.get("BLENDER_EXE", "").strip().strip('"')
    if env and Path(env).is_file():
        return env
    # Known local portable installs are only defaults; the UI remains editable.
    here = Path(__file__).resolve().parent
    candidates = [
        Path(r"D:\HS2Mod\blender-4.5.3-windows-x64\blender.exe"),
        here.parent / "blender-4.5.3-windows-x64" / "blender.exe",
        Path(r"D:\Blender\blender-4.2.2-windows-x64\blender-4.2.2-windows-x64\blender.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    which = shutil.which("blender")
    return which or ""


def get_worker_path() -> Path:
    """Path to the Blender worker, including PyInstaller one-dir builds.

    Packaged workers live in a dedicated ``workers/`` subdir so Blender's own
    Python does not pick up the app's CPython 3.10 .pyd/DLLs from ``_internal``.
    """
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    for path in (base / "workers" / "blender_skin_worker.py",
                 base / "blender_skin_worker.py"):
        if path.is_file():
            return path
    raise SkinToolError(f"缺少 Blender 工作脚本：{base / 'workers' / 'blender_skin_worker.py'}")


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(2 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_skin_task(task: SkinTransferTask) -> tuple[Path, Path, Path, list[str]]:
    """Validate and return Blender exe, source blend, final destination, targets."""
    blender = Path(task.blender_exe.strip().strip('"')).expanduser()
    if not task.blender_exe.strip():
        raise SkinToolError("请填写 Blender 可执行文件路径")
    if not blender.is_file():
        raise SkinToolError(f"Blender 可执行文件不存在：{blender}")
    source = Path(task.blend_file.strip().strip('"')).expanduser()
    if not task.blend_file.strip():
        raise SkinToolError("请选择 .blend 工程")
    if not source.is_file():
        raise SkinToolError(f".blend 文件不存在：{source}")
    source = source.resolve()
    if not task.armature.strip():
        raise SkinToolError("Armature 对象名不能为空")
    if not task.body.strip():
        raise SkinToolError("人体源网格名不能为空")
    targets = parse_target_names(task.targets)
    if not targets:
        raise SkinToolError("至少填写一个需要传递权重的目标网格（如 shoe）")
    if task.body.strip() in targets:
        raise SkinToolError("目标网格不能与人体源网格同名")
    try:
        max_inf = int(task.max_influences)
    except (TypeError, ValueError) as exc:
        raise SkinToolError("每顶点最大影响数必须为整数") from exc
    if not 1 <= max_inf <= 4:
        raise SkinToolError("每顶点最大影响数必须在 1～4（HS2/Unity 上限为 4）")
    raw_out = (task.output_file or "").strip().strip('"')
    final = Path(raw_out).expanduser().resolve() if raw_out else source
    if final != source and final.exists():
        raise SkinToolError(f"输出文件已存在，未覆盖：{final}")
    if not final.parent.is_dir():
        raise SkinToolError(f"输出目录不存在：{final.parent}")
    if task.timeout_seconds <= 0:
        raise SkinToolError("超时时间必须大于 0")
    return blender, source, final, targets


def _next_backup_path(source: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = source.with_name(f"{source.stem}_bak_{stamp}.blend")
    index = 2
    while candidate.exists():
        candidate = source.with_name(f"{source.stem}_bak_{stamp}_{index}.blend")
        index += 1
    return candidate


def process_skin_task(task: SkinTransferTask, log: LogFn | None = None) -> SkinProcessResult:
    lines: list[tuple[str, str]] = []
    result = SkinProcessResult(ok=False, lines=lines)
    stage: Path | None = None
    backup_path: Path | None = None
    try:
        blender, source, final, targets = validate_skin_task(task)
        worker = get_worker_path()
        inplace = final == source
        emit(log, lines, "info", f"Blender：{blender}")
        emit(log, lines, "info", f"工程：{source}")
        emit(log, lines, "info", f"Armature={task.armature}；人体源={task.body}；目标={', '.join(targets)}")
        emit(log, lines, "info", "流程：清空全部骨骼 Pose → 世界空间人体表面最近面插值 → 写入真实骨骼顶点组 → 完整性校验")
        source_hash_before = file_sha256(source)
        if task.backup and inplace:
            backup_path = _next_backup_path(source)
            shutil.copy2(source, backup_path)
            result.backup_file = str(backup_path)
            emit(log, lines, "info", f"已创建备份：{backup_path}")
        # Stage beside destination so os.replace is atomic on the same filesystem.
        stage = final.parent / f".{final.stem}.skin_stage_{uuid.uuid4().hex[:10]}.blend"
        config = {
            "source_blend": str(source), "output_blend": str(stage), "armature": task.armature.strip(),
            "body": task.body.strip(), "targets": targets, "max_influences": int(task.max_influences),
        }
        with tempfile.TemporaryDirectory(prefix="hs2_skin_") as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            report_path = Path(temp_dir) / "report.json"
            config_path.write_text(json.dumps(config, ensure_ascii=False, indent=1), encoding="utf-8")
            cmd = [str(blender), "--factory-startup", "--background", str(source), "--python-exit-code", "3",
                   "--python", str(worker), "--", str(config_path), str(report_path)]
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            try:
                completed = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                           timeout=task.timeout_seconds, creationflags=creationflags)
            except subprocess.TimeoutExpired as exc:
                raise SkinToolError(f"Blender 处理超时（{task.timeout_seconds} 秒）") from exc
            worker_output = (completed.stdout or "") + (("\n" + completed.stderr) if completed.stderr else "")
            for raw_line in worker_output.splitlines():
                line = raw_line.strip()
                if line.startswith("SKIN_INFO "):
                    emit(log, lines, "info", line[len("SKIN_INFO "):])
                elif line.startswith("SKIN_ERROR "):
                    emit(log, lines, "error", line[len("SKIN_ERROR "):])
            report = None
            if report_path.is_file():
                try:
                    report = json.loads(report_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise SkinToolError(f"Blender 报告无法读取：{exc}") from exc
            if completed.returncode != 0:
                if isinstance(report, dict) and report.get("error"):
                    raise SkinToolError(f"Blender 工作脚本失败：{report['error']}")
                tail = "\n".join(worker_output.splitlines()[-12:]).strip()
                raise SkinToolError(f"Blender 退出码 {completed.returncode}，没有有效报告。\n{tail}")
            if not isinstance(report, dict) or not report.get("ok"):
                raise SkinToolError("Blender 未返回成功报告")
            if not report.get("integrity_ok") or not all(report.get("checks", {}).values()):
                raise SkinToolError("Blender 完整性检查未通过")
            if not stage.is_file() or stage.stat().st_size == 0:
                raise SkinToolError("Blender 没有生成有效的暂存工程")
            if report.get("saved_size") != stage.stat().st_size:
                raise SkinToolError("暂存工程大小与 Blender 报告不一致")
            if inplace and file_sha256(source) != source_hash_before:
                raise SkinToolError("处理期间原工程被其他程序修改，已中止覆盖，请关闭 Blender GUI 后重试")
            result.report = report
            emit(log, lines, "info", f"姿态：{report['after']['pose']['bone_count']} 根骨骼，非单位矩阵 {report['after']['pose']['nonidentity_count']} 根")
            for name, item in report["targets"].items():
                emit(log, lines, "info", f"{name}：{item['vertices']}顶点，{item['new_group_count']}个真实骨骼组，最大影响{item['influences_max']}，权重和{item['weight_sum_min']:.8f}～{item['weight_sum_max']:.8f}")
            emit(log, lines, "info", "完整性校验：姿态已清空、矩阵未变、顶点未变、源身体权重未变、修改器未变")
            try:
                os.replace(stage, final)
            except OSError as exc:
                raise SkinToolError(f"写回目标失败（文件可能正被 Blender/其他程序占用）：{exc}") from exc
            stage = None
        result.ok = True
        result.output_file = str(final)
        emit(log, lines, "ok", f"完成：{final}")
    except SkinToolError as exc:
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

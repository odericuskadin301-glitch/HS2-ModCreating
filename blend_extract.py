"""Blender 工程 → 衣物 FBX + 基础颜色贴图的控制器。

GUI 进程不导入 bpy：本模块启动独立 Blender 后台进程（``-b <blend> --factory-startup``）运行
``blender_extract_worker.py``，由它按衣物对象名扫描/导出 FBX 与贴图到指定输出目录，再读取 JSON 结果。
原 .blend 只读打开，不会被修改或保存。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import blender_skin

LogFn = Callable[[str, str], None]
DEFAULT_SCAN_TIMEOUT = 300
DEFAULT_EXTRACT_TIMEOUT = 600


class BlendExtractError(Exception):
    """Blender 提取过程中的可展示错误。"""


def _emit(log: LogFn | None, lines: list[tuple[str, str]] | None, level: str, message: str) -> None:
    if lines is not None:
        lines.append((level, message))
    if log is not None:
        log(level, message)


def get_extract_worker_path() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    for path in (base / "workers" / "blender_extract_worker.py", base / "blender_extract_worker.py"):
        if path.is_file():
            return path
    raise BlendExtractError(
        f"缺少 Blender 提取工作脚本：{base / 'workers' / 'blender_extract_worker.py'}"
    )


def resolve_blender_exe(blender_exe: str = "") -> Path:
    raw = (blender_exe or "").strip().strip('"') or blender_skin.find_default_blender()
    if not raw:
        raise BlendExtractError("找不到 Blender 程序：请在界面中选择 blender.exe")
    path = Path(raw).expanduser()
    if not path.is_file():
        raise BlendExtractError(f"Blender 程序不存在：{path}")
    return path.resolve()


def resolve_blend_file(blend_file: str) -> Path:
    raw = (blend_file or "").strip().strip('"')
    if not raw:
        raise BlendExtractError("请选择 .blend 工程文件")
    path = Path(raw).expanduser()
    if not path.is_file():
        raise BlendExtractError(f"Blender 工程不存在：{path}")
    if path.suffix.lower() != ".blend":
        raise BlendExtractError(f"工程文件扩展名应为 .blend：{path}")
    return path.resolve()


def _decode_output(raw: bytes) -> str:
    for enc in ("utf-8", "mbcs"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def _run_worker(
    blender: Path,
    blend: Path,
    job: dict[str, Any],
    timeout: int,
    log: LogFn | None,
    lines: list[tuple[str, str]] | None,
) -> dict[str, Any]:
    output_dir = Path(job["output_dir"])
    output_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:10]
    job_path = output_dir / f".blender_extract_job_{token}.json"
    result_path = output_dir / f".blender_extract_result_{token}.json"
    job = dict(job)
    job["result_json"] = str(result_path)
    job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")

    cmd = [
        str(blender),
        "-b",
        str(blend),
        "--factory-startup",
        "--python",
        str(get_extract_worker_path()),
        "--",
        str(job_path),
    ]
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    started = time.time()
    _emit(log, lines, "info", f"启动 Blender 后台（{blender.name}，模式 {job.get('mode')}）...")
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise BlendExtractError(f"Blender 后台处理超时（{timeout} 秒）") from exc
    elapsed = time.time() - started
    stdout = _decode_output(proc.stdout or b"")
    stderr = _decode_output(proc.stderr or b"")

    result: dict[str, Any] | None = None
    if result_path.is_file():
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise BlendExtractError(f"读取 Blender 结果失败：{exc}") from exc
    for temp in (job_path, result_path):
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass

    if result is None:
        tail = (stderr or stdout or "").strip()[-1500:]
        raise BlendExtractError(
            f"Blender 未返回结果（退出码 {proc.returncode}，耗时 {elapsed:.1f}s）：{tail}"
        )
    if not result.get("ok"):
        error = result.get("error") or f"Blender 处理失败（退出码 {proc.returncode}）"
        raise BlendExtractError(error)
    _emit(log, lines, "info", f"Blender 后台处理完成（{elapsed:.1f}s）")
    return result


def scan_garments(
    blend_file: str,
    blender_exe: str = "",
    log: LogFn | None = None,
    lines: list[tuple[str, str]] | None = None,
    timeout: int = DEFAULT_SCAN_TIMEOUT,
) -> dict[str, Any]:
    """只读扫描 .blend 中带骨架的衣物网格对象，返回 {"blend", "candidates"}。"""
    blender = resolve_blender_exe(blender_exe)
    blend = resolve_blend_file(blend_file)
    temp_dir = Path(tempfile.mkdtemp(prefix="hs2_blend_scan_"))
    try:
        job = {"mode": "scan", "output_dir": str(temp_dir), "result_json": ""}
        result = _run_worker(blender, blend, job, timeout, log, lines)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
    candidates = result.get("candidates") or []
    _emit(log, lines, "ok", f"扫描完成：找到 {len(candidates)} 个带骨架的网格对象")
    return {"blend": str(blend), "candidates": candidates}


def extract_garment_fbx_texture(
    blender_exe: str,
    blend_file: str,
    garment_name: str,
    output_dir: str | Path,
    log: LogFn | None = None,
    lines: list[tuple[str, str]] | None = None,
    timeout: int = DEFAULT_EXTRACT_TIMEOUT,
) -> dict[str, Any]:
    """从 .blend 导出衣物 FBX 与基础颜色贴图到 output_dir，返回提取报告（含绝对路径）。"""
    name = (garment_name or "").strip()
    if not name:
        raise BlendExtractError("请填写衣物名称（.blend 中的网格对象名）")
    blender = resolve_blender_exe(blender_exe)
    blend = resolve_blend_file(blend_file)
    out = Path(output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    job = {"mode": "extract", "garment": name, "output_dir": str(out), "result_json": ""}
    result = _run_worker(blender, blend, job, timeout, log, lines)
    fbx = Path(result.get("fbx_file") or "")
    texture = Path(result.get("texture_file") or "")
    if not fbx.is_file() or fbx.stat().st_size <= 0:
        raise BlendExtractError(f"Blender 未生成有效的 FBX：{fbx}")
    if not texture.is_file() or texture.stat().st_size <= 0:
        raise BlendExtractError(f"Blender 未生成有效的贴图：{texture}")
    result["fbx_file"] = str(fbx.resolve())
    result["texture_file"] = str(texture.resolve())
    _emit(
        log, lines, "ok",
        f"提取完成：对象 {result.get('object')}（{result.get('vertices')} 顶点，材质 {result.get('material')}）"
        f" → {fbx.name} + {texture.name}（贴图来源：{result.get('texture_method')}）",
    )
    return result

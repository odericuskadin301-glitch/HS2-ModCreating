"""Unity3D（AssetBundle）Texture2D 贴图替换与无损重写。

核心思路来自「无损重写」原型：
    env = UnityPy.load(src_bundle)
    tex = next(o for o in env.objects if o.type.name == "Texture2D").read()
    tex.set_image(img, target_format=TextureFormat.RGBA32, mipmap_count=13)
    tex.save()
    env.file.save(packer="original")

工具化后补充了：
- 任务校验（源文件、PNG、输出路径、mipmap 数量）；
- 可选按名称或序号选择 Texture2D（默认第一个，并列出全部候选）；
- 回读校验：目标贴图尺寸/RGBA32/mipmap 层数/像素与 PNG 完全一致，
  非目标对象字节完全一致、对象类型计数一致；
- 覆盖原文件前备份、保留原始打包设置（packer="original"）、
  通过同目录暂存文件校验后原子替换，失败不改动原文件。

注意：UnityPy 的 Environment 在存活期间会持有已加载文件的句柄（Windows 上
无法重命名/覆盖被占用的文件），因此加载、保存和回读校验分别放在独立函数
作用域中，并在写回前释放引用、调用 gc.collect()。
"""

from __future__ import annotations

import gc
import hashlib
import os
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

LogFn = Callable[[str, str], None]

DEFAULT_MIPMAP_COUNT = 13
MIN_MIPMAP_COUNT = 1
MAX_MIPMAP_COUNT = 16
TARGET_FORMAT_NAME = "RGBA32"


class TextureRepackError(Exception):
    """贴图替换校验或处理失败，可直接展示给用户。"""


@dataclass
class TextureTask:
    src_bundle: str = ""
    src_png: str = ""
    output_file: str | None = None       # 留空 = 校验通过后覆盖源 .unity3d
    texture: str = ""                    # 留空 = 第一个；可填名称或 "#序号"（从 1 开始）
    mipmap_count: int = DEFAULT_MIPMAP_COUNT
    backup: bool = True


@dataclass
class TextureRepackResult:
    ok: bool = False
    output_file: str | None = None
    backup_file: str | None = None
    report: dict[str, Any] = field(default_factory=dict)
    lines: list[tuple[str, str]] = field(default_factory=list)
    error: str | None = None


def _emit(log: LogFn | None, lines: list[tuple[str, str]], level: str, message: str) -> None:
    lines.append((level, message))
    if log is not None:
        log(level, message)


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(2 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _format_bytes(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.2f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def _next_backup_path(source: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = source.with_name(f"{source.stem}_bak_{stamp}{source.suffix}")
    index = 2
    while candidate.exists():
        candidate = source.with_name(f"{source.stem}_bak_{stamp}_{index}{source.suffix}")
        index += 1
    return candidate


def _require_unitypy():
    try:
        import UnityPy
        from PIL import Image
        from UnityPy.enums import TextureFormat
    except ImportError as exc:  # pragma: no cover - 依赖缺失时给出友好信息
        raise TextureRepackError(f"缺少 UnityPy 或 Pillow 依赖：{exc}") from exc
    return UnityPy, TextureFormat, Image


def _format_name(value: Any) -> str:
    try:
        from UnityPy.enums import TextureFormat
        return TextureFormat(int(value)).name
    except Exception:
        return str(value)


def validate_texture_task(task: TextureTask) -> tuple[Path, Path, Path, str, int]:
    """校验任务并返回 (源 bundle, 源 PNG, 最终输出, 贴图选择器, mipmap 数量)。"""
    raw_bundle = (task.src_bundle or "").strip().strip('"')
    if not raw_bundle:
        raise TextureRepackError("请选择要处理的 .unity3d 文件")
    source = Path(raw_bundle).expanduser()
    if not source.is_file():
        raise TextureRepackError(f".unity3d 文件不存在：{source}")
    source = source.resolve()

    raw_png = (task.src_png or "").strip().strip('"')
    if not raw_png:
        raise TextureRepackError("请选择用于替换的 PNG 图片")
    png = Path(raw_png).expanduser()
    if not png.is_file():
        raise TextureRepackError(f"PNG 图片不存在：{png}")
    png = png.resolve()
    if png == source:
        raise TextureRepackError("替换图片不能与 .unity3d 文件相同")

    raw_out = (task.output_file or "").strip().strip('"')
    final = Path(raw_out).expanduser().resolve() if raw_out else source
    if final == png:
        raise TextureRepackError("输出路径不能是替换图片 PNG")
    if final != source and final.exists():
        raise TextureRepackError(f"输出文件已存在，未覆盖：{final}")
    if not final.parent.is_dir():
        raise TextureRepackError(f"输出目录不存在：{final.parent}")

    try:
        mipmap = int(task.mipmap_count)
    except (TypeError, ValueError) as exc:
        raise TextureRepackError("mipmap 数量必须为整数") from exc
    if not MIN_MIPMAP_COUNT <= mipmap <= MAX_MIPMAP_COUNT:
        raise TextureRepackError(
            f"mipmap 数量必须在 {MIN_MIPMAP_COUNT}～{MAX_MIPMAP_COUNT} 之间"
        )

    selector = (task.texture or "").strip()
    return source, png, final, selector, mipmap


def _object_counts(env) -> dict[str, int]:
    counts: dict[str, int] = {}
    for obj in env.objects:
        name = obj.type.name
        counts[name] = counts.get(name, 0) + 1
    return counts


def _object_digest(env, skip_path_ids: set[int]) -> dict[int, tuple[str, str]]:
    """除指定对象外，逐个记录 (类型, 原始数据 SHA-256) 以证明其余对象无损。"""
    result: dict[int, tuple[str, str]] = {}
    for obj in env.objects:
        if obj.path_id in skip_path_ids:
            continue
        result[obj.path_id] = (
            obj.type.name,
            hashlib.sha256(obj.get_raw_data()).hexdigest(),
        )
    return result


def inspect_bundle(bundle_path: str | Path, log: LogFn | None = None) -> dict[str, Any]:
    """只读检测 .unity3d：对象统计与全部 Texture2D 列表。"""
    UnityPy, _TextureFormat, _Image = _require_unitypy()
    raw = str(bundle_path or "").strip().strip('"')
    if not raw:
        raise TextureRepackError("请选择要检测的 .unity3d 文件")
    path = Path(raw).expanduser()
    if not path.is_file():
        raise TextureRepackError(f".unity3d 文件不存在：{path}")
    path = path.resolve()
    lines: list[tuple[str, str]] = []
    _emit(log, lines, "info", f"只读检测：{path}")
    try:
        report = _inspect_bundle(path, log, lines)
    except TextureRepackError:
        raise
    except Exception as exc:
        raise TextureRepackError(f"读取 .unity3d 失败：{type(exc).__name__}: {exc}") from exc
    finally:
        gc.collect()
    return report


def _inspect_bundle(path: Path, log: LogFn | None, lines: list[tuple[str, str]]) -> dict[str, Any]:
    UnityPy, _TextureFormat, _Image = _require_unitypy()
    env = UnityPy.load(str(path))
    if len(env.files) != 1:
        raise TextureRepackError(f"bundle 包含 {len(env.files)} 个文件，仅支持单个 .unity3d 文件")
    objects = _object_counts(env)
    textures: list[dict[str, Any]] = []
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        tex = obj.read()
        textures.append({
            "index": len(textures),
            "name": str(getattr(tex, "m_Name", "") or ""),
            "width": int(getattr(tex, "m_Width", 0) or 0),
            "height": int(getattr(tex, "m_Height", 0) or 0),
            "format": _format_name(getattr(tex, "m_TextureFormat", 0)),
            "format_value": int(getattr(tex, "m_TextureFormat", 0) or 0),
            "mipmap_count": int(getattr(tex, "m_MipCount", 0) or 0),
        })
    report = {
        "bundle": str(path),
        "file_count": len(env.files),
        "size": path.stat().st_size,
        "objects": objects,
        "textures": textures,
    }
    if not textures:
        raise TextureRepackError("bundle 中没有 Texture2D 对象")
    _emit(log, lines, "ok",
          f"检测到 {len(textures)} 个 Texture2D，共 {sum(objects.values())} 个对象，"
          f"大小 {_format_bytes(report['size'])}")
    for item in textures:
        _emit(log, lines, "info",
              f"  #{item['index'] + 1} {item['name']}：{item['width']}x{item['height']} "
              f"{item['format']}，mip {item['mipmap_count']}")
    return report


def _select_texture(texture_objs: list, selector: str, warnings: list[str]):
    """按选择器选出目标 Texture2D，返回 (在 Texture2D 列表中的序号, ObjectReader, Texture2D)。"""
    entries = []
    for index, obj in enumerate(texture_objs):
        tex = obj.read()
        entries.append((index, obj, tex, str(getattr(tex, "m_Name", "") or "")))

    if not selector:
        if len(entries) > 1:
            warnings.append(
                f"bundle 含 {len(entries)} 个 Texture2D，未指定名称，默认替换第一个："
                f"#{entries[0][0] + 1} {entries[0][3]}"
            )
        return entries[0][0], entries[0][1], entries[0][2]

    names = [e[3] for e in entries]
    if selector.startswith("#") and selector[1:].strip().isdigit():
        number = int(selector[1:].strip())
        if not 1 <= number <= len(entries):
            raise TextureRepackError(
                f"Texture2D 序号超出范围：{selector}（共 {len(entries)} 个：{names}）"
            )
        index, obj, tex, _name = entries[number - 1]
        return index, obj, tex

    exact = [e for e in entries if e[3] == selector]
    matches = exact or [e for e in entries if e[3].lower() == selector.lower()]
    if not matches:
        raise TextureRepackError(
            f"找不到名为 {selector!r} 的 Texture2D；可用名称：{names}"
        )
    if len(matches) > 1:
        warnings.append(f"有 {len(matches)} 个同名 Texture2D，使用第一个：{selector}")
    index, obj, tex, _name = matches[0]
    return index, obj, tex


def _build_replaced_bytes(UnityPy, TextureFormat, source: Path, rgba,
                          selector: str, mipmap: int, emit) -> tuple[bytes, dict[str, Any]]:
    """加载源 bundle、替换目标贴图并返回新字节与元数据；返回后释放文件句柄。"""
    try:
        env = UnityPy.load(str(source))
    except Exception as exc:
        raise TextureRepackError(f"无法读取 .unity3d：{exc}") from exc
    if len(env.files) != 1:
        raise TextureRepackError(
            f"bundle 包含 {len(env.files)} 个文件，仅支持单个 .unity3d 文件"
        )
    objects_before = _object_counts(env)
    texture_objs = [o for o in env.objects if o.type.name == "Texture2D"]
    if not texture_objs:
        raise TextureRepackError("bundle 中没有 Texture2D 对象")

    warnings: list[str] = []
    try:
        target_index, target_obj, target_tex = _select_texture(texture_objs, selector, warnings)
    except TextureRepackError:
        raise
    except Exception as exc:
        raise TextureRepackError(f"读取 Texture2D 失败：{exc}") from exc
    for item in warnings:
        emit("warn", item)

    target_name = str(getattr(target_tex, "m_Name", "") or "")
    original_info = {
        "width": int(getattr(target_tex, "m_Width", 0) or 0),
        "height": int(getattr(target_tex, "m_Height", 0) or 0),
        "format": _format_name(getattr(target_tex, "m_TextureFormat", 0)),
        "format_value": int(getattr(target_tex, "m_TextureFormat", 0) or 0),
        "mipmap_count": int(getattr(target_tex, "m_MipCount", 0) or 0),
    }
    emit("info",
         f"目标贴图：#{target_index + 1} {target_name} "
         f"（原 {original_info['width']}x{original_info['height']} "
         f"{original_info['format']}，mip {original_info['mipmap_count']}）")

    digest_before = _object_digest(env, {target_obj.path_id})

    try:
        target_tex.set_image(rgba, target_format=TextureFormat.RGBA32, mipmap_count=mipmap)
        target_tex.save()
    except Exception as exc:
        raise TextureRepackError(f"设置贴图数据失败：{exc}") from exc
    actual_mip = int(getattr(target_tex, "m_MipCount", 0) or 0)
    if actual_mip != mipmap:
        note = f"图片尺寸不足以生成 {mipmap} 层 mipmap，实际使用 {actual_mip} 层"
        warnings.append(note)
        emit("warn", note)

    try:
        data = env.file.save(packer="original")
    except Exception as exc:
        raise TextureRepackError(f"保存 bundle 失败：{exc}") from exc
    if isinstance(data, str):
        data = Path(data).read_bytes()
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise TextureRepackError("UnityPy 保存结果为空")

    meta = {
        "target_index": target_index,
        "target_name": target_name,
        "original": original_info,
        "actual_mip": actual_mip,
        "texture_count": len(texture_objs),
        "objects_before": objects_before,
        "digest_before": digest_before,
        "warnings": warnings,
    }
    return bytes(data), meta


def _verify_stage(UnityPy, TextureFormat, stage: Path, rgba, meta: dict[str, Any]) -> tuple[dict[str, bool], list[str]]:
    """回读暂存文件并校验贴图与其余对象；返回后释放文件句柄。"""
    env2 = UnityPy.load(str(stage))
    checks: dict[str, bool] = {}
    warnings: list[str] = []
    checks["single_bundle_file"] = len(env2.files) == 1
    objects_after = _object_counts(env2)
    checks["objects_preserved"] = objects_after == meta["objects_before"]

    tex_after = [o for o in env2.objects if o.type.name == "Texture2D"]
    target_index = meta["target_index"]
    target_ok = target_index < len(tex_after)
    checks["texture_count_preserved"] = len(tex_after) == meta["texture_count"] and target_ok
    if target_ok:
        target_obj2 = tex_after[target_index]
        try:
            tex2 = target_obj2.read()
            checks["texture_dimensions_match"] = (
                (int(tex2.m_Width), int(tex2.m_Height)) == (rgba.width, rgba.height)
            )
            checks["texture_format_rgba32"] = (
                int(tex2.m_TextureFormat) == int(TextureFormat.RGBA32)
            )
            checks["mipmap_count_ok"] = (
                int(getattr(tex2, "m_MipCount", 0) or 0) == meta["actual_mip"]
                and meta["actual_mip"] >= 1
            )
            try:
                back = tex2.image.convert("RGBA")
                checks["pixels_match_png"] = (
                    back.size == rgba.size and back.tobytes() == rgba.tobytes()
                )
            except Exception as exc:
                warnings.append(f"回读贴图像素失败：{exc}")
                checks["pixels_match_png"] = False
        except Exception as exc:
            warnings.append(f"回读目标贴图失败：{exc}")
            checks["texture_dimensions_match"] = False
            checks["texture_format_rgba32"] = False
            checks["mipmap_count_ok"] = False
            checks["pixels_match_png"] = False
        digest_after = _object_digest(env2, {target_obj2.path_id})
        checks["objects_byte_identical"] = digest_after == meta["digest_before"]
    else:
        for key in ("texture_dimensions_match", "texture_format_rgba32",
                    "mipmap_count_ok", "pixels_match_png", "objects_byte_identical"):
            checks[key] = False
    return checks, warnings


def process_texture_task(task: TextureTask, log: LogFn | None = None) -> TextureRepackResult:
    """执行贴图替换并校验后写回。失败不改动源文件或目标文件。"""
    lines: list[tuple[str, str]] = []
    result = TextureRepackResult(ok=False, lines=lines)
    stage: Path | None = None

    def emit(level: str, message: str) -> None:
        _emit(log, lines, level, message)

    try:
        source, png, final, selector, mipmap = validate_texture_task(task)
        UnityPy, TextureFormat, Image = _require_unitypy()
        inplace = final == source

        emit("info", f"源 .unity3d：{source}（{_format_bytes(source.stat().st_size)}）")
        emit("info", f"替换图片：{png}")
        emit("info",
             f"输出：{'覆盖源文件' if inplace else final}；"
             f"Texture2D={selector or '自动（第一个）'}；mipmap={mipmap}")
        source_hash_before = _file_sha256(source)

        try:
            with Image.open(png) as im:
                png_mode = im.mode
                rgba = im.convert("RGBA")
        except Exception as exc:
            raise TextureRepackError(f"无法读取替换图片：{exc}") from exc
        emit("info",
             f"替换图片：{rgba.width}x{rgba.height}（原图模式 {png_mode}，已转 RGBA）")

        data, meta = _build_replaced_bytes(
            UnityPy, TextureFormat, source, rgba, selector, mipmap, emit
        )
        # 释放 UnityPy 对源文件的引用，Windows 下才能覆盖源文件。
        gc.collect()
        emit("info", f"已生成暂存数据：{_format_bytes(len(data))}")

        stage = final.parent / f".{final.stem}.repack_stage_{uuid.uuid4().hex[:10]}.unity3d"
        stage.write_bytes(data)

        checks, verify_warnings = _verify_stage(UnityPy, TextureFormat, stage, rgba, meta)
        for item in verify_warnings:
            emit("warn", item)
        # 释放 UnityPy 对暂存文件的引用，Windows 下才能替换/清理暂存文件。
        gc.collect()

        source_unchanged = _file_sha256(source) == source_hash_before
        checks["source_unchanged"] = source_unchanged
        if not source_unchanged:
            emit("warn", "处理期间源 .unity3d 被其他程序修改，已中止写回")
        failed = [key for key, value in checks.items() if not value]
        if failed:
            raise TextureRepackError("贴图回读校验失败：" + ", ".join(failed))

        objects_before = meta["objects_before"]
        report: dict[str, Any] = {
            "source_bundle": str(source),
            "source_png": str(png),
            "output_bundle": str(final),
            "inplace": inplace,
            "backup": None,
            "texture": {
                "selector": selector,
                "index": meta["target_index"] + 1,
                "name": meta["target_name"],
                "original": meta["original"],
                "replaced": {
                    "width": rgba.width,
                    "height": rgba.height,
                    "format": TARGET_FORMAT_NAME,
                    "format_value": int(TextureFormat.RGBA32),
                    "mipmap_count": meta["actual_mip"],
                    "requested_mipmap_count": mipmap,
                    "source_png_mode": png_mode,
                },
            },
            "bundle": {
                "file_count": 1,
                "texture_count": meta["texture_count"],
                "objects": objects_before,
            },
            "checks": checks,
            "warnings": list(meta["warnings"]),
            "source_size": source.stat().st_size,
            "output_size": stage.stat().st_size,
        }

        if inplace and task.backup:
            backup_path = _next_backup_path(source)
            try:
                shutil.copy2(source, backup_path)
            except OSError as exc:
                raise TextureRepackError(f"创建备份失败：{exc}") from exc
            result.backup_file = str(backup_path)
            report["backup"] = str(backup_path)
            emit("info", f"已创建备份：{backup_path}")

        try:
            os.replace(stage, final)
        except OSError as exc:
            raise TextureRepackError(f"写回目标失败（文件可能正被占用）：{exc}") from exc
        stage = None

        result.ok = True
        result.output_file = str(final)
        result.report = report
        emit("ok",
             f"完成：{final}（{_format_bytes(report['source_size'])} -> "
             f"{_format_bytes(report['output_size'])}）")
        emit("info",
             f"回读校验：{len(checks)} 项全部通过；贴图 "
             f"{report['texture']['replaced']['width']}x{report['texture']['replaced']['height']} "
             f"{TARGET_FORMAT_NAME}，mip {meta['actual_mip']}")
    except TextureRepackError as exc:
        result.error = str(exc)
        emit("error", f"失败：{exc}")
    except Exception as exc:  # 捕获 UnityPy/Pillow 等非预期异常，避免界面崩溃
        result.error = f"{type(exc).__name__}: {exc}"
        emit("error", f"失败：{result.error}")
    finally:
        gc.collect()
        if stage is not None and stage.exists():
            try:
                stage.unlink()
            except OSError:
                pass
    return result

"""无额外骨骼多材质衣物 mod 生成核心逻辑（最多 5 个材质，兼容单材质）。

流程：
1. 复制 ``resource/衣服mod模板`` 到输出目录（先在输出目录同级的暂存目录中完成，成功后整体移入）。
2. 复用 ``core.process_task`` 填写 manifest.xml / CSV，并把模板 .unity3d 重命名为 mod 名。
3. 清理示例 PNG，把用户预览图转为 PNG 写入 ``abdata/chara/{mod名}.png``。
   若任务提供 ``blend_file`` + ``garment_name``：由 blend_extract 启动 Blender 后台
   （blender_extract_worker.py）按衣物对象名导出 FBX 与基础颜色贴图，预览图留空时用提取贴图生成缩略图。
4. UnityPy：把根 GameObject（prefab）名称设为 mod 名（AssetBundle 内部 m_Name 保持模板值，
   与正常显示的同款 mod 一致）；为了绕过 SB3U 22.3.5 对模板 ``CmpClothes`` 脚本解析失败的
   问题，临时把该 MonoBehaviour 的原始数据保存到工作目录并从包中摘下。
5. 生成 SB3U 脚本并由 ``sb3u/runner.ps1``（驱动 SB3Utility.ScriptMain）执行：
   ImportFbx → MergeFrame(Armature 根) → 对每个网格执行 ReplaceMeshRenderer(B/1..B/N) →
   AlignMeshWithSkinnedMeshRenderer（修正 BindPose 尺度/朝向，否则蒙皮后不可见）→
   复制 N 份模板 ``AIT cloth`` 材质、逐网格绑定并设置各自 mainTex(index=7) → SaveUnity3d。
6. UnityPy：把保存的 CmpClothes 原始数据挂回根 GameObject，把 ``rendCheckVisible``
   设为 B/1..B/N 下全部 SkinnedMeshRenderer 的引用数组，清空 ``rendNormal01``（正常 mod 均为空数组，
   模板里的空引用占位会干扰游戏逻辑）；把新 MB 与全部 MonoScript 补进 AssetBundle 的
   ``m_PreloadTable`` 并扩展主 GameObject 容器的预加载范围，回读校验。
7. 将 ``abdata`` 与 ``manifest.xml`` 以 ZIP_STORED（仅存储）打包为 ``{mod名}.zipmod``。

所有 UnityPy 操作均在独立作用域读取→释放→写盘，避免 Windows 文件句柄占用。
"""

from __future__ import annotations

import csv
import gc
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from xml.etree import ElementTree

import blend_extract
import blender_skin
import core

LogFn = Callable[[str, str], None]

TEMPLATE_DIR_NAME = "衣服mod模板"
MATERIAL_NAME = "AIT cloth"
MAX_MATERIALS = 5
MAIN_TEX_PROPERTY_INDEX = 7
CMPCLOTHES_CLASS = "CmpClothes"
DEFAULT_MOD_TYPE = 240
SB3U_TIMEOUT = 900  # 秒
SKINNED_MESH_RENDERER = 137
MESH_RENDERER = 23
RENDERER_CLASS_IDS = (SKINNED_MESH_RENDERER, MESH_RENDERER)
CLASS_GAME_OBJECT = 1
CLASS_TRANSFORM = 4
CLASS_MATERIAL = 21
CLASS_MONOBEHAVIOUR = 114
CLASS_ASSETBUNDLE = 142
CLASS_TEXTURE2D = 28
CLASS_MESH = 43
_ZIP_PATH_NOISE = (".zipmod",)


class ClothesModError(Exception):
    """可直接展示给用户的错误。"""


@dataclass
class ClothesModTask:
    mod_name: str = ""
    output_dir: str = ""
    preview_image: str = ""
    fbx_file: str = ""
    texture_file: str = ""
    sb3u_exe: str = ""
    mod_type: int = DEFAULT_MOD_TYPE
    # 可选：从 Blender 工程自动提取（blend_file 非空时启用；fbx_file/texture_file 由提取结果提供）
    blend_file: str = ""
    garment_name: str = ""
    blender_exe: str = ""
    # 直接指定 FBX 模式：可选的多贴图列表（按 ImportedMesh 顺序）；留空时解析 texture_file
    texture_files: list[str] = field(default_factory=list)


@dataclass
class ClothesModResult:
    ok: bool = False
    error: str | None = None
    zipmod_path: str | None = None
    bundle_path: str | None = None
    lines: list[tuple[str, str]] = field(default_factory=list)
    report: dict[str, Any] = field(default_factory=dict)


def app_root() -> Path:
    """资源根目录：源码运行时为工具目录，PyInstaller 运行时为 _MEIPASS。"""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent


def template_dir() -> Path:
    return app_root() / "resource" / TEMPLATE_DIR_NAME


def sb3u_runner_path() -> Path:
    return app_root() / "sb3u" / "runner.ps1"


def find_default_sb3u() -> str:
    """在常见位置查找 SB3UtilityScript.exe（仅作设置默认值，不强制保存）。"""
    candidates: list[Path] = []
    for base in (Path.cwd(), app_root(), app_root().parent):
        for pattern in (
            "工具软件/SB3Utility*/**/SB3UtilityScript.exe",
            "SB3Utility*/**/SB3UtilityScript.exe",
            "tools/SB3Utility*/**/SB3UtilityScript.exe",
            "SB3UtilityScript.exe",
        ):
            try:
                candidates.extend(sorted(base.glob(pattern)))
            except OSError:
                continue
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return ""


def _require_unitypy():
    try:
        import UnityPy
        from PIL import Image
    except ImportError as exc:  # pragma: no cover
        raise ClothesModError(f"缺少 UnityPy 或 Pillow 依赖：{exc}") from exc
    return UnityPy, Image


def _emit(log: LogFn | None, lines: list[tuple[str, str]], level: str, message: str) -> None:
    lines.append((level, message))
    if log is not None:
        log(level, message)


def normalize_input_path(raw: str) -> str:
    """规范化界面输入的路径：支持正/反斜杠、引号、环境变量与用户目录。"""
    text = (raw or "").strip().strip('"').strip("'")
    if not text:
        return ""
    text = os.path.expandvars(text)
    text = os.path.expanduser(text)
    if os.name == "nt":
        text = text.replace("/", "\\")
    return text


def _input_path_candidates(text: str) -> list[Path]:
    path = Path(text).expanduser()
    if path.is_absolute():
        return [path]
    bases = [Path.cwd()]
    base = app_root()
    for _ in range(7):
        bases.append(base)
        if base.parent == base:
            break
        base = base.parent
    out: list[Path] = []
    seen: set[str] = set()
    for base in bases:
        candidate = (base / path).resolve()
        key = str(candidate).lower()
        if key not in seen:
            seen.add(key)
            out.append(candidate)
    return out


def resolve_input_file(raw: str, label: str) -> Path:
    """解析已存在的输入文件；相对路径会依次尝试当前目录、工具目录与工作区。"""
    text = normalize_input_path(raw)
    if not text:
        raise ClothesModError(f"请选择{label}")
    for path in _input_path_candidates(text):
        if path.is_file():
            return path
    raise ClothesModError(f"{label}不存在：{Path(text)}")


def _resolve_file(raw: str, label: str) -> Path:
    return resolve_input_file(raw, label)


def _resolve_output_dir(raw: str) -> Path:
    text = normalize_input_path(raw)
    if not text:
        raise ClothesModError("请选择输出目录")
    path = Path(text).expanduser()
    if path.is_absolute():
        return path.resolve()
    candidates = _input_path_candidates(text)
    for candidate in candidates:
        if candidate.parent.exists():
            return candidate
    return candidates[0]


def parse_texture_inputs(raw: str) -> list[str]:
    """把分号或换行分隔的贴图地址拆成列表；保持输入顺序。"""
    parts: list[str] = []
    for item in re.split(r"[\r\n;]+", raw or ""):
        text = item.strip().strip('"').strip("'")
        if text:
            parts.append(text)
    return parts


def _validate_mod_name(name: str) -> None:
    if not name:
        raise ClothesModError("mod 名称不能为空")
    bad = sorted(set(name) & core.INVALID_FILENAME_CHARS)
    if bad:
        raise ClothesModError(f"mod 名称包含非法文件名字符：{''.join(bad)}")
    if name in (".", "..") or name.endswith((" ", ".")):
        raise ClothesModError("mod 名称不能为 . / ..，且不能以空格或句点结尾")
    stem = name.split(".")[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL"} or (len(stem) == 4 and stem[:3] in {"COM", "LPT"} and stem[3].isdigit()):
        raise ClothesModError(f"mod 名称是 Windows 保留设备名：{name}")


def validate_clothes_task(task: ClothesModTask) -> dict[str, Any]:
    """校验任务并返回解析后的路径与参数。"""
    mod_name = (task.mod_name or "").strip()
    _validate_mod_name(mod_name)

    output = _resolve_output_dir(task.output_dir)
    tmpl = template_dir().resolve()
    if output == tmpl or tmpl in output.parents or output in tmpl.parents:
        raise ClothesModError("输出目录不能与模板目录重叠")
    if output.exists():
        if not output.is_dir():
            raise ClothesModError(f"输出路径已存在且不是目录：{output}")
        if any(output.iterdir()):
            raise ClothesModError(f"输出目录非空，请选择空目录或新目录（避免覆盖已有文件）：{output}")
    if not tmpl.is_dir():
        raise ClothesModError(f"找不到衣物 mod 模板：{tmpl}")

    sb3u = _resolve_file(task.sb3u_exe, "SB3U 工具")
    base = sb3u.parent
    if not (base / "SB3Utility.dll").is_file() or not (base / "plugins" / "UnityPlugin.dll").is_file():
        raise ClothesModError(
            "SB3U 路径无效：请在设置中选择 SB3UtilityGUI 目录下的 SB3UtilityScript.exe"
            f"（同目录需有 SB3Utility.dll 与 plugins）。当前：{sb3u}"
        )
    if not sb3u_runner_path().is_file():
        raise ClothesModError(f"缺少 SB3U 运行脚本：{sb3u_runner_path()}")
    try:
        mod_type = int(task.mod_type)
    except (TypeError, ValueError) as exc:
        raise ClothesModError("服装类型必须为 240-247") from exc
    if mod_type not in core.CLOTHES_TYPES:
        raise ClothesModError("服装类型必须为 240-247")

    Image = _require_pillow()
    blend_text = normalize_input_path(task.blend_file)
    blend_path: Path | None = None
    blender_path: Path | None = None
    garment = ""
    preview: Path | None = None
    fbx: Path | None = None
    texture: Path | None = None
    textures: list[Path] = []

    if blend_text:
        garment = (task.garment_name or "").strip()
        if not garment:
            raise ClothesModError(
                "使用 Blender 工程自动提取时请填写衣物名称（.blend 中的网格对象名，例如 glove）"
            )
        try:
            blender_path = blend_extract.resolve_blender_exe(task.blender_exe or blender_skin.find_default_blender())
            blend_path = blend_extract.resolve_blend_file(blend_text)
        except blend_extract.BlendExtractError as exc:
            raise ClothesModError(str(exc)) from exc
        # Blender 模式下预览图可选：留空则提取后用贴图自动生成缩略图
        if normalize_input_path(task.preview_image):
            preview = _resolve_file(task.preview_image, "预览图")
            try:
                with Image.open(preview) as im:
                    im.verify()
            except Exception as exc:
                raise ClothesModError(f"预览图不是可读取的图片：{preview}（{exc}）") from exc
    else:
        preview = _resolve_file(task.preview_image, "预览图")
        fbx = _resolve_file(task.fbx_file, "FBX 文件")
        if fbx.suffix.lower() != ".fbx":
            raise ClothesModError(f"FBX 文件扩展名应为 .fbx：{fbx}")
        raw_textures: list[str] = []
        for item in (task.texture_files or []):
            raw_textures.extend(parse_texture_inputs(str(item)))
        if not raw_textures:
            raw_textures = parse_texture_inputs(task.texture_file)
        if not raw_textures:
            raise ClothesModError("请选择贴图文件")
        if len(raw_textures) > MAX_MATERIALS:
            raise ClothesModError(
                f"贴图数量为 {len(raw_textures)}，当前模块最多支持 {MAX_MATERIALS} 个材质/网格"
            )
        for index, raw in enumerate(raw_textures, 1):
            textures.append(_resolve_file(raw, f"贴图 {index}"))
        texture = textures[0]
        for label, path in (("预览图", preview), *[(f"贴图 {i}", p) for i, p in enumerate(textures, 1)]):
            try:
                with Image.open(path) as im:
                    im.verify()
            except Exception as exc:
                raise ClothesModError(f"{label}不是可读取的图片：{path}（{exc}）") from exc
    return {
        "mod_name": mod_name,
        "output": output,
        "preview": preview,
        "fbx": fbx,
        "texture": texture,
        "textures": textures,
        "sb3u_exe": sb3u,
        "mod_type": mod_type,
        "template": tmpl,
        "blend": blend_path,
        "blender_exe": blender_path,
        "garment": garment,
    }


def _require_pillow():
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover
        raise ClothesModError(f"缺少 Pillow 依赖：{exc}") from exc
    return Image


def _save_image_as_png(src: Path, dst: Path) -> tuple[int, int]:
    Image = _require_pillow()
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        with Image.open(src) as im:
            im.load()
            rgba = im.convert("RGBA")
            rgba.save(dst, format="PNG")
            return rgba.size
    except Exception as exc:
        raise ClothesModError(f"转换图片失败：{src}（{exc}）") from exc


def _save_texture_preview(src: Path, dst: Path, max_side: int = 512) -> None:
    """Blender 模式未提供预览图时，用提取的贴图生成缩略图作为 mod 预览。"""
    Image = _require_pillow()
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        with Image.open(src) as im:
            im.load()
            thumb = im.convert("RGBA")
            thumb.thumbnail((max_side, max_side), Image.LANCZOS)
            thumb.save(dst, format="PNG")
    except Exception as exc:
        raise ClothesModError(f"自动生成预览图失败：{src}（{exc}）") from exc


def _serialized_file(env):
    seen = []
    for top in env.files.values():
        inner = getattr(top, "files", None)
        if inner:
            for child in inner.values():
                if hasattr(child, "objects") and hasattr(child, "types") and child not in seen:
                    seen.append(child)
        elif hasattr(top, "objects") and hasattr(top, "types") and top not in seen:
            seen.append(top)
    if len(seen) != 1:
        raise ClothesModError(f"bundle 应仅包含 1 个序列化文件，实际 {len(seen)} 个")
    return seen[0]


def _monoscript_class(sf, mono_tt: dict[str, Any]) -> str:
    ref = (mono_tt.get("m_Script") or {}).get("m_PathID", 0)
    obj = sf.objects.get(ref)
    if obj is None:
        return ""
    try:
        return str(obj.read_typetree().get("m_ClassName", "") or "")
    except Exception:
        return ""


def _find_cmpclothes(sf) -> tuple[Any | None, dict[str, Any] | None]:
    found_obj = None
    found_tt = None
    for obj in list(sf.objects.values()):
        if obj.class_id != CLASS_MONOBEHAVIOUR:
            continue
        try:
            tt = obj.read_typetree()
        except Exception:
            continue
        if _monoscript_class(sf, tt) == CMPCLOTHES_CLASS:
            if found_obj is not None:
                raise ClothesModError("bundle 中存在多个 CmpClothes 组件")
            found_obj, found_tt = obj, tt
    return found_obj, found_tt


def _hierarchy(sf) -> dict[str, Any]:
    go_names: dict[int, str] = {}
    tr_go: dict[int, int] = {}
    tr_children: dict[int, list[int]] = {}
    go_transform: dict[int, int] = {}
    for obj in list(sf.objects.values()):
        if obj.class_id == CLASS_GAME_OBJECT:
            tt = obj.read_typetree()
            go_names[obj.path_id] = str(tt.get("m_Name", "") or "")
            for comp in tt.get("m_Component", []) or []:
                cid = (comp.get("component") or {}).get("m_PathID", 0)
                co = sf.objects.get(cid)
                if co is not None and co.class_id == CLASS_TRANSFORM:
                    go_transform[obj.path_id] = cid
        elif obj.class_id == CLASS_TRANSFORM:
            tt = obj.read_typetree()
            tr_go[obj.path_id] = (tt.get("m_GameObject") or {}).get("m_PathID", 0)
            tr_children[obj.path_id] = [(c or {}).get("m_PathID", 0) for c in (tt.get("m_Children") or [])]
    return {
        "go_names": go_names,
        "tr_go": tr_go,
        "tr_children": tr_children,
        "go_transform": go_transform,
    }


def _tr_name(h: dict[str, Any], tr_pid: int) -> str:
    return h["go_names"].get(h["tr_go"].get(tr_pid, 0), "")


def _child_tr(h: dict[str, Any], parent_tr: int, name: str) -> int | None:
    for cid in h["tr_children"].get(parent_tr, []):
        if _tr_name(h, cid) == name:
            return cid
    return None


def _component_objects(sf, go_pid: int) -> list[Any]:
    go = sf.objects.get(go_pid)
    if go is None:
        return []
    out = []
    for comp in go.read_typetree().get("m_Component", []) or []:
        cid = (comp.get("component") or {}).get("m_PathID", 0)
        co = sf.objects.get(cid)
        if co is not None:
            out.append(co)
    return out


def _b_renderer_slots(sf, h: dict[str, Any], root_tr: int) -> list[dict[str, Any]]:
    """按 B/1..B/5 顺序返回连续的网格槽位（每槽恰好一个 Renderer）。"""
    b_tr = _child_tr(h, root_tr, "B")
    if b_tr is None:
        raise ClothesModError("找不到 B 节点")
    slots: list[dict[str, Any]] = []
    for index in range(1, MAX_MATERIALS + 1):
        slot_tr = _child_tr(h, b_tr, str(index))
        renderers: list[Any] = []
        if slot_tr is not None:
            go_pid = h["tr_go"].get(slot_tr, 0)
            renderers = [o for o in _component_objects(sf, go_pid) if o.class_id in RENDERER_CLASS_IDS]
        if not renderers:
            continue
        if index != len(slots) + 1:
            raise ClothesModError(
                f"B/{index} 的网格槽位不连续：网格应依次放在 B/1..B/N（当前已有 {len(slots)} 个）"
            )
        if len(renderers) != 1:
            raise ClothesModError(f"B/{index}/ 下应有 1 个 MeshRenderer/SkinnedMeshRenderer，实际 {len(renderers)} 个")
        slots.append({"index": index, "frame": int(slot_tr), "renderer": renderers[0]})
    if not slots:
        raise ClothesModError("B/1..B/5 下均未找到网格 Renderer")
    return slots


def _save_env_bytes(env) -> bytes:
    data = env.file.save(packer="original")
    if isinstance(data, str):
        data = Path(data).read_bytes()
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ClothesModError("UnityPy 保存结果为空")
    return bytes(data)


def _write_bundle_bytes(bundle: Path, data: bytes) -> None:
    tmp = bundle.with_name(f".{bundle.stem}.tmp_{uuid.uuid4().hex[:8]}{bundle.suffix}")
    tmp.write_bytes(data)
    try:
        os.replace(tmp, bundle)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _prepare_for_sb3u(bundle: Path, mod_name: str, work_dir: Path) -> dict[str, Any]:
    """UnityPy：改名并临时摘下 CmpClothes，为 SB3U 保存让路。"""
    UnityPy, _Image = _require_unitypy()
    work_dir.mkdir(parents=True, exist_ok=True)
    env = UnityPy.load(str(bundle))
    sf = _serialized_file(env)
    mb_obj, mb_tt = _find_cmpclothes(sf)
    if mb_obj is None or mb_tt is None:
        raise ClothesModError("模板中未找到 CmpClothes MonoBehaviour")
    raw = mb_obj.get_raw_data()
    (work_dir / "cmpclothes.raw").write_bytes(raw)
    meta: dict[str, Any] = {
        "mod_name": mod_name,
        "path_id": int(mb_obj.path_id),
        "root_go": int((mb_tt.get("m_GameObject") or {}).get("m_PathID", 0)),
        "type_index": -1,
        "script_id": "",
    }
    st = mb_obj.serialized_type
    if st is not None:
        try:
            meta["type_index"] = sf.types.index(st)
        except ValueError:
            meta["type_index"] = -1
        sid = getattr(st, "script_id", None)
        if sid:
            meta["script_id"] = bytes(sid).hex()

    root_go = sf.objects.get(meta["root_go"])
    if root_go is None or root_go.class_id != CLASS_GAME_OBJECT:
        raise ClothesModError("CmpClothes 的 m_GameObject 不是有效的 GameObject")
    h = _hierarchy(sf)
    root_tr = h["go_transform"].get(root_go.path_id)
    if root_tr is None:
        raise ClothesModError("找不到模板根对象的 Transform")
    meta["root_transform"] = int(root_tr)

    # 从其它 GameObject 的组件表中移除对 CmpClothes 的引用（根对象随后与改名合并为一次保存，
    # 避免同一对象反复 save_typetree 时读到旧层级数据）。
    for obj in list(sf.objects.values()):
        if obj.class_id != CLASS_GAME_OBJECT or obj.path_id == root_go.path_id:
            continue
        tt = obj.read_typetree()
        comps = tt.get("m_Component", []) or []
        new_comps = [c for c in comps if (c.get("component") or {}).get("m_PathID", 0) != mb_obj.path_id]
        if len(new_comps) != len(comps):
            tt["m_Component"] = new_comps
            obj.save_typetree(tt)

    del sf.objects[mb_obj.path_id]

    # 记录 AIT cloth 材质的 pathID 以及它在 SB3U Cabinet.Components 中的索引
    # （UnityPy 保存时按 pathID 升序写入，SB3U 的组件索引与该顺序一致）。
    material_pids = []
    for obj in sf.objects.values():
        if obj.class_id == CLASS_MATERIAL:
            try:
                name = str(obj.read_typetree().get("m_Name", "") or "")
            except Exception:
                continue
            if name.strip().lower() == MATERIAL_NAME.lower():
                material_pids.append(obj.path_id)
    if len(material_pids) != 1:
        raise ClothesModError(f"模板中应有且仅有 1 个名为 {MATERIAL_NAME} 的材质，实际 {len(material_pids)} 个")
    meta["material_pid"] = int(material_pids[0])
    meta["material_component_index"] = int(sorted(sf.objects.keys()).index(material_pids[0]))

    ab_objs = [o for o in sf.objects.values() if o.class_id == CLASS_ASSETBUNDLE]
    if len(ab_objs) != 1:
        raise ClothesModError(f"bundle 中应有且仅有 1 个 AssetBundle 对象，实际 {len(ab_objs)} 个")
    root_tt = root_go.read_typetree()
    root_tt["m_Component"] = [
        c for c in (root_tt.get("m_Component", []) or [])
        if (c.get("component") or {}).get("m_PathID", 0) != meta["path_id"]
    ]
    root_tt["m_Name"] = mod_name
    root_go.save_typetree(root_tt)

    data = _save_env_bytes(env)
    del env
    gc.collect()
    _write_bundle_bytes(bundle, data)
    (work_dir / "cmpclothes.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def _sb3_quote(path: Path | str) -> str:
    s = str(path)
    if '"' in s or "\n" in s or "\r" in s:
        raise ClothesModError(f"路径中不能包含双引号或换行：{s}")
    return f'"{s}"'


def build_sb3u_script(
    bundle: Path,
    fbx_file: Path,
    texture_png: Path,
    material_component_index: int,
    texture_pngs: list[Path] | None = None,
) -> str:
    """按模板生成 SB3U 脚本（供 SB3Utility.ScriptMain 执行）。

    传入一个或多个贴图时，分别绑定到 B/1..B/N 的网格与 N 份 AIT cloth 材质。
    """
    textures = list(texture_pngs) if texture_pngs else [texture_png]
    if not 1 <= len(textures) <= MAX_MATERIALS:
        raise ClothesModError(f"网格/材质数量必须在 1-{MAX_MATERIALS} 之间，实际 {len(textures)} 个")
    if len(textures) == 1:
        lines = [
            "// Auto-generated by HS2 Mod Tool: no-extra-bone single-material clothes mod",
            f"unityParser0 = OpenUnity3d(path={_sb3_quote(bundle)})",
            "unityEditor0 = Unity3dEditor(parser=unityParser0)",
            "virtualAnimator0 = unityEditor0.OpenVirtualAnimator(componentIndex=1)",
            "animatorEditor0 = AnimatorEditor(parser=virtualAnimator0)",
            "// remember B/1 before merging the FBX hierarchy (avoid name collisions with bones)",
            "frameId = animatorEditor0.GetFrameId(\"1\")",
            f"fbx0 = ImportFbx(path={_sb3_quote(fbx_file)}, averageNormals=True, negateQuaternionFlips=True, forceTypeSampled=True)",
            "imported0 = ImportedEditor(fbx0)",
            "// ImportedFrame[0] must be the Armature root of the FBX hierarchy",
            "armature0 = imported0.Frames[0]",
            "unityEditor0.BeginTransfer()",
            "animatorEditor0.MergeFrame(srcFrame=armature0, destParentId=0)",
            "unityEditor0.EndTransfer()",
            "// single mesh -> B/1, bound to bones with the same names under the imported Armature",
            "meshId = animatorEditor0.ReplaceMeshRenderer(mesh=imported0.Meshes[0], frameId=frameId, merge=True, normals=\"Replace\", bones=\"Replace\", targetFullMesh=False)",
            "// 对齐蒙皮网格与 SkinnedMeshRenderer（修正 FBX 导入后的 BindPose 尺度/朝向，否则换装后不可见）",
            "animatorEditor0.AlignMeshWithSkinnedMeshRenderer(meshId=meshId)",
            "// template material 'AIT cloth' (Cabinet.Components is sorted by pathID)",
            f"animatorEditor0.AddMaterialToEditor(unityEditor0.Parser.Cabinet.Components[{int(material_component_index)}])",
            "animatorEditor0.SetSubMeshMaterial(meshId=meshId, subMeshId=0, material=0)",
            f"image0 = ImportTexture(path={_sb3_quote(textures[0])})",
            "animatorEditor0.AddTexture(image=image0)",
            f"animatorEditor0.SetMaterialTexture(id=0, index={MAIN_TEX_PROPERTY_INDEX}, editor=unityEditor0, texIndex=0)",
            "unityEditor0.SaveUnity3d(keepBackup=False, backupExtension=\".unit-y3d\", background=False, clearMainAsset=True, pathIDsMode=-1)",
            "",
        ]
        return "\n".join(lines)

    n = len(textures)
    lines = [
        f"// Auto-generated by HS2 Mod Tool: no-extra-bone multi-material clothes mod ({n} materials)",
        f"unityParser0 = OpenUnity3d(path={_sb3_quote(bundle)})",
        "unityEditor0 = Unity3dEditor(parser=unityParser0)",
        "virtualAnimator0 = unityEditor0.OpenVirtualAnimator(componentIndex=1)",
        "animatorEditor0 = AnimatorEditor(parser=virtualAnimator0)",
        "// remember B/1..B/N before merging the FBX hierarchy",
    ]
    for i in range(1, n + 1):
        lines.append(f'frameId{i} = animatorEditor0.GetFrameId("{i}")')
    lines.extend([
        f"fbx0 = ImportFbx(path={_sb3_quote(fbx_file)}, averageNormals=True, negateQuaternionFlips=True, forceTypeSampled=True)",
        "imported0 = ImportedEditor(fbx0)",
        "armature0 = imported0.Frames[0]",
        "unityEditor0.BeginTransfer()",
        "animatorEditor0.MergeFrame(srcFrame=armature0, destParentId=0)",
        "unityEditor0.EndTransfer()",
    ])
    for i in range(1, n + 1):
        lines.append(
            f'meshId{i} = animatorEditor0.ReplaceMeshRenderer(mesh=imported0.Meshes[{i - 1}], '
            f'frameId=frameId{i}, merge=True, normals="Replace", bones="Replace", targetFullMesh=False)'
        )
    for i in range(1, n + 1):
        lines.append(f"animatorEditor0.AlignMeshWithSkinnedMeshRenderer(meshId=meshId{i})")
    lines.append(
        f"animatorEditor0.AddMaterialToEditor(unityEditor0.Parser.Cabinet.Components[{int(material_component_index)}])"
    )
    for i in range(1, n):
        lines.append(f"mat{i} = animatorEditor0.CopyMaterial(0)")
        lines.append(f'animatorEditor0.SetMaterialName(id={i}, name="{MATERIAL_NAME}_{i}")')
    for i in range(1, n + 1):
        lines.append(f"animatorEditor0.SetSubMeshMaterial(meshId=meshId{i}, subMeshId=0, material={i - 1})")
    for i in range(1, n + 1):
        lines.append(f"image{i} = ImportTexture(path={_sb3_quote(textures[i - 1])})")
        lines.append(f"animatorEditor0.AddTexture(image=image{i})")
    for i in range(1, n + 1):
        lines.append(
            f"animatorEditor0.SetMaterialTexture(id={i - 1}, index={MAIN_TEX_PROPERTY_INDEX}, "
            f"editor=unityEditor0, texIndex={i - 1})"
        )
    lines.extend([
        "unityEditor0.SaveUnity3d(keepBackup=False, backupExtension=\".unit-y3d\", background=False, clearMainAsset=True, pathIDsMode=-1)",
        "",
    ])
    return "\n".join(lines)


def _decode_output(raw: bytes) -> str:
    for enc in ("utf-8", "mbcs"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def _run_sb3u(
    sb3u_exe: Path,
    script_path: Path,
    log: LogFn | None,
    lines: list[tuple[str, str]],
) -> str:
    shell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not shell:
        raise ClothesModError("找不到 Windows PowerShell（powershell.exe），SB3U 脚本需要它来加载工具插件")
    cmd = [
        shell,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(sb3u_runner_path()),
        "-ScriptPath",
        str(script_path),
        "-ExePath",
        str(sb3u_exe),
    ]
    started = time.time()
    _emit(log, lines, "info", f"执行 SB3U 脚本（{sb3u_exe.name}）...")
    popen_kwargs: dict[str, Any] = {}
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=SB3U_TIMEOUT, **popen_kwargs)
    except subprocess.TimeoutExpired as exc:
        raise ClothesModError(f"SB3U 执行超时（{SB3U_TIMEOUT} 秒）") from exc
    out = _decode_output(proc.stdout or b"").strip()
    err = _decode_output(proc.stderr or b"").strip()
    combined = "\n".join(part for part in (out, err) if part)
    elapsed = time.time() - started
    if proc.returncode != 0 or "SB3U ERROR" in combined or "SB3U OK" not in combined:
        tail = combined[-2500:] if combined else f"exit code {proc.returncode}"
        _emit(log, lines, "error", f"SB3U 执行失败（{elapsed:.1f}s）：{tail}")
        raise ClothesModError(f"SB3U 导入失败（{elapsed:.1f}s）：{tail}")
    for row in combined.splitlines():
        row = row.strip()
        if row:
            _emit(log, lines, "info", f"  SB3U: {row}")
    _emit(log, lines, "info", f"SB3U 导入并保存完成（{elapsed:.1f}s）")
    return combined


def probe_fbx_import(sb3u_exe: Path, fbx_file: Path, work_dir: Path, timeout: int = 180) -> dict[str, Any]:
    """只读探测 FBX：返回 SB3U ImportedEditor 的网格数、每网格子网格数与材质名列表。"""
    shell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not shell:
        raise ClothesModError("找不到 Windows PowerShell（powershell.exe），SB3U 探测需要它")
    helper = app_root() / "sb3u" / "probe_fbx.ps1"
    if not helper.is_file():
        raise ClothesModError(f"缺少 FBX 探测脚本：{helper}")
    work_dir.mkdir(parents=True, exist_ok=True)
    probe_script = work_dir / "fbx_probe.txt"
    probe_script.write_text(
        f"fbx0 = ImportFbx(path={_sb3_quote(fbx_file)}, averageNormals=True, "
        "negateQuaternionFlips=True, forceTypeSampled=True)\n"
        "imported0 = ImportedEditor(fbx0)\n",
        encoding="utf-8-sig",
    )
    cmd = [
        shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-File", str(helper), "-ScriptPath", str(probe_script), "-ExePath", str(sb3u_exe),
    ]
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise ClothesModError(f"SB3U 探测 FBX 超时（{timeout} 秒）") from exc
    out = _decode_output(proc.stdout or b"").strip()
    err = _decode_output(proc.stderr or b"").strip()
    payload = None
    for row in reversed(out.splitlines()):
        row = row.strip()
        if row.startswith("{"):
            try:
                payload = json.loads(row)
                break
            except Exception:
                continue
    if proc.returncode != 0 or payload is None:
        tail = (err or out or f"exit code {proc.returncode}")[-2000:]
        raise ClothesModError(f"SB3U 探测 FBX 失败：{tail}")
    meshes = payload.get("meshes") or []
    if not isinstance(meshes, list) or not meshes:
        raise ClothesModError("FBX 中未找到 ImportedMesh（需含至少一个网格）")
    return {
        "frames": int(payload.get("frames") or 0),
        "meshes": meshes,
        "materials": list(payload.get("materials") or []),
    }


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp932", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _line_lookup(rows: list[list[str]], key: str) -> tuple[int, list[str]]:
    """在 CSV 中按列名找到数据行（返回 (列索引, 数据行)）。"""
    for i, row in enumerate(rows):
        names = [c.strip().lower() for c in row]
        if key in names:
            for data in rows[i + 1:]:
                if any(c.strip() for c in data):
                    return names.index(key), data
            break
    raise ClothesModError(f"CSV 中未找到 {key} 列或数据行")


def _verify_text_files(stage: Path, mod_name: str, mod_type: int) -> None:
    manifest = stage / "manifest.xml"
    if not manifest.is_file():
        raise ClothesModError("缺少 manifest.xml")
    root = ElementTree.parse(manifest).getroot()
    for tag in ("guid", "name", "author"):
        if (root.findtext(tag) or "").strip() != mod_name:
            raise ClothesModError(f"manifest.xml 的 <{tag}> 未写入 mod 名")
    files = core.locate_files(stage)
    if len(files["csv"]) != 1:
        raise ClothesModError(f"应有 1 个 CSV，实际 {len(files['csv'])} 个")
    rows = list(csv.reader(io.StringIO(_read_text(files["csv"][0]))))
    if not rows or not rows[0] or rows[0][0].strip() != str(mod_type):
        raise ClothesModError(f"CSV 的 A1 服装分类不是 {mod_type}")
    checks = {"Name": mod_name, "MainData": mod_name, "ThumbTex": mod_name,
              "MainAB": f"chara/{mod_name}.unity3d"}
    for key, expected in checks.items():
        idx, data = _line_lookup(rows, key.lower())
        if idx >= len(data) or data[idx].strip() != expected:
            got = data[idx].strip() if idx < len(data) else ""
            raise ClothesModError(f"CSV 的 {key} 应为 {expected}，实际为 {got}")
    id_idx, data = _line_lookup(rows, "id")
    if id_idx >= len(data) or not data[id_idx].strip().isdigit():
        raise ClothesModError("CSV 的 ID 未写入数字")


def _verify_preview(stage: Path, mod_name: str) -> None:
    chara = stage / "abdata" / "chara"
    pngs = sorted(p.name for p in chara.glob("*.png"))
    if pngs != [f"{mod_name}.png"]:
        raise ClothesModError(f"abdata/chara 下的 PNG 应为且仅为 {mod_name}.png，实际为 {pngs}")


def _reattach_cmpclothes(bundle: Path, work_dir: Path, mod_name: str,
                         log: LogFn | None, lines: list[tuple[str, str]]) -> dict[str, Any]:
    """UnityPy：挂回 CmpClothes、设置 rendCheckVisible、恢复名称并保存。"""
    UnityPy, _Image = _require_unitypy()
    from UnityPy.enums import ClassIDType
    from UnityPy.files.ObjectReader import ObjectReader

    meta = json.loads((work_dir / "cmpclothes.json").read_text(encoding="utf-8"))
    raw = (work_dir / "cmpclothes.raw").read_bytes()

    # ---- pass 1: 挂回组件与名称 ----
    env = UnityPy.load(str(bundle))
    sf = _serialized_file(env)
    h = _hierarchy(sf)
    root_go_pid = int(meta["root_go"])
    root_tr = h["go_transform"].get(root_go_pid)
    if root_tr is None:
        raise ClothesModError("SB3U 保存后找不到根对象的 Transform")
    armature_tr = _child_tr(h, root_tr, "Armature")
    if armature_tr is None:
        raise ClothesModError("SB3U 保存后根对象下未找到 Armature：请确认 FBX 的 ImportedFrame 首项为 Armature")
    slots = _b_renderer_slots(sf, h, root_tr)
    renderers = [slot["renderer"] for slot in slots]

    type_obj = None
    for t in sf.types:
        if t.class_id != CLASS_MONOBEHAVIOUR:
            continue
        sid = getattr(t, "script_id", None)
        if meta.get("script_id") and sid and bytes(sid).hex() == meta["script_id"]:
            type_obj = t
            break
    if type_obj is None:
        idx = int(meta.get("type_index", -1))
        if 0 <= idx < len(sf.types) and sf.types[idx].class_id == CLASS_MONOBEHAVIOUR:
            type_obj = sf.types[idx]
    if type_obj is None:
        raise ClothesModError("SB3U 保存后 bundle 中找不到 CmpClothes 的类型定义（ScriptID/type index）")

    new_pid = max(sf.objects.keys()) + 1
    mbr = ObjectReader.__new__(ObjectReader)
    mbr.assets_file = sf
    mbr.reader = None
    mbr.path_id = new_pid
    mbr.type_id = sf.types.index(type_obj)
    mbr.serialized_type = type_obj
    mbr.class_id = CLASS_MONOBEHAVIOUR
    mbr.type = ClassIDType.MonoBehaviour
    mbr.byte_start = 0
    mbr.byte_size = len(raw)
    mbr.is_destroyed = None
    mbr.is_stripped = None
    mbr.data = raw
    sf.objects[new_pid] = mbr

    root_go = sf.objects[root_go_pid]
    root_tt = root_go.read_typetree()
    comps = root_tt.get("m_Component", []) or []
    if not any((c.get("component") or {}).get("m_PathID", 0) == new_pid for c in comps):
        comps.append({"component": {"m_FileID": 0, "m_PathID": new_pid}})
    root_tt["m_Component"] = comps
    root_tt["m_Name"] = mod_name
    root_go.save_typetree(root_tt)

    ab_pids = [pid for pid, o in sf.objects.items() if o.class_id == CLASS_ASSETBUNDLE]
    if len(ab_pids) != 1:
        raise ClothesModError(f"bundle 中应有且仅有 1 个 AssetBundle 对象，实际 {len(ab_pids)} 个")
    ab = sf.objects[ab_pids[0]]
    ab_tt = ab.read_typetree()
    # 挂回 MB 后必须同步更新 AssetBundle 的预加载表：SB3U 在摘掉 CmpClothes 后保存时
    # 已把它和 MonoScript 从 m_PreloadTable 中移除。若不补回，Unity 加载 prefab 时
    # 读不到该组件与脚本（日志：referenced script (Unknown) is missing，衣物不显示）。
    pre_objs = list(ab_tt.get("m_PreloadTable", []) or [])
    pre_pids = [int((x or {}).get("m_PathID", 0) or 0) for x in pre_objs]
    need_preload = [int(new_pid)]
    for st in (getattr(sf, "script_types", None) or []):
        if int(getattr(st, "local_serialized_file_index", 0) or 0) != 0:
            continue
        sid = int(getattr(st, "local_identifier_in_file", 0) or 0)
        if sid in sf.objects and sid not in need_preload:
            need_preload.append(sid)
    for pid in need_preload:
        if pid not in pre_pids:
            pre_objs.append({"m_FileID": 0, "m_PathID": pid})
            pre_pids.append(pid)
    ab_tt["m_PreloadTable"] = pre_objs
    # 主 GameObject 的容器 preload 范围需覆盖新追加到表尾的 MB / MonoScript
    new_container = []
    for pair in (ab_tt.get("m_Container", []) or []):
        key, val = pair[0], pair[1]
        ap = int(((val or {}).get("asset") or {}).get("m_PathID", 0) or 0)
        if ap == root_go_pid:
            idx = int((val or {}).get("preloadIndex", 0) or 0)
            cover = len(pre_objs) - idx
            if cover > int((val or {}).get("preloadSize", 0) or 0):
                val["preloadSize"] = cover
        new_container.append([key, val])
    ab_tt["m_Container"] = new_container
    # AssetBundle 内部 m_Name 保持模板原值（正常显示的同款 mod 也是模板值，例如
    # "list/characustom/09.unity3d"）；mod 名由 .unity3d 文件名、根 prefab 与 CSV 承担。
    ab.save_typetree(ab_tt)

    data = _save_env_bytes(env)
    del env
    gc.collect()
    _write_bundle_bytes(bundle, data)

    # ---- pass 2: 写 rendCheckVisible（重新加载后按类型树写字段） ----
    env = UnityPy.load(str(bundle))
    sf = _serialized_file(env)
    mb_obj, mb_tt = _find_cmpclothes(sf)
    if mb_obj is None or mb_tt is None:
        raise ClothesModError("挂回后未能找到 CmpClothes 组件")
    mb_tt["rendCheckVisible"] = [{"m_FileID": 0, "m_PathID": int(r.path_id)} for r in renderers]
    # 正常显示的 mod 中 rendNormal01 为空数组；模板里的 [空引用,空引用,空引用] 会让 CmpClothes
    # 遍历时碰到 null 渲染器，导致换装后不显示，故这里清空。
    mb_tt["rendNormal01"] = []
    mb_tt["m_GameObject"] = {"m_FileID": 0, "m_PathID": root_go_pid}
    mb_obj.save_typetree(mb_tt)
    data = _save_env_bytes(env)
    del env
    gc.collect()
    _write_bundle_bytes(bundle, data)
    return {
        "mb_path_id": int(mb_obj.path_id),
        "renderer_pid": int(renderers[0].path_id),
        "renderer_pids": [int(r.path_id) for r in renderers],
        "renderer_type": str(renderers[0].type.name),
        "renderer_count": len(renderers),
        "root_go": root_go_pid,
    }


def _verify_bundle(bundle: Path, mod_name: str) -> dict[str, Any]:
    """回读校验：1-5 个网格/材质/贴图与 B/1..B/N、rendCheckVisible 一一对应。"""
    UnityPy, _Image = _require_unitypy()
    env = UnityPy.load(str(bundle))
    try:
        sf = _serialized_file(env)
        counts: dict[str, int] = {}
        for obj in sf.objects.values():
            counts[obj.type.name] = counts.get(obj.type.name, 0) + 1

        ab_objs = [o for o in sf.objects.values() if o.class_id == CLASS_ASSETBUNDLE]
        if len(ab_objs) != 1:
            raise ClothesModError("AssetBundle 对象数量异常")
        ab_tt = ab_objs[0].read_typetree()
        ab_name = str(ab_tt.get("m_Name", ""))

        h = _hierarchy(sf)
        root_candidates = [pid for pid in h["go_transform"] if h["go_names"].get(pid) == mod_name]
        if len(root_candidates) != 1:
            # 兼容：取 CmpClothes 所在的 GameObject 作为根
            mb_obj, _tt = _find_cmpclothes(sf)
            if mb_obj is None:
                raise ClothesModError("找不到 CmpClothes 组件")
            root_candidates = [(_tt.get("m_GameObject") or {}).get("m_PathID", 0)]
        root_go_pid = int(root_candidates[0])
        root_tr = h["go_transform"].get(root_go_pid)
        if root_tr is None:
            raise ClothesModError("找不到根对象的 Transform")
        root_name = h["go_names"].get(root_go_pid, "")
        root_children = sorted(_tr_name(h, c) for c in h["tr_children"].get(root_tr, []))
        armature_tr = _child_tr(h, root_tr, "Armature")
        if armature_tr is None or not h["tr_children"].get(armature_tr):
            raise ClothesModError("根对象下缺少带骨骼的 Armature 层级")

        slots = _b_renderer_slots(sf, h, root_tr)
        n = len(slots)
        renderers: list[dict[str, Any]] = []
        meshes: list[dict[str, Any]] = []
        materials: list[dict[str, Any]] = []
        textures: list[dict[str, Any]] = []
        seen_mesh: set[int] = set()
        seen_mat: set[int] = set()
        seen_tex: set[int] = set()
        for slot in slots:
            idx = int(slot["index"])
            renderer = slot["renderer"]
            if renderer.class_id != SKINNED_MESH_RENDERER:
                raise ClothesModError(f"B/{idx}/ 的 Renderer 应为 SkinnedMeshRenderer（无额外骨骼衣物）")
            rtt = renderer.read_typetree()
            mesh_pid = int((rtt.get("m_Mesh") or {}).get("m_PathID", 0) or 0)
            mesh_obj = sf.objects.get(mesh_pid)
            if mesh_obj is None or mesh_obj.class_id != CLASS_MESH:
                raise ClothesModError(f"B/{idx}/ 的 Renderer 没有有效 Mesh")
            if mesh_pid in seen_mesh:
                raise ClothesModError(f"多个网格槽位引用了同一个 Mesh（B/{idx}）")
            seen_mesh.add(mesh_pid)
            mtt = mesh_obj.read_typetree()
            vertex_count = int(((mtt.get("m_VertexData") or {}).get("m_VertexCount")) or 0)
            if vertex_count <= 0:
                raise ClothesModError(f"B/{idx}/ 的 Mesh 顶点数为 0")
            submesh_count = len(mtt.get("m_SubMeshes", []) or [])
            if submesh_count != 1:
                raise ClothesModError(
                    f"B/{idx}/ 的 Mesh 应含 1 个子网格（一个网格只对应一个材质），实际 {submesh_count} 个"
                )
            mesh_name = str(mtt.get("m_Name", "") or "")

            mats = rtt.get("m_Materials", []) or []
            if len(mats) != 1:
                raise ClothesModError(f"B/{idx}/ 的网格应只挂 1 个材质，实际 {len(mats)} 个")
            mat_pid = int((mats[0] or {}).get("m_PathID", 0) or 0)
            mat_obj = sf.objects.get(mat_pid)
            if mat_obj is None or mat_obj.class_id != CLASS_MATERIAL:
                raise ClothesModError(f"B/{idx}/ 的 Renderer 材质引用无效")
            if mat_pid in seen_mat:
                raise ClothesModError(f"多个网格槽位引用了同一个材质（B/{idx}）：每个网格应使用独立的 AIT cloth 材质")
            seen_mat.add(mat_pid)
            mat_tt = mat_obj.read_typetree()
            mat_name = str(mat_tt.get("m_Name", "") or "")
            if not mat_name.strip().lower().startswith(MATERIAL_NAME.lower()):
                raise ClothesModError(f"B/{idx}/ 的网格材质应为 {MATERIAL_NAME} 或其复制材质，实际为 {mat_name}")

            main_tex_pid = 0
            for pair in mat_tt.get("m_SavedProperties", {}).get("m_TexEnvs", []) or []:
                if pair and str(pair[0]).lower() == "_maintex":
                    main_tex_pid = int((pair[1].get("m_Texture") or {}).get("m_PathID", 0) or 0)
                    break
            tex_obj = sf.objects.get(main_tex_pid)
            if tex_obj is None or tex_obj.class_id != CLASS_TEXTURE2D:
                raise ClothesModError(f"B/{idx}/ 的 {mat_name} 材质 mainTex(_MainTex) 未指向导入的贴图")
            if main_tex_pid in seen_tex:
                raise ClothesModError(f"多个材质引用了同一个 Texture2D（B/{idx}）：每个材质应有各自导入的贴图")
            seen_tex.add(main_tex_pid)
            ttt = tex_obj.read_typetree()
            tex_name = str(ttt.get("m_Name", "") or "")
            tex_w = int(ttt.get("m_Width", 0) or 0)
            tex_h = int(ttt.get("m_Height", 0) or 0)
            expected_tex_name = f"{mod_name}_tex" if n == 1 else f"{mod_name}_tex{idx}"
            if tex_name != expected_tex_name:
                raise ClothesModError(
                    f"B/{idx}/ 导入贴图名称应为 {expected_tex_name}，实际为 {tex_name}"
                )
            if tex_w <= 0 or tex_h <= 0:
                raise ClothesModError(f"B/{idx}/ 导入贴图尺寸无效")

            bones = rtt.get("m_Bones", []) or []
            root_bone_pid = int((rtt.get("m_RootBone") or {}).get("m_PathID", 0) or 0)
            if not bones:
                raise ClothesModError(f"B/{idx}/ 未生成带骨骼的 SkinnedMeshRenderer（请检查 FBX 权重与 Armature 骨骼名）")
            if root_bone_pid != armature_tr:
                raise ClothesModError(f"B/{idx}/ SkinnedMeshRenderer 的 RootBone 不是导入的 Armature")
            bindposes = mtt.get("m_BindPose", []) or []
            if not bindposes or len(bindposes) != len(bones):
                raise ClothesModError(
                    f"B/{idx}/ BindPose 数量异常：{len(bindposes)}（骨骼 {len(bones)}）"
                )

            renderers.append({
                "slot": idx,
                "path_id": int(renderer.path_id),
                "type": str(renderer.type.name),
                "bones": len(bones),
                "root_bone": root_bone_pid,
            })
            meshes.append({
                "slot": idx,
                "path_id": mesh_pid,
                "name": mesh_name,
                "vertices": vertex_count,
                "submeshes": submesh_count,
            })
            materials.append({"slot": idx, "path_id": mat_pid, "name": mat_name})
            textures.append({
                "slot": idx, "path_id": main_tex_pid, "name": tex_name,
                "width": tex_w, "height": tex_h,
            })

        if counts.get("SkinnedMeshRenderer", 0) != n or counts.get("Mesh", 0) != n:
            raise ClothesModError(f"网格/Renderer 数量异常：应为 {n} 套，实际 {counts}")
        if counts.get("MeshRenderer", 0):
            raise ClothesModError("bundle 中不应包含非蒙皮 MeshRenderer")
        if counts.get("Material", 0) != n or counts.get("Texture2D", 0) != n:
            raise ClothesModError(f"材质/贴图数量异常：应为 {n} 套，实际 {counts}")

        mb_obj, mb_tt = _find_cmpclothes(sf)
        if mb_obj is None or mb_tt is None:
            raise ClothesModError("找不到 CmpClothes 组件")
        rcv = mb_tt.get("rendCheckVisible", []) or []
        rcv_pids = [int((r or {}).get("m_PathID", 0) or 0) for r in rcv]
        expected_rcv = [int(r["path_id"]) for r in renderers]
        if rcv_pids != expected_rcv:
            raise ClothesModError(
                f"rendCheckVisible 应与 B/1..B/{n} 的 Renderer 一一对应："
                f"期望 {expected_rcv}，实际 {rcv_pids}"
            )
        if (mb_tt.get("m_GameObject") or {}).get("m_PathID", 0) != root_go_pid:
            raise ClothesModError("CmpClothes 未挂在根 GameObject 上")
        if mb_tt.get("rendNormal01"):
            raise ClothesModError("rendNormal01 应为空数组（空引用占位会导致服装不显示）")

        # AssetBundle 预加载表与容器校验：MB / MonoScript 必须在主 GameObject 的预加载范围内，
        # 且容器不能出现同名条目（否则 LoadAsset 可能取到贴图而非 prefab）。
        pre_pids = [int((x or {}).get("m_PathID", 0) or 0)
                    for x in (ab_tt.get("m_PreloadTable", []) or [])]
        if int(mb_obj.path_id) not in pre_pids:
            raise ClothesModError("AssetBundle 预加载表未包含 CmpClothes：游戏会报脚本缺失且衣物不显示")
        mb_pre_index = pre_pids.index(int(mb_obj.path_id))
        container = [(p[0], p[1]) for p in (ab_tt.get("m_Container", []) or [])]
        container_keys = [str(k) for k, _v in container]
        if len(container_keys) != len(set(container_keys)):
            dups = sorted({k for k in container_keys if container_keys.count(k) > 1})
            raise ClothesModError(f"AssetBundle 容器存在同名条目（会与主 prefab 冲突）：{dups}")
        main_entries = [v for _k, v in container
                        if int(((v or {}).get("asset") or {}).get("m_PathID", 0) or 0) == root_go_pid]
        if not main_entries:
            raise ClothesModError("AssetBundle 容器未引用根 GameObject")
        if not any(
            int(v.get("preloadIndex", 0) or 0) <= mb_pre_index
            < int(v.get("preloadIndex", 0) or 0) + int(v.get("preloadSize", 0) or 0)
            for v in main_entries
        ):
            raise ClothesModError("AssetBundle 根对象的预加载范围未覆盖 CmpClothes")
        script_pids = []
        for st in (getattr(sf, "script_types", None) or []):
            if int(getattr(st, "local_serialized_file_index", 0) or 0) != 0:
                continue
            pid = int(getattr(st, "local_identifier_in_file", 0) or 0)
            if pid in sf.objects:
                script_pids.append(pid)
        missing_scripts = [pid for pid in script_pids if pid not in pre_pids]
        if missing_scripts:
            raise ClothesModError(f"AssetBundle 预加载表缺少 MonoScript（脚本缺失）：{missing_scripts}")

        if not ab_name:
            raise ClothesModError("AssetBundle 的 m_Name 为空")
        if root_name != mod_name:
            raise ClothesModError(f"根 GameObject 名称应为 {mod_name}，实际为 {root_name}")

        return {
            "assetbundle_name": ab_name,
            "root_name": root_name,
            "root_children": root_children,
            "armature_frame": int(armature_tr),
            "armature_bones_rooted": int(h["tr_go"].get(armature_tr, 0)),
            # 兼容单材质调用方：renderer/mesh/material/texture 为首个槽位（单材质即唯一槽位）
            "renderer": renderers[0],
            "mesh": meshes[0],
            "material": materials[0],
            "texture": textures[0],
            "renderers": renderers,
            "meshes": meshes,
            "materials": materials,
            "textures": textures,
            "mesh_count": n,
            "material_count": n,
            "texture_count": n,
            "cmpclothes": {"path_id": int(mb_obj.path_id),
                           "rendCheckVisible": rcv_pids,
                           "rendNormal01": [(r or {}).get("m_PathID", 0)
                                            for r in (mb_tt.get("rendNormal01", []) or [])]},
            "counts": counts,
            "container_keys": container_keys,
            "preload_count": len(pre_pids),
            "preload_has_cmpclothes": True,
            "preload_has_scripts": True,
        }
    finally:
        del env
        gc.collect()

def _build_zipmod(stage: Path, mod_name: str) -> tuple[Path, list[str]]:
    zip_path = stage / f"{mod_name}.zipmod"
    if zip_path.exists():
        zip_path.unlink()
    manifest = stage / "manifest.xml"
    if not manifest.is_file():
        raise ClothesModError("打包失败：缺少 manifest.xml")
    files: list[tuple[Path, str]] = [(manifest, "manifest.xml")]
    abdata = stage / "abdata"
    if not abdata.is_dir():
        raise ClothesModError("打包失败：缺少 abdata 目录")
    for path in sorted(p for p in abdata.rglob("*") if p.is_file()):
        rel = path.relative_to(stage).as_posix()
        if rel.endswith(_ZIP_PATH_NOISE):
            continue
        files.append((path, rel))
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for path, arc in files:
            zf.write(path, arc)
    # 回读校验：仅存储、仅 manifest.xml 与 abdata/
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        if any(i.compress_type != zipfile.ZIP_STORED for i in infos):
            raise ClothesModError("zipmod 校验失败：存在非 STORED 条目")
        if set(names) != {arc for _, arc in files}:
            raise ClothesModError("zipmod 校验失败：条目列表不一致")
        if not all(n == "manifest.xml" or n.startswith("abdata/") for n in names):
            raise ClothesModError("zipmod 校验失败：只应包含 manifest.xml 与 abdata/")
    return zip_path, names


def _remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def generate_clothes_mod(task: ClothesModTask, log: LogFn | None = None) -> ClothesModResult:
    """生成无额外骨骼多材质衣物 mod（最多 5 个材质，兼容单材质）；失败时不改动已存在的输出目录。"""
    lines: list[tuple[str, str]] = []
    result = ClothesModResult(ok=False, lines=lines)

    def emit(level: str, message: str) -> None:
        _emit(log, lines, level, message)

    stage: Path | None = None
    output: Path | None = None
    try:
        cfg = validate_clothes_task(task)
        mod_name = cfg["mod_name"]
        output = cfg["output"]
        output.parent.mkdir(parents=True, exist_ok=True)
        stage = output.parent / f".{output.name}.clothes_stage_{uuid.uuid4().hex[:10]}"
        while stage.exists():
            stage = output.parent / f".{output.name}.clothes_stage_{uuid.uuid4().hex[:10]}"

        emit("info", f"开始生成无额外骨骼多材质衣物 mod（最多 {MAX_MATERIALS} 个材质）：{mod_name}")
        emit("info", f"输出目录：{output}")
        emit("info", "步骤 1/6：复制模板到暂存目录")
        shutil.copytree(cfg["template"], stage)
        files = core.locate_files(stage)
        if not files["manifest"] or len(files["unity3d"]) != 1 or len(files["csv"]) != 1:
            raise ClothesModError(
                f"模板文件不符合预期：manifest {len(files['manifest'])}、csv {len(files['csv'])}、"
                f"unity3d {len(files['unity3d'])}（应各 1 个）"
            )

        emit("info", "步骤 2/6：复用模板填写模块（manifest/CSV/服装分类/.unity3d 重命名）")
        fill = core.process_task(
            core.ModTask(
                template_type=core.TemplateType.CLOTHES.value,
                mod_name=mod_name,
                mod_address=str(stage),
                mod_type=int(cfg["mod_type"]),
            ),
            log=log,
        )
        if not fill.ok:
            raise ClothesModError(fill.error or "模板填写失败")

        bundle = stage / "abdata" / "chara" / f"{mod_name}.unity3d"
        if not bundle.is_file():
            raise ClothesModError(f"填写模板后找不到 .unity3d：{bundle}")

        # 删除示例 PNG；预览图在提取/确定贴图源之后再写入
        chara_dir = stage / "abdata" / "chara"
        for stale in chara_dir.glob("*.png"):
            stale.unlink()
        preview_dst = chara_dir / f"{mod_name}.png"

        work = stage / ".work"
        work.mkdir(parents=True, exist_ok=True)
        blend_report: dict[str, Any] | None = None
        if cfg.get("blend") is not None:
            emit("info", "步骤 2.5/6：Blender 后台从 .blend 提取衣物 FBX 与基础颜色贴图")
            emit("info", f"  Blender 工程：{cfg['blend']}；衣物名称：{cfg['garment']}")
            try:
                blend_report = blend_extract.extract_garment_fbx_texture(
                    str(cfg["blender_exe"]), str(cfg["blend"]), cfg["garment"],
                    work / "blender", log=log, lines=lines,
                )
            except blend_extract.BlendExtractError as exc:
                raise ClothesModError(f"Blender 提取失败：{exc}") from exc
            fbx_path = Path(blend_report["fbx_file"])
            texture_inputs = [
                Path(item["texture_file"])
                for item in (blend_report.get("textures") or [])
                if item.get("texture_file")
            ]
            if not texture_inputs:
                texture_inputs = [Path(blend_report["texture_file"])]
            extracted_meshes = blend_report.get("meshes") or []
            mesh_count = len(extracted_meshes) or len(texture_inputs)
            if len(texture_inputs) != mesh_count:
                raise ClothesModError(
                    f"Blender 提取结果不一致：{mesh_count} 个网格、{len(texture_inputs)} 张贴图"
                )
            if mesh_count > MAX_MATERIALS:
                raise ClothesModError(f"衣物材质/网格数量 {mesh_count} 超过最多 {MAX_MATERIALS} 个")
            emit("info", f"  使用提取的 FBX：{fbx_path.name}（{fbx_path.stat().st_size} 字节）；"
                         f"{mesh_count} 个单材质网格、{len(texture_inputs)} 张贴图")
            for item in (blend_report.get("textures") or []):
                emit("info", f"    材质 {item.get('material')} → {Path(item['texture_file']).name} "
                             f"（{item.get('texture_method')}，{item.get('texture_name')}）")
        else:
            fbx_path = cfg["fbx"]
            texture_inputs = list(cfg["textures"])
            probe = probe_fbx_import(cfg["sb3u_exe"], fbx_path, work / "probe")
            mesh_count = len(probe["meshes"])
            if mesh_count > MAX_MATERIALS:
                raise ClothesModError(
                    f"FBX 含 {mesh_count} 个 ImportedMesh，当前模块最多支持 {MAX_MATERIALS} 个材质/网格"
                )
            for mesh_info in probe["meshes"]:
                if int(mesh_info.get("submeshes") or 0) != 1:
                    raise ClothesModError(
                        f"FBX 的 ImportedMesh {mesh_info.get('name')!r} 含 "
                        f"{mesh_info.get('submeshes')} 个子网格；每个 ImportedMesh 须只使用 1 个材质，"
                        "请先在 Blender 中按材质拆分再导出"
                    )
            if len(texture_inputs) == 1:
                texture_inputs = texture_inputs * mesh_count
            elif len(texture_inputs) != mesh_count:
                raise ClothesModError(
                    f"FBX 有 {mesh_count} 个单材质网格，但提供了 {len(texture_inputs)} 张贴图；"
                    "请按 ImportedMesh 顺序为每个网格提供一张贴图（或只提供 1 张供所有网格复用）"
                )
            emit("info", f"  FBX 导入探测：{mesh_count} 个单材质网格；按顺序对应 {len(texture_inputs)} 张贴图")

        # 预览图：用户提供则转换；Blender 模式下留空则用提取的贴图生成缩略预览
        if cfg.get("preview") is not None:
            _save_image_as_png(cfg["preview"], preview_dst)
        else:
            _save_texture_preview(texture_inputs[0], preview_dst, max_side=512)

        # 贴图资源名不能与主 GameObject 同名，否则 AssetBundle 容器会出现同名条目
        tex_pngs: list[Path] = []
        tex_sizes: list[tuple[int, int]] = []
        for index, texture_input in enumerate(texture_inputs, 1):
            tex_png = work / (f"{mod_name}_tex.png" if len(texture_inputs) == 1 else f"{mod_name}_tex{index}.png")
            tex_sizes.append(_save_image_as_png(texture_input, tex_png))
            tex_pngs.append(tex_png)

        emit("info", "步骤 3/6：UnityPy 暂存 CmpClothes 供 SB3U 导入（SB3U 无法解析该模板脚本）")
        meta = _prepare_for_sb3u(bundle, mod_name, work)
        emit("info", f"  根 GameObject 名称 -> {mod_name}；AssetBundle 内部名保持模板值；"
                     f"AIT cloth 在 SB3U 组件表中的索引 = {meta['material_component_index']}")

        emit("info", f"步骤 4/6：生成并执行 SB3U 脚本（Armature 骨骼、{len(tex_pngs)} 个网格 -> B/1..B/{len(tex_pngs)}、"
                     "对应数量的 AIT cloth 材质与 mainTex）")
        if len(tex_pngs) == 1:
            script_text = build_sb3u_script(bundle, fbx_path, tex_pngs[0], int(meta["material_component_index"]))
        else:
            script_text = build_sb3u_script(
                bundle, fbx_path, tex_pngs[0], int(meta["material_component_index"]), texture_pngs=tex_pngs
            )
        script_path = work / "sb3u_script.txt"
        script_path.write_text(script_text, encoding="utf-8-sig")
        emit("info", "生成的 SB3U 脚本：\n" + script_text.rstrip())
        _run_sb3u(cfg["sb3u_exe"], script_path, log, lines)
        if not bundle.is_file() or bundle.stat().st_size <= 0:
            raise ClothesModError("SB3U 执行后 .unity3d 不存在或为空")

        emit("info", "步骤 5/6：UnityPy 挂回 CmpClothes，设置 rendCheckVisible，恢复名称并回读校验")
        _reattach_cmpclothes(bundle, work, mod_name, log, lines)
        report = _verify_bundle(bundle, mod_name)
        if report["mesh_count"] != len(texture_inputs):
            raise ClothesModError(
                f"导入网格数与贴图数不一致：包内 {report['mesh_count']} 个网格，准备贴图 {len(texture_inputs)} 张"
            )
        for index, (entry, expected_size) in enumerate(zip(report["textures"], tex_sizes), 1):
            actual_size = (entry["width"], entry["height"])
            if actual_size != expected_size:
                raise ClothesModError(
                    f"B/{index} 导入贴图尺寸不一致：期望 {expected_size[0]}x{expected_size[1]}，"
                    f"实际 {actual_size[0]}x{actual_size[1]}"
                )
        _verify_text_files(stage, mod_name, int(cfg["mod_type"]))
        _verify_preview(stage, mod_name)
        emit("ok", f"  回读校验通过：AB/根名称、Armature、B/1..B/{report['mesh_count']} 蒙皮网格、"
                   f"{report['material_count']} 份 AIT cloth 材质与各自 mainTex、rendCheckVisible "
                   f"{report['material_count']} 个引用均正确")
        # 中间脚本/暂存组件不进入最终输出目录
        shutil.rmtree(work, ignore_errors=True)

        emit("info", "步骤 6/6：打包 zipmod（ZIP_STORED 仅存储）")
        zip_src, zip_names = _build_zipmod(stage, mod_name)

        # 移入最终输出目录（仅当输出目录为空或不存在；此前已校验）
        if output.exists():
            if any(output.iterdir()):
                raise ClothesModError(f"输出目录在生成期间被写入，已中止：{output}")
            output.rmdir()
        os.replace(stage, output)
        stage = None
        zip_path = output / zip_src.name
        final_bundle = output / "abdata" / "chara" / f"{mod_name}.unity3d"

        report["bundle"] = str(final_bundle)
        report["zipmod"] = str(zip_path)
        report["zip_entries"] = zip_names
        report["sb3u_script"] = script_text
        report["template_meta"] = meta
        report["fbx_input"] = str(fbx_path)
        report["texture_inputs"] = [str(p) for p in texture_inputs]
        if blend_report is not None:
            report["blender_extract"] = blend_report
        report["preview"] = str(output / "abdata" / "chara" / f"{mod_name}.png")
        result.ok = True
        result.zipmod_path = str(zip_path)
        result.bundle_path = str(final_bundle)
        result.report = report
        emit("ok", f"完成：{zip_path}")
        return result
    except ClothesModError as exc:
        result.error = str(exc)
        emit("error", f"失败：{exc}")
    except Exception as exc:  # noqa: BLE001 - 对界面给出完整可读错误
        result.error = f"{type(exc).__name__}: {exc}"
        emit("error", f"失败：{result.error}")
    finally:
        gc.collect()
        if stage is not None and stage.exists():
            _remove_tree(stage)
    return result

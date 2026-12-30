"""QWebChannel 橋接層：把 HTML/JS 前端的呼叫轉發到既有 Python 後端。

後端模組全部保持不變；本檔只負責：
- 以 @Slot 暴露同步查詢（常數、設定、檔案對話框、預覽、只讀探測）
- 以 QThread 執行長任務，透過 logReady / taskFinished 訊號即時回傳日誌與結果
- 把後端的 Task/Result dataclass 與 JSON 互相轉換
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QFileDialog

import app_settings
import blend_extract
import blender_skin
import blender_weight
import clothes_mod
import core
import style
import texture_repack
from heel_bones import SLOTS

LogFn = Callable[[str, str], None]


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _result_json(result: Any, **extra: Any) -> str:
    """把後端 Result dataclass 轉成前端可讀的 JSON。"""
    fields = {
        "ok": bool(getattr(result, "ok", False)),
        "error": getattr(result, "error", None),
        "lines": getattr(result, "lines", []) or [],
        "report": getattr(result, "report", None),
    }
    for name in ("output_file", "backup_file", "zipmod_path", "bundle_path",
                 "mod_id", "changed_files", "manifest_fields", "angles_deg"):
        if hasattr(result, name):
            fields[name] = getattr(result, name)
    fields.update(extra)
    return _dumps(fields)


class _Worker(QObject):
    """在背景執行緒執行單一後端呼叫，並把日誌/結果以訊號送回主執行緒。"""

    logReady = Signal(str, str)
    finished = Signal(str, str)  # request_id, result_json

    def __init__(self, request_id: str, fn: Callable[[LogFn], Any]) -> None:
        super().__init__()
        self._id = request_id
        self._fn = fn

    @Slot()
    def run(self) -> None:
        def log(level: str, message: str) -> None:
            self.logReady.emit(level, message)

        try:
            payload = self._fn(log)
            if isinstance(payload, str):
                result = payload
            else:
                result = _dumps({"ok": True, **(payload or {})})
        except Exception as exc:  # noqa: BLE001 - 統一轉成前端可顯示的錯誤
            result = _dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        self.finished.emit(self._id, result)


class Bridge(QObject):
    """註冊到 QWebChannel 的 ``window.bridge`` 物件。"""

    logReady = Signal(str, str)      # level, message
    taskFinished = Signal(str, str)  # request_id, result_json

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._threads: dict[str, QThread] = {}
        self._workers: dict[str, _Worker] = {}

    # ------------------------------------------------------------ 同步查詢
    @Slot(result=str)
    def constants(self) -> str:
        return _dumps({
            "templateLabels": core.TEMPLATE_LABELS,
            "templateTypes": [t.value for t in core.TemplateType],
            "clothesTypes": core.CLOTHES_TYPES,
            "boneSlots": list(SLOTS),
            "defaultModType": clothes_mod.DEFAULT_MOD_TYPE,
            "minMipmap": texture_repack.MIN_MIPMAP_COUNT,
            "maxMipmap": texture_repack.MAX_MIPMAP_COUNT,
            "defaultMipmap": texture_repack.DEFAULT_MIPMAP_COUNT,
            "columnKeys": ["ID", "Name", "MainData", "ThumbTex", "MainAB", "heelID"],
            "fontParts": {k: {"label": v[0], "default": v[1], "min": v[2], "max": v[3]}
                          for k, v in style.FONT_PARTS.items()},
        })

    @Slot(result=str)
    def defaultBlender(self) -> str:
        return blender_skin.find_default_blender()

    @Slot(result=str)
    def defaultSb3u(self) -> str:
        return clothes_mod.find_default_sb3u() or ""

    @Slot(result=str)
    def generateModId(self) -> str:
        return str(core.generate_mod_id())

    @Slot(str, result=str)
    def getSetting(self, key: str) -> str:
        if key == "sb3u":
            return app_settings.get_sb3u_path()
        if key == "fontSizes":
            return _dumps(style.load_font_sizes())
        return ""

    @Slot(str, str, result=str)
    def setSetting(self, key: str, value: str) -> str:
        if key == "sb3u":
            app_settings.set_sb3u_path(value)
            return _dumps({"ok": True})
        if key == "fontSizes":
            try:
                sizes = json.loads(value)
            except json.JSONDecodeError:
                return _dumps({"ok": False, "error": "字號設定格式錯誤"})
            style.apply_font_sizes(sizes)
            return _dumps({"ok": True})
        return _dumps({"ok": False, "error": f"未知設定：{key}"})

    @Slot(str, str, str, result=str)
    def browseFile(self, title: str, file_filter: str, start: str) -> str:
        path, _ = QFileDialog.getOpenFileName(None, title, start, file_filter)
        return path or ""

    @Slot(str, str, str, result=str)
    def browseSave(self, title: str, file_filter: str, start: str) -> str:
        path, _ = QFileDialog.getSaveFileName(None, title, start, file_filter)
        return path or ""

    @Slot(str, str, result=str)
    def browseDir(self, title: str, start: str) -> str:
        return QFileDialog.getExistingDirectory(None, title, start) or ""

    @Slot(str, result=str)
    def previewTemplate(self, address: str) -> str:
        path = Path(address.strip()) if address.strip() else None
        if path is None or not path.is_dir():
            return _dumps({"ok": False, "error": "模板地址不是有效目录"})
        try:
            files = core.locate_files(path)
            lines = [
                f"manifest: {[p.name for p in files['manifest']] or '未找到'}",
                f"csv: {[str(p.relative_to(path)) for p in files['csv']] or '未找到'}",
                f"unity3d: {[str(p.relative_to(path)) for p in files['unity3d']] or '未找到'}",
            ]
            if files["xml"]:
                lines.append(f"xml: {[str(p.relative_to(path)) for p in files['xml']]}")
            if files["csv"]:
                text, _ = core.read_text_keep_encoding(files["csv"][0])
                lines.append("CSV 前 5 行：")
                lines.extend(text.splitlines()[:5])
            return _dumps({"ok": True, "preview": "\n".join(lines)})
        except Exception as exc:  # noqa: BLE001
            return _dumps({"ok": False, "error": str(exc)})

    @Slot(str, str, result=str)
    def createSample(self, parent: str, template_type: str) -> str:
        try:
            folder = core.create_sample_template(parent, template_type)
            return _dumps({"ok": True, "folder": str(folder)})
        except Exception as exc:  # noqa: BLE001
            return _dumps({"ok": False, "error": str(exc)})

    # ------------------------------------------------------------ 背景任務
    @Slot(str, str)
    def runTask(self, request_id: str, payload_json: str) -> None:
        """payload = {"kind": "...", "data": {...}}，結果以 taskFinished 訊號回傳。"""
        try:
            payload = json.loads(payload_json)
            kind = payload["kind"]
            data = payload.get("data") or {}
        except Exception as exc:  # noqa: BLE001
            self.taskFinished.emit(request_id, _dumps({"ok": False, "error": f"請求格式錯誤：{exc}"}))
            return

        fn = self._dispatch(kind, data)
        worker = _Worker(request_id, fn)
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.logReady.connect(self._relay_log)
        worker.finished.connect(self._on_finished)
        worker.finished.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(lambda rid=request_id: self._cleanup(rid))
        self._threads[request_id] = thread
        self._workers[request_id] = worker
        thread.start()

    @Slot(str, str)
    def _relay_log(self, level: str, message: str) -> None:
        self.logReady.emit(level, message)

    @Slot(str, str)
    def _on_finished(self, request_id: str, result: str) -> None:
        self.taskFinished.emit(request_id, result)

    def _cleanup(self, request_id: str) -> None:
        thread = self._threads.pop(request_id, None)
        self._workers.pop(request_id, None)
        if thread is not None:
            thread.deleteLater()

    def _dispatch(self, kind: str, data: dict) -> Callable[[LogFn], Any]:
        if kind == "template":
            def run(log: LogFn) -> str:
                task = core.ModTask(
                    template_type=data.get("template_type", "heels"),
                    mod_name=data.get("mod_name", ""),
                    mod_address=data.get("mod_address", ""),
                    mod_type=data.get("mod_type"),
                    heel_id=data.get("heel_id"),
                    foot01=data.get("foot01"),
                    foot02=data.get("foot02"),
                    toes01=data.get("toes01"),
                    backup=bool(data.get("backup", False)),
                    csv_column_overrides=data.get("csv_column_overrides") or {},
                )
                return _result_json(core.process_task(task, log=log))
            return run

        if kind == "skin":
            def run(log: LogFn) -> str:
                task = blender_skin.SkinTransferTask(
                    blender_exe=data.get("blender_exe", ""),
                    blend_file=data.get("blend_file", ""),
                    targets=blender_skin.parse_target_names(data.get("targets", "")),
                    armature=data.get("armature", "Armature"),
                    body=data.get("body", "o_body_cf_0"),
                    output_file=data.get("output_file") or None,
                    max_influences=int(data.get("max_influences", 4)),
                    backup=bool(data.get("backup", True)),
                    timeout_seconds=int(data.get("timeout_seconds", 600)),
                )
                blender_skin.validate_skin_task(task)
                return _result_json(blender_skin.process_skin_task(task, log=log))
            return run

        if kind == "weightAnalyze":
            def run(log: LogFn) -> Any:
                task = self._weight_task(data)
                blender_weight.validate_weight_task(task)
                return blender_weight.analyze_weight(task, log=log)
            return run

        if kind == "weight":
            def run(log: LogFn) -> str:
                task = self._weight_task(data)
                blender_weight.validate_weight_task(task)
                return _result_json(blender_weight.process_weight_task(task, log=log))
            return run

        if kind == "inspectBundle":
            def run(log: LogFn) -> Any:
                return texture_repack.inspect_bundle(data.get("bundle", ""), log=log)
            return run

        if kind == "texture":
            def run(log: LogFn) -> str:
                task = texture_repack.TextureTask(
                    src_bundle=data.get("src_bundle", ""),
                    src_png=data.get("src_png", ""),
                    output_file=data.get("output_file") or None,
                    texture=data.get("texture", ""),
                    mipmap_count=int(data.get("mipmap_count", texture_repack.DEFAULT_MIPMAP_COUNT)),
                    backup=bool(data.get("backup", True)),
                )
                texture_repack.validate_texture_task(task)
                return _result_json(texture_repack.process_texture_task(task, log=log))
            return run

        if kind == "scanGarments":
            def run(log: LogFn) -> Any:
                return blend_extract.scan_garments(
                    data.get("blend_file", ""),
                    data.get("blender_exe", ""),
                    log=log,
                )
            return run

        if kind == "clothes":
            def run(log: LogFn) -> str:
                task = clothes_mod.ClothesModTask(
                    mod_name=data.get("mod_name", ""),
                    output_dir=data.get("output_dir", ""),
                    preview_image=data.get("preview_image", ""),
                    fbx_file=data.get("fbx_file", ""),
                    texture_file=data.get("texture_file", ""),
                    sb3u_exe=data.get("sb3u_exe", ""),
                    mod_type=int(data.get("mod_type", clothes_mod.DEFAULT_MOD_TYPE)),
                    blend_file=data.get("blend_file", ""),
                    garment_name=data.get("garment_name", ""),
                    blender_exe=data.get("blender_exe", ""),
                    texture_files=list(data.get("texture_files") or []),
                )
                clothes_mod.validate_clothes_task(task)
                return _result_json(clothes_mod.generate_clothes_mod(task, log=log))
            return run

        raise ValueError(f"未知任務類型：{kind}")

    @staticmethod
    def _weight_task(data: dict) -> blender_weight.WeightTask:
        return blender_weight.WeightTask(
            blender_exe=data.get("blender_exe", ""),
            blend_file=data.get("blend_file", ""),
            armature=data.get("armature", ""),
            body=data.get("body", "o_body_cf_0"),
            normal_models=blender_weight.parse_target_names(data.get("normal_models", "")),
            heel_model=data.get("heel_model") or None,
            output_file=data.get("output_file") or None,
            backup=bool(data.get("backup", True)),
            heel_bones=data.get("heel_bones") or {},
            max_influences=int(data.get("max_influences", 4)),
            angle_tolerance_deg=float(data.get("angle_tolerance_deg", 0.05)),
            timeout_seconds=int(data.get("timeout_seconds", 600)),
        )

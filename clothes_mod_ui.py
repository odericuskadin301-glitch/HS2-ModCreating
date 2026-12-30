"""无额外骨骼多材质衣物 mod 生成功能页（最多 5 个材质）与 SB3U 工具地址设置对话框。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import app_settings
import blend_extract
import blender_skin
import clothes_mod
import core
from style import append_log


def _validate_sb3u_path(path: str) -> str:
    """校验 SB3U 可执行文件路径；返回空串表示有效，否则返回原因。"""
    text = clothes_mod.normalize_input_path(path)
    if not text:
        return "请选择 SB3UtilityScript.exe（或 SB3UtilityGUI.exe 同目录下的脚本版工具）"
    try:
        exe = clothes_mod.resolve_input_file(text, "SB3U 工具")
    except clothes_mod.ClothesModError as exc:
        return str(exc)
    base = exe.parent
    if not (base / "SB3Utility.dll").is_file() or not (base / "plugins" / "UnityPlugin.dll").is_file():
        return "该位置缺少 SB3Utility.dll 或 plugins/UnityPlugin.dll，请选择 SB3UtilityGUI 发行包中的工具"
    return ""


class Sb3uSettingsDialog(QDialog):
    """设置 SB3U 工具地址（持久化到 QSettings）。"""

    def __init__(self, parent: QWidget | None = None, current: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("SB3U 工具地址设置")
        self.resize(760, 240)
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("选择 SB3UtilityScript.exe（与 SB3Utility.dll、plugins 目录同级）")
        initial = current.strip() or app_settings.get_sb3u_path() or clothes_mod.find_default_sb3u()
        self.path_edit.setText(initial)
        row = QHBoxLayout()
        row.addWidget(self.path_edit, 1)
        browse = QPushButton("浏览...")
        browse.clicked.connect(self._browse)
        row.addWidget(browse)
        auto = QPushButton("自动查找")
        auto.clicked.connect(self._auto)
        row.addWidget(auto)
        form.addRow("SB3U 工具：", row)

        hint = QLabel(
            "选择 SB3U 发行包里的 SB3UtilityScript.exe。生成模块会按模板生成 SB3U 脚本，"
            "通过该工具目录下的 SB3Utility.dll（ScriptMain + 插件）执行脚本并对 .unity3d 进行导入与保存。"
        )
        hint.setObjectName("hintText")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #6c7c93;")
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("保存设置")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse(self) -> None:
        normalized = clothes_mod.normalize_input_path(self.path_edit.text())
        start = str(Path(normalized).parent) if normalized else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 SB3UtilityScript.exe", start,
            "SB3U 工具 (SB3UtilityScript.exe SB3UtilityGUI.exe);;可执行文件 (*.exe);;所有文件 (*)",
        )
        if path:
            self.path_edit.setText(path)

    def _auto(self) -> None:
        found = clothes_mod.find_default_sb3u()
        if found:
            self.path_edit.setText(found)
        else:
            QMessageBox.information(self, "自动查找", "未在常见位置找到 SB3UtilityScript.exe，请手动选择。")

    def _accept(self) -> None:
        path = clothes_mod.normalize_input_path(self.path_edit.text())
        error = _validate_sb3u_path(path)
        if error:
            QMessageBox.warning(self, "路径无效", error)
            return
        app_settings.set_sb3u_path(path)
        self.accept()


class ClothesModPage(QWidget):
    """无额外骨骼多材质衣物 mod 生成页（最多 5 个材质）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build_ui()
        self.refresh_sb3u_label()

    # ------------------------------------------------------------------ UI
    def _path_row(self, edit: QLineEdit, button_text: str, slot) -> QWidget:
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(edit, 1)
        button = QPushButton(button_text)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return widget

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 12)
        root.setSpacing(10)

        title = QLabel("无额外骨骼多材质衣物 Mod 生成（最多 5 个材质）")
        title.setObjectName("pageTitle")
        title.setStyleSheet("font-weight: 700; color: #1d4f9c; padding: 2px 0;")
        root.addWidget(title)
        intro = QLabel(
            "一键生成无额外骨骼的多材质衣物 mod（最多 5 个材质，兼容单材质）：复制「衣服mod模板」并填写 manifest/CSV → "
            "写入预览图 → UnityPy + SB3U 导入 FBX 的 Armature 骨骼与 1-5 个单材质网格，依次放到 B/1、B/2… → "
            "复制 AIT cloth 并为每个网格绑定各自贴图的 mainTex → 设置 CmpClothes.rendCheckVisible 数组与全部网格对应 → "
            "校验并打包为仅存储的 .zipmod。也可以选择「从 Blender 工程自动提取」：输入 .blend 与衣物名称，"
            "由 Blender 后台按实际使用的 1-5 个材质拆分网格、导出 FBX 与各材质贴图后继续同一流程。"
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #53657d;")
        root.addWidget(intro)

        box = QGroupBox("生成参数")
        form = QFormLayout(box)
        form.setSpacing(8)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如：MyClothes01（同时用于 .unity3d、预览图、zipmod 与 CSV/manifest）")
        form.addRow("mod 名称：", self.name_edit)

        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("选择一个空目录；成功后包含 abdata、manifest.xml 与 mod名.zipmod")
        form.addRow("输出目录：", self._path_row(self.output_edit, "浏览...", self.browse_output))

        self.source_combo = QComboBox()
        self.source_combo.addItem("直接指定 FBX 与贴图", "direct")
        self.source_combo.addItem("从 Blender 工程自动提取（.blend + 衣物名称）", "blend")
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        form.addRow("来源方式：", self.source_combo)

        # ---------------- 直接指定 FBX / 贴图 ----------------
        self.direct_page = QWidget()
        direct_form = QFormLayout(self.direct_page)
        direct_form.setContentsMargins(0, 0, 0, 0)
        direct_form.setSpacing(8)
        self.fbx_edit = QLineEdit()
        self.fbx_edit.setPlaceholderText("FBX 文件（ImportedFrame 首项须为 Armature；每个 ImportedMesh 须为单材质，最多 5 个网格）")
        direct_form.addRow("FBX 文件：", self._path_row(self.fbx_edit, "浏览...", self.browse_fbx))
        self.texture_edit = QLineEdit()
        self.texture_edit.setPlaceholderText("贴图路径（最多 5 张，按 FBX 的 ImportedMesh 顺序用 ; 分隔；只填 1 张时由所有网格复用）")
        direct_form.addRow("贴图：", self._path_row(self.texture_edit, "浏览...", self.browse_texture))

        # ---------------- Blender 工程自动提取 ----------------
        self.blend_page = QWidget()
        blend_form = QFormLayout(self.blend_page)
        blend_form.setContentsMargins(0, 0, 0, 0)
        blend_form.setSpacing(8)
        self.blend_edit = QLineEdit()
        self.blend_edit.setPlaceholderText("选择 .blend 工程（只读打开，不保存原工程）")
        blend_form.addRow("Blender 工程：", self._path_row(self.blend_edit, "浏览...", self.browse_blend))

        garment_row = QWidget()
        garment_layout = QHBoxLayout(garment_row)
        garment_layout.setContentsMargins(0, 0, 0, 0)
        self.garment_combo = QComboBox()
        self.garment_combo.setEditable(True)
        self.garment_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.garment_combo.setMinimumContentsLength(24)
        self.garment_combo.lineEdit().setPlaceholderText("衣物网格对象名，如 glove（也可写唯一片段）")
        self.garment_combo.setToolTip("对应 .blend 中的网格对象名；可点「扫描候选」列出并选择，也可手工输入。")
        garment_layout.addWidget(self.garment_combo, 1)
        self.scan_btn = QPushButton("扫描候选")
        self.scan_btn.clicked.connect(self.scan_garments)
        garment_layout.addWidget(self.scan_btn)
        blend_form.addRow("衣物名称：", garment_row)

        self.blender_edit = QLineEdit(blender_skin.find_default_blender())
        self.blender_edit.setPlaceholderText("blender.exe（用于后台读取 .blend 并导出 FBX/贴图）")
        blend_form.addRow("Blender 程序：", self._path_row(self.blender_edit, "浏览...", self.browse_blender))
        blend_tip = QLabel(
            "按衣物名称找到网格对象 → 统计实际使用的 1-5 个材质（超过 5 个会提示）→ 在内存中按材质拆成多个单材质网格，"
            "导出这些网格 + 其 Armature 的 FBX，并复制每个材质的基础颜色贴图"
            "（如 MMD Base Tex / Principled Base Color 贴图）；原 .blend 只读打开。"
        )
        blend_tip.setObjectName("hintText")
        blend_tip.setWordWrap(True)
        blend_tip.setStyleSheet("color: #6c7c93;")
        blend_form.addRow(blend_tip)

        self.source_stack = QStackedWidget()
        self.source_stack.addWidget(self.direct_page)
        self.source_stack.addWidget(self.blend_page)
        form.addRow("衣物来源：", self.source_stack)

        self.preview_edit = QLineEdit()
        self.preview_edit.setPlaceholderText("预览图（PNG/JPG 等，自动转为 PNG）→ 输出目录/abdata/chara/mod名.png；Blender 模式留空则自动用第一张提取贴图生成缩略图")
        form.addRow("预览图：", self._path_row(self.preview_edit, "浏览...", self.browse_preview))

        self.type_combo = QComboBox()
        for code, label in core.CLOTHES_TYPES.items():
            self.type_combo.addItem(f"{label}（{code}）", code)
        self.type_combo.setCurrentIndex(self.type_combo.findData(clothes_mod.DEFAULT_MOD_TYPE))
        form.addRow("服装类型(A1)：", self.type_combo)

        sb3u_row = QWidget()
        sb3u_layout = QHBoxLayout(sb3u_row)
        sb3u_layout.setContentsMargins(0, 0, 0, 0)
        self.sb3u_label = QLabel()
        self.sb3u_label.setWordWrap(False)
        self.sb3u_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.sb3u_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.sb3u_label.setStyleSheet("color: #42546d;")
        sb3u_layout.addWidget(self.sb3u_label, 1)
        settings_btn = QPushButton("设置...")
        settings_btn.clicked.connect(self.open_sb3u_settings)
        sb3u_layout.addWidget(settings_btn)
        form.addRow("SB3U 工具：", sb3u_row)

        tip = QLabel(
            "说明：输出目录需为空；生成过程先在输出目录同级的暂存目录完成，全部校验通过后才整体移入并生成 "
            "mod名.zipmod（zip 仅包含 manifest.xml 与 abdata/，ZIP_STORED 仅存储）。"
            "从 Blender 工程模式：按衣物名称自动按材质拆分并提取 FBX 与贴图，支持 1-5 个实际使用的材质，"
            "预览图留空时自动用第一张提取贴图生成缩略图。"
            "直接指定 FBX 模式：多网格 FBX 请按 ImportedMesh 顺序提供贴图（; 分隔）；单张贴图会复用到所有网格。"
            "所有地址输入兼容 D:/xxx/yyy、D:\\xxx\\yyy、引号和相对路径。"
            "SB3U 工具地址可在上方「设置...」或菜单中修改并记住；模板仅在复制件上修改，原模板保持不变。"
        )
        tip.setObjectName("hintText")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #6c7c93;")
        form.addRow(tip)
        root.addWidget(box)

        actions = QHBoxLayout()
        self.run_btn = QPushButton("生成衣物 mod")
        self.run_btn.setObjectName("primary")
        self.run_btn.setMinimumWidth(180)
        self.run_btn.clicked.connect(self.run_generation)
        actions.addWidget(self.run_btn)
        reset_btn = QPushButton("重置")
        reset_btn.clicked.connect(self.reset_form)
        actions.addWidget(reset_btn)
        actions.addStretch(1)
        root.addLayout(actions)

        log_box = QGroupBox("运行日志")
        log_layout = QVBoxLayout(log_box)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(3000)
        self.log_view.setStyleSheet("QPlainTextEdit { font-family: Consolas, 'Microsoft YaHei UI'; }")
        log_layout.addWidget(self.log_view)
        root.addWidget(log_box, 1)
        self._on_source_changed()

    # ------------------------------------------------------------- browsing
    def browse_output(self) -> None:
        start = self.output_edit.text().strip() or str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "选择输出目录（空目录或新目录）", start)
        if path:
            self.output_edit.setText(path)

    def _browse_file(self, edit: QLineEdit, title: str, file_filter: str) -> None:
        start = str(Path(edit.text().strip()).parent) if edit.text().strip() else str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self, title, start, file_filter)
        if path:
            edit.setText(path)

    def browse_preview(self) -> None:
        self._browse_file(self.preview_edit, "选择预览图", "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.tga);;所有文件 (*)")

    def browse_fbx(self) -> None:
        self._browse_file(self.fbx_edit, "选择 FBX 文件", "FBX 模型 (*.fbx);;所有文件 (*)")

    def browse_texture(self) -> None:
        self._browse_file(self.texture_edit, "选择贴图", "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.tga);;所有文件 (*)")

    def browse_blend(self) -> None:
        self._browse_file(self.blend_edit, "选择 Blender 工程", "Blender 工程 (*.blend);;所有文件 (*)")

    def browse_blender(self) -> None:
        self._browse_file(self.blender_edit, "选择 blender.exe", "Blender (blender.exe);;可执行文件 (*.exe);;所有文件 (*)")

    def _on_source_changed(self, *_args) -> None:
        if hasattr(self, "source_stack"):
            self.source_stack.setCurrentIndex(0 if self.source_combo.currentData() == "direct" else 1)

    def selected_garment_name(self) -> str:
        """可编辑下拉框：选中候选时取对象名（data），手工输入时取输入文本。"""
        idx = self.garment_combo.currentIndex()
        text = self.garment_combo.currentText().strip()
        if idx >= 0 and text == self.garment_combo.itemText(idx):
            data = self.garment_combo.itemData(idx)
            if data:
                return str(data)
        return text

    def scan_garments(self) -> None:
        blend = self.blend_edit.text().strip()
        if not blend:
            QMessageBox.information(self, "提示", "请先选择 .blend 工程。")
            return
        current = self.selected_garment_name()
        self.scan_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            report = blend_extract.scan_garments(
                blend, self.blender_edit.text().strip(), log=self.append_log
            )
        except blend_extract.BlendExtractError as exc:
            self.append_log("error", f"扫描失败：{exc}")
            QMessageBox.critical(self, "扫描失败", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.scan_btn.setEnabled(True)
        candidates = report.get("candidates") or []
        self.garment_combo.blockSignals(True)
        self.garment_combo.clear()
        for cand in candidates:
            mats = "、".join(cand.get("materials_used") or []) or "无材质"
            label = (
                f"{cand['name']}  [{cand.get('armature')} · {cand.get('vertices')} 顶点 · {mats}]"
            )
            self.garment_combo.addItem(label, cand["name"])
            idx = self.garment_combo.count() - 1
            tip = (
                f"{cand['name']}：{cand.get('vertices')} 顶点 / {cand.get('polygons')} 面；"
                f"骨架 {cand.get('armature')}（{cand.get('armature_bones')} 骨）；"
                f"实际使用材质 {mats}（共 {len(cand.get('materials_used') or [])} 个）"
            )
            self.garment_combo.setItemData(idx, tip, Qt.ToolTipRole)
        self.garment_combo.setCurrentIndex(-1)
        self.garment_combo.setEditText(current)
        if not current and candidates:
            self.garment_combo.setCurrentIndex(0)
        self.garment_combo.blockSignals(False)
        self.append_log(
            "ok", f"扫描到 {len(candidates)} 个带骨架的网格对象，可在「衣物名称」下拉选择或手工输入。"
        )

    # -------------------------------------------------------------- settings
    def current_sb3u_path(self) -> str:
        """设置中保存的地址优先；未保存时回退到常见位置自动检测（仅显示/使用，不自动保存）。"""
        return app_settings.get_sb3u_path() or clothes_mod.find_default_sb3u()

    def refresh_sb3u_label(self) -> None:
        saved = app_settings.get_sb3u_path()
        effective = self.current_sb3u_path()
        if saved:
            self.sb3u_label.setText(saved)
            self.sb3u_label.setToolTip(saved)
        elif effective:
            self.sb3u_label.setText(f"未保存设置，自动检测到：{effective}")
            self.sb3u_label.setToolTip(effective)
        else:
            self.sb3u_label.setText("未设置（点击右侧「设置...」选择 SB3UtilityScript.exe）")
            self.sb3u_label.setToolTip("")

    def open_sb3u_settings(self) -> None:
        dialog = Sb3uSettingsDialog(self, current=self.current_sb3u_path())
        if dialog.exec() == QDialog.Accepted:
            self.refresh_sb3u_label()
            self.append_log("ok", f"SB3U 工具地址已保存：{app_settings.get_sb3u_path()}")

    # -------------------------------------------------------------------- run
    def _build_task(self) -> clothes_mod.ClothesModTask | None:
        sb3u = self.current_sb3u_path()
        mode = self.source_combo.currentData()
        blend_mode = mode == "blend"
        task = clothes_mod.ClothesModTask(
            mod_name=self.name_edit.text().strip(),
            output_dir=self.output_edit.text().strip(),
            preview_image=self.preview_edit.text().strip(),
            fbx_file="" if blend_mode else self.fbx_edit.text().strip(),
            texture_file="" if blend_mode else self.texture_edit.text().strip(),
            sb3u_exe=sb3u,
            mod_type=int(self.type_combo.currentData()),
            blend_file=self.blend_edit.text().strip() if blend_mode else "",
            garment_name=self.selected_garment_name() if blend_mode else "",
            blender_exe=self.blender_edit.text().strip() if blend_mode else "",
        )
        try:
            if not sb3u:
                raise clothes_mod.ClothesModError("尚未设置 SB3U 工具地址：请点击「设置...」选择 SB3UtilityScript.exe")
            clothes_mod.validate_clothes_task(task)
        except clothes_mod.ClothesModError as exc:
            QMessageBox.warning(self, "输入有误", str(exc))
            if not sb3u:
                self.open_sb3u_settings()
            return None
        return task

    def reset_form(self) -> None:
        for edit in (self.name_edit, self.output_edit, self.preview_edit, self.fbx_edit, self.texture_edit):
            edit.clear()
        self.blend_edit.clear()
        self.garment_combo.clear()
        self.garment_combo.setEditText("")
        self.source_combo.setCurrentIndex(0)
        self.type_combo.setCurrentIndex(self.type_combo.findData(clothes_mod.DEFAULT_MOD_TYPE))

    def append_log(self, level: str, message: str) -> None:
        append_log(self.log_view, level, message)
        QApplication.processEvents()

    def clear_log(self) -> None:
        self.log_view.clear()

    def run_generation(self) -> None:
        task = self._build_task()
        if task is None:
            return
        self.run_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = clothes_mod.generate_clothes_mod(task, log=self.append_log)
        finally:
            QApplication.restoreOverrideCursor()
            self.run_btn.setEnabled(True)
        if result.ok:
            report = result.report or {}
            renderers = report.get("renderers") or [report.get("renderer", {})]
            meshes = report.get("meshes") or [report.get("mesh", {})]
            materials = report.get("materials") or [report.get("material", {})]
            textures = report.get("textures") or [report.get("texture", {})]
            be = report.get("blender_extract") or {}
            extract_line = ""
            if be:
                extract_line = (
                    f"Blender 提取：{be.get('object')}（{be.get('material_count', len(textures))} 个材质："
                    f"{'、'.join(be.get('materials') or [str(be.get('material') or '')])}）\n"
                )
            slot_lines = []
            for index in range(len(renderers)):
                renderer = renderers[index]
                mesh = meshes[index] if index < len(meshes) else {}
                material = materials[index] if index < len(materials) else {}
                tex = textures[index] if index < len(textures) else {}
                slot_lines.append(
                    f"B/{index + 1}：{mesh.get('name')}（{mesh.get('vertices')} 顶点，"
                    f"{mesh.get('submeshes')} 子网格）｜{material.get('name')}｜"
                    f"贴图 {tex.get('name')} {tex.get('width')}x{tex.get('height')}｜骨骼 {renderer.get('bones')} 根"
                )
            QMessageBox.information(
                self, "生成完成",
                f"衣物 mod 已生成并通过回读校验。\n\n"
                f"zipmod：{result.zipmod_path}\n"
                f"{extract_line}"
                f"AssetBundle 内部名：{report.get('assetbundle_name')}（根 prefab / 文件名使用 mod 名）\n"
                f"网格/材质/贴图数量：{report.get('mesh_count', len(renderers))} / "
                f"{report.get('material_count', len(materials))} / {report.get('texture_count', len(textures))}\n"
                + "\n".join(slot_lines)
                + f"\nrendCheckVisible 已指向：{report.get('cmpclothes', {}).get('rendCheckVisible')}",
            )
        else:
            QMessageBox.critical(self, "生成失败", result.error or "未知错误")

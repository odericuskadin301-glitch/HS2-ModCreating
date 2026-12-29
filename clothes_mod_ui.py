"""无额外骨骼单材质衣物 mod 生成功能页与 SB3U 工具地址设置对话框。"""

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
    QVBoxLayout,
    QWidget,
)

import app_settings
import clothes_mod
import core
from style import append_log


def _validate_sb3u_path(path: str) -> str:
    """校验 SB3U 可执行文件路径；返回空串表示有效，否则返回原因。"""
    text = (path or "").strip().strip('"')
    if not text:
        return "请选择 SB3UtilityScript.exe（或 SB3UtilityGUI.exe 同目录下的脚本版工具）"
    exe = Path(text).expanduser()
    if not exe.is_file():
        return f"文件不存在：{exe}"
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
        start = str(Path(self.path_edit.text().strip()).parent) if self.path_edit.text().strip() else ""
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
        path = self.path_edit.text().strip()
        error = _validate_sb3u_path(path)
        if error:
            QMessageBox.warning(self, "路径无效", error)
            return
        app_settings.set_sb3u_path(path)
        self.accept()


class ClothesModPage(QWidget):
    """无额外骨骼单材质衣物 mod 生成页。"""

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

        title = QLabel("无额外骨骼单材质衣物 Mod 生成")
        title.setObjectName("pageTitle")
        title.setStyleSheet("font-weight: 700; color: #1d4f9c; padding: 2px 0;")
        root.addWidget(title)
        intro = QLabel(
            "一键生成无额外骨骼、单材质的衣物 mod：复制「衣服mod模板」并填写 manifest/CSV → 写入预览图 → "
            "UnityPy + SB3U 导入 FBX 的 Armature 骨骼与单个网格到 B/1/ → 替换 AIT cloth 的 mainTex → "
            "设置 CmpClothes.rendCheckVisible → 校验并打包为仅存储的 .zipmod。"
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

        self.preview_edit = QLineEdit()
        self.preview_edit.setPlaceholderText("预览图（PNG/JPG 等，自动转为 PNG）→ 输出目录/abdata/chara/mod名.png")
        form.addRow("预览图：", self._path_row(self.preview_edit, "浏览...", self.browse_preview))

        self.fbx_edit = QLineEdit()
        self.fbx_edit.setPlaceholderText("FBX 文件（ImportedFrame 首项须为 Armature；ImportedMesh 仅 1 个网格/单材质）")
        form.addRow("FBX 文件：", self._path_row(self.fbx_edit, "浏览...", self.browse_fbx))

        self.texture_edit = QLineEdit()
        self.texture_edit.setPlaceholderText("贴图（PNG/JPG 等，写入 AIT cloth 材质的 mainTex）")
        form.addRow("贴图：", self._path_row(self.texture_edit, "浏览...", self.browse_texture))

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
        task = clothes_mod.ClothesModTask(
            mod_name=self.name_edit.text().strip(),
            output_dir=self.output_edit.text().strip(),
            preview_image=self.preview_edit.text().strip(),
            fbx_file=self.fbx_edit.text().strip(),
            texture_file=self.texture_edit.text().strip(),
            sb3u_exe=sb3u,
            mod_type=int(self.type_combo.currentData()),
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
            renderer = report.get("renderer", {})
            mesh = report.get("mesh", {})
            tex = report.get("texture", {})
            QMessageBox.information(
                self, "生成完成",
                f"衣物 mod 已生成并通过回读校验。\n\n"
                f"zipmod：{result.zipmod_path}\n"
                f"AssetBundle：{report.get('assetbundle_name')}\n"
                f"B/1 Renderer：{renderer.get('type')}（骨骼 {renderer.get('bones')} 根）\n"
                f"网格：{mesh.get('name')}（顶点 {mesh.get('vertices')}，子网格 {mesh.get('submeshes')}）\n"
                f"材质：{report.get('material', {}).get('name')}；mainTex {tex.get('width')}x{tex.get('height')}\n"
                f"rendCheckVisible 已指向：{report.get('cmpclothes', {}).get('rendCheckVisible')}",
            )
        else:
            QMessageBox.critical(self, "生成失败", result.error or "未知错误")

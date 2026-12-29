"""Unity3D 贴图替换功能页（可嵌入初始界面，也可作为独立对话框使用）。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

import texture_repack
from style import append_log


class TextureRepackPage(QWidget):
    """把 .unity3d 中的 Texture2D 替换为 PNG 并无损重写的功能页面。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._build_ui()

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

        title = QLabel("贴图替换（Unity3D 无损重写）")
        title.setObjectName("pageTitle")
        title.setStyleSheet("font-weight: 700; color: #1d4f9c; padding: 2px 0;")
        root.addWidget(title)
        intro = QLabel(
            "替换 .unity3d（AssetBundle）中 Texture2D 的贴图：PNG 转 RGBA32 并按指定 mipmap 层数重新生成，"
            "以原始打包设置（packer=original）重写；其余对象保持无损，回读校验通过后原子写回。"
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #53657d;")
        root.addWidget(intro)

        box = QGroupBox("输入参数")
        form = QFormLayout(box)
        form.setSpacing(8)

        self.bundle_edit = QLineEdit()
        self.bundle_edit.setPlaceholderText("选择要替换贴图的 .unity3d 文件")
        form.addRow("源 .unity3d：", self._path_row(self.bundle_edit, "浏览...", self.browse_bundle))

        self.png_edit = QLineEdit()
        self.png_edit.setPlaceholderText("选择用于替换的 PNG 图片（自动转为 RGBA）")
        form.addRow("替换 PNG：", self._path_row(self.png_edit, "浏览...", self.browse_png))

        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("留空 = 校验通过后覆盖源 .unity3d；也可另存为新文件（如 xxx_fixed.unity3d）")
        form.addRow("输出 .unity3d：", self._path_row(self.output_edit, "另存为...", self.browse_output))

        texture_row = QWidget()
        texture_layout = QHBoxLayout(texture_row)
        texture_layout.setContentsMargins(0, 0, 0, 0)
        self.texture_combo = QComboBox()
        self.texture_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.texture_combo.setMinimumContentsLength(26)
        self.texture_combo.addItem("（自动：第一个 Texture2D）", "")
        texture_layout.addWidget(self.texture_combo, 1)
        detect_btn = QPushButton("检测贴图")
        detect_btn.clicked.connect(self.detect_textures)
        texture_layout.addWidget(detect_btn)
        form.addRow("目标 Texture2D：", texture_row)

        self.mip_spin = QSpinBox()
        self.mip_spin.setRange(texture_repack.MIN_MIPMAP_COUNT, texture_repack.MAX_MIPMAP_COUNT)
        self.mip_spin.setValue(texture_repack.DEFAULT_MIPMAP_COUNT)
        self.mip_spin.setSuffix(" 层")
        form.addRow("Mipmap 数量：", self.mip_spin)

        self.backup_check = QCheckBox("覆盖原 .unity3d 前创建备份（原文件名_bak_时间戳.unity3d）")
        self.backup_check.setChecked(True)
        form.addRow("", self.backup_check)

        tip = QLabel(
            "说明：图片尺寸小于原有贴图时会按 PNG 尺寸重建（默认 mipmap 13 层，尺寸不足时自动截断）；"
            "仅替换选中的 Texture2D，不修改网格、材质引用与其它对象。"
        )
        tip.setObjectName("hintText")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #6c7c93;")
        form.addRow(tip)
        root.addWidget(box)

        actions = QHBoxLayout()
        self.run_btn = QPushButton("开始替换贴图")
        self.run_btn.setObjectName("primary")
        self.run_btn.setMinimumWidth(180)
        self.run_btn.clicked.connect(self.run_task)
        actions.addWidget(self.run_btn)
        actions.addStretch(1)
        root.addLayout(actions)

        log_box = QGroupBox("处理日志")
        log_layout = QVBoxLayout(log_box)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(3000)
        self.log_view.setStyleSheet(
            "QPlainTextEdit { font-family: Consolas, 'Microsoft YaHei UI'; }"
        )
        log_layout.addWidget(self.log_view)
        root.addWidget(log_box, 1)

    def browse_bundle(self) -> None:
        start = str(Path(self.bundle_edit.text()).parent) if self.bundle_edit.text().strip() else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 .unity3d 文件", start,
            "Unity3D 资源 (*.unity3d *.bundle *.ab *.assetbundle);;所有文件 (*)",
        )
        if path:
            self.bundle_edit.setText(path)

    def browse_png(self) -> None:
        start = str(Path(self.png_edit.text()).parent) if self.png_edit.text().strip() else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择替换 PNG 图片", start,
            "PNG 图片 (*.png);;所有文件 (*)",
        )
        if path:
            self.png_edit.setText(path)

    def browse_output(self) -> None:
        start = self.output_edit.text().strip() or self.bundle_edit.text().strip()
        path, _ = QFileDialog.getSaveFileName(
            self, "输出 .unity3d 另存为", start,
            "Unity3D 资源 (*.unity3d);;所有文件 (*)",
        )
        if path:
            if not path.lower().endswith(".unity3d"):
                path += ".unity3d"
            self.output_edit.setText(path)

    def detect_textures(self) -> None:
        bundle = self.bundle_edit.text().strip()
        if not bundle:
            QMessageBox.information(self, "提示", "请先填写源 .unity3d 文件。")
            return
        previous = self.texture_combo.currentData()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            report = texture_repack.inspect_bundle(bundle, log=self.append_log)
            self.texture_combo.clear()
            self.texture_combo.addItem("（自动：第一个 Texture2D）", "")
            for item in report.get("textures", []):
                label = (
                    f"#{item['index'] + 1} {item['name']}（{item['width']}x{item['height']} "
                    f"{item['format']}，mip {item['mipmap_count']}）"
                )
                self.texture_combo.addItem(label, f"#{item['index'] + 1}")
            if previous:
                idx = self.texture_combo.findData(previous)
                if idx >= 0:
                    self.texture_combo.setCurrentIndex(idx)
            self.append_log(
                "ok",
                f"检测完成：发现 {len(report.get('textures', []))} 个 Texture2D，可在下拉框选择目标。",
            )
        except texture_repack.TextureRepackError as exc:
            self.append_log("error", str(exc))
            QMessageBox.critical(self, "检测失败", str(exc))
        finally:
            QApplication.restoreOverrideCursor()

    def _build_task(self) -> texture_repack.TextureTask | None:
        task = texture_repack.TextureTask(
            src_bundle=self.bundle_edit.text().strip(),
            src_png=self.png_edit.text().strip(),
            output_file=self.output_edit.text().strip() or None,
            texture=self.texture_combo.currentData() or "",
            mipmap_count=self.mip_spin.value(),
            backup=self.backup_check.isChecked(),
        )
        try:
            texture_repack.validate_texture_task(task)
        except texture_repack.TextureRepackError as exc:
            QMessageBox.warning(self, "输入有误", str(exc))
            return None
        return task

    def run_task(self) -> None:
        task = self._build_task()
        if task is None:
            return
        self.run_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = texture_repack.process_texture_task(task, log=self.append_log)
        finally:
            QApplication.restoreOverrideCursor()
            self.run_btn.setEnabled(True)
        if result.ok:
            report = result.report or {}
            tex = report.get("texture", {})
            replaced = tex.get("replaced", {})
            checks = report.get("checks", {})
            QMessageBox.information(
                self, "处理完成",
                f"贴图替换完成。\n输出：{result.output_file}\n"
                f"目标贴图：#{tex.get('index')} {tex.get('name')}\n"
                f"新贴图：{replaced.get('width')}x{replaced.get('height')} {replaced.get('format')}，"
                f"mip {replaced.get('mipmap_count')}\n"
                f"回读校验：{sum(1 for v in checks.values() if v)}/{len(checks)} 通过",
            )
        else:
            QMessageBox.critical(self, "处理失败", result.error or "未知错误")

    def append_log(self, level: str, message: str) -> None:
        append_log(self.log_view, level, message)
        QApplication.processEvents()

    def clear_log(self) -> None:
        self.log_view.clear()


class TextureRepackDialog(QDialog):
    """兼容独立入口：以对话框形式承载 TextureRepackPage。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("贴图替换（Unity3D 无损重写）")
        self.resize(940, 820)
        self.setFont(QFont("Microsoft YaHei UI", 9))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.page = TextureRepackPage(self)
        layout.addWidget(self.page)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close_btn)
        layout.addLayout(row)

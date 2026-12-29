"""Blender 蒙皮预处理功能页（可嵌入初始界面，也可作为独立对话框使用）。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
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

import blender_skin
from style import append_log


class SkinTransferPage(QWidget):
    """清空 Armature 姿态并向目标网格传递人体权重的功能页面。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._running = False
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

        title = QLabel("Blender 蒙皮预处理")
        title.setObjectName("pageTitle")
        title.setStyleSheet("font-weight: 700; color: #1d4f9c; padding: 2px 0;")
        root.addWidget(title)
        intro = QLabel("在 Blender 后台工程中：清空 Armature 全部骨骼 Pose → 从 o_body_cf_0 表面直接插值传递权重 → 校验并原子写回。不会修改目标网格顶点、UV、对象矩阵或修改器。")
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #53657d;")
        root.addWidget(intro)

        box = QGroupBox("输入参数")
        form = QFormLayout(box)
        form.setSpacing(9)

        self.blender_edit = QLineEdit(blender_skin.find_default_blender())
        self.blender_edit.setPlaceholderText("Blender.exe（需支持打开当前工程的版本，建议 4.5 LTS）")
        form.addRow("Blender 程序：", self._path_row(self.blender_edit, "浏览...", self.browse_blender))

        self.blend_edit = QLineEdit()
        self.blend_edit.setPlaceholderText("选择待处理的 .blend 工程；处理前请先关闭 Blender GUI 中同一工程")
        form.addRow("待处理工程：", self._path_row(self.blend_edit, "浏览...", self.browse_blend))

        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("留空 = 校验通过后覆盖原工程；也可指定另存为的新 .blend")
        form.addRow("输出工程：", self._path_row(self.output_edit, "另存为...", self.browse_output))

        self.armature_edit = QLineEdit("Armature")
        form.addRow("Armature 对象：", self.armature_edit)

        self.body_edit = QLineEdit("o_body_cf_0")
        form.addRow("人体源网格：", self.body_edit)

        self.targets_edit = QLineEdit("shoe")
        self.targets_edit.setPlaceholderText("无额外骨骼的目标模型，如 shoe 或 shoe,boot；逗号/换行分隔")
        form.addRow("目标网格：", self.targets_edit)

        self.max_inf_spin = QSpinBox()
        self.max_inf_spin.setRange(1, 4)
        self.max_inf_spin.setValue(4)
        self.max_inf_spin.setSuffix(" 个 / 顶点")
        form.addRow("最大骨骼影响：", self.max_inf_spin)

        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(30, 3600)
        self.timeout_spin.setValue(600)
        self.timeout_spin.setSuffix(" 秒")
        form.addRow("处理超时：", self.timeout_spin)

        self.backup_check = QCheckBox("覆盖原工程前创建备份（原文件名_bak_时间戳.blend）")
        self.backup_check.setChecked(True)
        form.addRow("", self.backup_check)
        root.addWidget(box)

        note = QLabel("说明：权重按世界坐标下的最近身体表面重心插值；每顶点保留最强的 1～4 个真实 Armature 骨骼并归一化。仅适用于没有需要保留的额外饰品骨的模型。覆盖原文件前会检查原文件在后台处理期间未被其他程序改动。")
        note.setObjectName("hintText")
        note.setWordWrap(True)
        note.setStyleSheet("color: #6c7c93;")
        root.addWidget(note)

        actions = QHBoxLayout()
        self.run_btn = QPushButton("开始清空姿态并传递权重")
        self.run_btn.setObjectName("primary")
        self.run_btn.setMinimumWidth(220)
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

    def browse_blender(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 Blender 可执行文件", self.blender_edit.text().strip(),
                                               "Blender (blender.exe);;可执行文件 (*.exe);;所有文件 (*)")
        if path:
            self.blender_edit.setText(path)

    def browse_blend(self) -> None:
        start = str(Path(self.blend_edit.text()).parent) if self.blend_edit.text().strip() else ""
        path, _ = QFileDialog.getOpenFileName(self, "选择 .blend 工程", start, "Blender 工程 (*.blend);;所有文件 (*)")
        if path:
            self.blend_edit.setText(path)

    def browse_output(self) -> None:
        start = self.output_edit.text().strip() or self.blend_edit.text().strip()
        path, _ = QFileDialog.getSaveFileName(self, "输出工程另存为", start, "Blender 工程 (*.blend);;所有文件 (*)")
        if path:
            if not path.lower().endswith(".blend"):
                path += ".blend"
            self.output_edit.setText(path)

    def _build_task(self) -> blender_skin.SkinTransferTask | None:
        task = blender_skin.SkinTransferTask(
            blender_exe=self.blender_edit.text().strip(), blend_file=self.blend_edit.text().strip(),
            targets=blender_skin.parse_target_names(self.targets_edit.text()),
            armature=self.armature_edit.text().strip(), body=self.body_edit.text().strip(),
            output_file=self.output_edit.text().strip() or None, max_influences=self.max_inf_spin.value(),
            backup=self.backup_check.isChecked(), timeout_seconds=self.timeout_spin.value(),
        )
        try:
            blender_skin.validate_skin_task(task)
        except blender_skin.SkinToolError as exc:
            QMessageBox.warning(self, "输入有误", str(exc))
            return None
        return task

    def run_task(self) -> None:
        task = self._build_task()
        if task is None:
            return
        self._running = True
        self.run_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = blender_skin.process_skin_task(task, log=self.append_log)
        finally:
            QApplication.restoreOverrideCursor()
            self.run_btn.setEnabled(True)
            self._running = False
        if result.ok:
            checks = result.report.get("checks", {}) if result.report else {}
            passed = sum(1 for v in checks.values() if v)
            QMessageBox.information(self, "处理完成", f"已完成姿态清理和权重传递。\n输出：{result.output_file}\n完整性检查：{passed}/{len(checks)} 通过")
        else:
            QMessageBox.critical(self, "处理失败", result.error or "未知错误")

    def append_log(self, level: str, message: str) -> None:
        append_log(self.log_view, level, message)
        QApplication.processEvents()

    def clear_log(self) -> None:
        self.log_view.clear()


class SkinTransferDialog(QDialog):
    """兼容旧入口：以对话框形式承载 SkinTransferPage。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Blender 蒙皮预处理（清空姿态 + 传递人体权重）")
        self.resize(900, 760)
        self.setFont(QFont("Microsoft YaHei UI", 9))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.page = SkinTransferPage(self)
        layout.addWidget(self.page)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close_btn)
        layout.addLayout(row)

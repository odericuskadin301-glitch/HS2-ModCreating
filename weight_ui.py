"""权重处理功能页（可嵌入初始界面，也可作为独立对话框使用）。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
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

import blender_weight
from heel_bones import SLOTS
from style import append_log


class WeightPage(QWidget):
    """高跟鞋专用 + 普通模型的权重处理页面。"""

    angles_ready = Signal(dict)  # {"foot01": "-3", "foot02": "26", "toes01": "-37"}

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._armature_bones: list[str] = []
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

        title = QLabel("权重处理（普通模型 / 高跟鞋）")
        title.setObjectName("pageTitle")
        title.setStyleSheet("font-weight: 700; color: #1d4f9c; padding: 2px 0;")
        root.addWidget(title)
        intro = QLabel(
            "高跟鞋模型单独走 Pose→Rest→反向→烘鞋流程并输出 foot01/foot02/toes01 三个角度；"
            "普通模型清空 Armature 姿态后直接传递 o_body_cf_0 人体权重。两者不能重叠，处理前后校验矩阵与权重。"
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #53657d;")
        root.addWidget(intro)

        box = QGroupBox("输入参数")
        form = QFormLayout(box)
        form.setSpacing(8)

        self.blender_edit = QLineEdit(blender_weight.find_default_blender())
        self.blender_edit.setPlaceholderText("Blender.exe（需支持打开当前工程的版本，建议 4.5 LTS）")
        form.addRow("Blender 程序：", self._path_row(self.blender_edit, "浏览...", self.browse_blender))

        self.blend_edit = QLineEdit()
        self.blend_edit.setPlaceholderText("选择待处理的 .blend 工程；处理前请先关闭 Blender GUI 中同一工程")
        form.addRow("待处理工程：", self._path_row(self.blend_edit, "浏览...", self.browse_blend))

        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("留空 = 校验通过后覆盖原工程；也可指定另存为的新 .blend")
        form.addRow("输出工程：", self._path_row(self.output_edit, "另存为...", self.browse_output))

        self.armature_edit = QLineEdit("")
        self.armature_edit.setPlaceholderText("留空 = 自动解析 Armature / Armature.001（二者都有时按父级/修改器/脚骨消歧）")
        form.addRow("Armature 对象：", self.armature_edit)

        self.body_edit = QLineEdit("o_body_cf_0")
        form.addRow("人体源网格：", self.body_edit)

        self.normal_edit = QLineEdit("")
        self.normal_edit.setPlaceholderText("无额外骨骼的模型，如 top,glove；逗号/换行分隔；可留空")
        form.addRow("普通权重模型：", self.normal_edit)

        self.heel_edit = QLineEdit("")
        self.heel_edit.setPlaceholderText("高跟鞋模型名，如 shoe；留空则只处理普通模型")
        form.addRow("高跟鞋模型：", self.heel_edit)

        self.max_inf_spin = QSpinBox()
        self.max_inf_spin.setRange(1, 4)
        self.max_inf_spin.setValue(4)
        self.max_inf_spin.setSuffix(" 个 / 顶点")
        form.addRow("最大骨骼影响：", self.max_inf_spin)

        self.tol_spin = QDoubleSpinBox()
        self.tol_spin.setRange(0.0, 5.0)
        self.tol_spin.setDecimals(3)
        self.tol_spin.setSingleStep(0.01)
        self.tol_spin.setValue(0.05)
        self.tol_spin.setSuffix(" °")
        form.addRow("左右角度容差：", self.tol_spin)

        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(30, 3600)
        self.timeout_spin.setValue(600)
        self.timeout_spin.setSuffix(" 秒")
        form.addRow("处理超时：", self.timeout_spin)

        self.backup_check = QCheckBox("覆盖原工程前创建备份（原文件名_bak_时间戳.blend）")
        self.backup_check.setChecked(True)
        form.addRow("", self.backup_check)
        root.addWidget(box)

        # 脚骨自动匹配结果：六行只读展示，可切换手工选择
        bones_box = QGroupBox("脚骨自动匹配（六行只读展示，可手工覆盖）")
        bones_layout = QFormLayout(bones_box)
        bones_layout.setSpacing(6)
        self.bone_combos: dict[str, QComboBox] = {}
        for slot in SLOTS:
            combo = QComboBox()
            combo.addItem("自动匹配", "")
            combo.setEnabled(False)
            self.bone_combos[slot] = combo
            bones_layout.addRow(f"{slot}：", combo)
        analyze_btn = QPushButton("解析脚骨与角度（只读检测）")
        analyze_btn.setMaximumWidth(260)
        analyze_btn.clicked.connect(self.analyze_bones)
        bones_layout.addRow("", analyze_btn)
        root.addWidget(bones_box)

        # 输出角度
        angle_box = QGroupBox("高跟鞋输出角度")
        angle_layout = QFormLayout(angle_box)
        self.angle_fields: dict[str, QLineEdit] = {}
        for role in ("foot01", "foot02", "toes01"):
            edit = QLineEdit()
            edit.setReadOnly(True)
            edit.setPlaceholderText("待解析")
            self.angle_fields[role] = edit
            angle_layout.addRow(f"{role}：", edit)
        fill_btn = QPushButton("把三个角度填入模板参数")
        fill_btn.setObjectName("primary")
        fill_btn.setMaximumWidth(260)
        fill_btn.clicked.connect(self._emit_angles)
        angle_layout.addRow("", fill_btn)
        root.addWidget(angle_box)

        actions = QHBoxLayout()
        self.run_btn = QPushButton("开始权重处理")
        self.run_btn.setObjectName("primary")
        self.run_btn.setMinimumWidth(200)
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

    def _build_task(self) -> blender_weight.WeightTask | None:
        task = blender_weight.WeightTask(
            blender_exe=self.blender_edit.text().strip(),
            blend_file=self.blend_edit.text().strip(),
            armature=self.armature_edit.text().strip(),
            body=self.body_edit.text().strip(),
            normal_models=blender_weight.parse_target_names(self.normal_edit.text()),
            heel_model=self.heel_edit.text().strip() or None,
            output_file=self.output_edit.text().strip() or None,
            backup=self.backup_check.isChecked(),
            heel_bones={slot: combo.currentData() for slot, combo in self.bone_combos.items()
                        if combo.currentData()},
            max_influences=self.max_inf_spin.value(),
            angle_tolerance_deg=self.tol_spin.value(),
            timeout_seconds=self.timeout_spin.value(),
        )
        try:
            blender_weight.validate_weight_task(task)
        except blender_weight.WeightToolError as exc:
            QMessageBox.warning(self, "输入有误", str(exc))
            return None
        return task

    def _show_report(self, report: dict) -> None:
        resolved = report.get("resolved_bones", {})
        bones = report.get("armature_bones", [])
        for slot, combo in self.bone_combos.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("自动匹配", "")
            for name in bones:
                combo.addItem(name, name)
            actual = resolved.get(slot, {}).get("actual", "")
            idx = combo.findData(actual)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.setEnabled(bool(bones))
            combo.blockSignals(False)
        fields = report.get("manifest_fields", {})
        for role, edit in self.angle_fields.items():
            edit.setText(str(fields.get(role, "")))

    def analyze_bones(self) -> None:
        task = self._build_task()
        if task is None:
            return
        if not task.heel_model:
            QMessageBox.information(self, "提示", "解析脚骨与角度需要先填写高跟鞋模型。")
            return
        self.run_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            report = blender_weight.analyze_weight(task, log=self.append_log)
            self._armature_bones = report.get("armature_bones", [])
            self._show_report(report)
            self.append_log("ok", "解析完成：脚骨与角度已显示，可在上方六行手工覆盖后执行。")
        except blender_weight.WeightToolError as exc:
            self.append_log("error", str(exc))
            QMessageBox.critical(self, "解析失败", str(exc))
        finally:
            QApplication.restoreOverrideCursor()
            self.run_btn.setEnabled(True)

    def run_task(self) -> None:
        task = self._build_task()
        if task is None:
            return
        self.run_btn.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = blender_weight.process_weight_task(task, log=self.append_log)
        finally:
            QApplication.restoreOverrideCursor()
            self.run_btn.setEnabled(True)
        if result.ok:
            if result.manifest_fields:
                fields = result.manifest_fields
                for role, edit in self.angle_fields.items():
                    edit.setText(str(fields.get(role, "")))
                self.angles_ready.emit(dict(fields))
            checks = result.report.get("checks", {}) if result.report else {}
            QMessageBox.information(
                self, "处理完成",
                f"已完成权重处理。\n输出：{result.output_file}\n完整性检查：{sum(1 for v in checks.values() if v)}/{len(checks)} 通过"
                + (f"\n角度：foot01={result.manifest_fields.get('foot01')}° "
                   f"foot02={result.manifest_fields.get('foot02')}° "
                   f"toes01={result.manifest_fields.get('toes01')}°" if result.manifest_fields else ""),
            )
        else:
            QMessageBox.critical(self, "处理失败", result.error or "未知错误")

    def _emit_angles(self) -> None:
        fields = {role: edit.text().strip() for role, edit in self.angle_fields.items()}
        if not any(fields.values()):
            QMessageBox.information(self, "提示", "请先“解析脚骨与角度”或执行一次权重处理。")
            return
        self.angles_ready.emit(fields)

    def append_log(self, level: str, message: str) -> None:
        append_log(self.log_view, level, message)
        QApplication.processEvents()

    def clear_log(self) -> None:
        self.log_view.clear()


class WeightDialog(QDialog):
    """兼容旧入口：以对话框形式承载 WeightPage。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("权重处理（普通模型 / 高跟鞋）")
        self.resize(940, 900)
        self.setFont(QFont("Microsoft YaHei UI", 9))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.page = WeightPage(self)
        layout.addWidget(self.page)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close_btn)
        layout.addLayout(row)

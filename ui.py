"""HS2 Mod 工具集 —— 初始界面，整合模板填写、蒙皮预处理、权重处理、贴图替换与衣物 Mod 生成功能页。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import core
from clothes_mod_ui import ClothesModPage, Sb3uSettingsDialog
from skin_ui import SkinTransferPage
from style import FONT_PARTS, append_log, apply_font_sizes, load_font_sizes
from texture_ui import TextureRepackPage
from weight_ui import WeightPage


class ColumnSettingsDialog(QDialog):
    def __init__(self, parent: QWidget, overrides: dict[str, int]):
        super().__init__(parent)
        self.setWindowTitle("CSV 列设置（无表头时使用）")
        self.resize(360, 260)
        layout = QFormLayout(self)
        layout.addRow(QLabel("留空或 0 表示自动识别表头；仅当模板 CSV 无表头时填写列号（从 1 开始）。"))
        self.spins: dict[str, QSpinBox] = {}
        for key in ("ID", "Name", "MainData", "ThumbTex", "MainAB", "heelID"):
            spin = QSpinBox()
            spin.setRange(0, 50)
            spin.setValue(overrides.get(key, -1) + 1 if overrides.get(key, -1) >= 0 else 0)
            self.spins[key] = spin
            layout.addRow(f"{key} 所在列：", spin)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def values(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for key, spin in self.spins.items():
            if spin.value() > 0:
                result[key] = spin.value() - 1
        return result


class FontSettingsDialog(QDialog):
    """按部分调整界面字体大小（px），确定后立即生效并保存。"""

    def __init__(self, parent: QWidget, sizes: dict[str, int]) -> None:
        super().__init__(parent)
        self.setWindowTitle("字体大小设置")
        self.resize(440, 360)
        layout = QFormLayout(self)
        layout.addRow(QLabel("按部分调整字号（单位 px），确定后立即生效并在下次启动时保留。"))
        self.spins: dict[str, QSpinBox] = {}
        for key, (label, default, low, high) in FONT_PARTS.items():
            spin = QSpinBox()
            spin.setRange(low, high)
            spin.setValue(sizes.get(key, default))
            spin.setSuffix(" px")
            self.spins[key] = spin
            layout.addRow(f"{label}：", spin)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        reset = buttons.addButton("恢复默认", QDialogButtonBox.ButtonRole.ResetRole)
        reset.clicked.connect(self.reset_defaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def reset_defaults(self) -> None:
        for key, spin in self.spins.items():
            spin.setValue(FONT_PARTS[key][1])

    def values(self) -> dict[str, int]:
        return {key: spin.value() for key, spin in self.spins.items()}


class ModTemplatePage(QWidget):
    """HS2 Mod 模板填写功能页（单模板模式）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.column_overrides: dict[str, int] = {}
        self._build_ui()
        self._on_type_changed()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 12)
        root.setSpacing(10)

        header = QLabel("HS2 Mod 模板填写")
        header.setObjectName("pageTitle")
        header.setStyleSheet("font-weight: 700; color: #1d4f9c; padding: 2px 0;")
        root.addWidget(header)
        intro = QLabel("一次填写一个 mod 模板：替换 manifest.xml 信息、更新 CSV、重命名 .unity3d，并按模板类型处理服装分类或高跟鞋权重参数。")
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #53657d;")
        root.addWidget(intro)

        box = QGroupBox("mod 模板信息")
        form = QFormLayout(box)
        form.setSpacing(10)

        self.type_combo = QComboBox()
        for key, label in core.TEMPLATE_LABELS.items():
            self.type_combo.addItem(label, key)
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        form.addRow("模板类型：", self.type_combo)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如：MyNewHair01")
        form.addRow("mod 名称：", self.name_edit)

        addr_layout = QHBoxLayout()
        self.addr_edit = QLineEdit()
        self.addr_edit.setPlaceholderText("选择包含 manifest.xml / csv / .unity3d 的模板文件夹")
        self.addr_edit.textChanged.connect(self._refresh_preview)
        browse_btn = QPushButton("浏览...")
        browse_btn.clicked.connect(self.browse_address)
        addr_layout.addWidget(self.addr_edit, 1)
        addr_layout.addWidget(browse_btn)
        form.addRow("模板地址：", addr_layout)

        self.params_stack = QStackedWidget()
        self._build_param_pages()
        form.addRow("模板参数：", self.params_stack)

        self.backup_check = QCheckBox("修改前创建备份文件夹（_bak_时间戳）")
        form.addRow("", self.backup_check)

        btn_row = QHBoxLayout()
        self.run_btn = QPushButton("开始填写")
        self.run_btn.setObjectName("primary")
        self.run_btn.setMinimumWidth(160)
        self.run_btn.clicked.connect(self.run_current)
        reset_btn = QPushButton("重置")
        reset_btn.clicked.connect(self.reset_form)
        btn_row.addWidget(self.run_btn)
        btn_row.addWidget(reset_btn)
        btn_row.addStretch(1)
        form.addRow(btn_row)
        root.addWidget(box)

        preview = QGroupBox("模板文件预览")
        pv_layout = QVBoxLayout(preview)
        self.preview_label = QLabel("选择模板地址后自动显示检测到的文件与 CSV 前几行")
        self.preview_label.setObjectName("previewLabel")
        self.preview_label.setWordWrap(True)
        self.preview_label.setStyleSheet(
            "QLabel { font-family: Consolas, 'Microsoft YaHei UI'; color: #42546d; }"
        )
        pv_layout.addWidget(self.preview_label)
        root.addWidget(preview)

        log_box = QGroupBox("运行日志")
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

    def _build_param_pages(self) -> None:
        def tip_label(text: str) -> QLabel:
            label = QLabel(text)
            label.setObjectName("hintText")
            label.setWordWrap(True)
            label.setStyleSheet("color: #6c7c93;")
            return label

        plain = QWidget()
        plain_layout = QVBoxLayout(plain)
        plain_layout.setContentsMargins(0, 0, 0, 0)
        plain_layout.addWidget(tip_label("该模板无需额外参数，仅执行通用操作。"))
        plain_page = self.params_stack.addWidget(plain)

        clothes = QWidget()
        clothes_layout = QFormLayout(clothes)
        clothes_layout.setContentsMargins(0, 0, 0, 0)
        self.clothes_combo = QComboBox()
        for code, label in core.CLOTHES_TYPES.items():
            self.clothes_combo.addItem(f"{label}（{code}）", code)
        clothes_layout.addRow("服装类型(A1)：", self.clothes_combo)
        clothes_layout.addRow(tip_label("写入 CSV 开头 A1 位置的分类数字（240-247）。"))
        clothes_page = self.params_stack.addWidget(clothes)

        heels = QWidget()
        heels_layout = QFormLayout(heels)
        heels_layout.setContentsMargins(0, 0, 0, 0)
        heel_row = QWidget()
        row_layout = QHBoxLayout(heel_row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        self.heel_id_edit = QLineEdit(str(core.generate_mod_id()))
        self.heel_id_edit.setReadOnly(True)
        regen = QPushButton("重新生成")
        regen.clicked.connect(self._regen_heel_id)
        row_layout.addWidget(self.heel_id_edit, 1)
        row_layout.addWidget(regen)
        heels_layout.addRow("heelID(同ID)：", heel_row)
        self.foot01_edit = QLineEdit("0.0")
        self.foot02_edit = QLineEdit("0.0")
        self.toes01_edit = QLineEdit("0.0")
        heels_layout.addRow("foot01 roll vec：", self.foot01_edit)
        heels_layout.addRow("foot02 roll vec：", self.foot02_edit)
        heels_layout.addRow("toes01 roll vec：", self.toes01_edit)
        heels_layout.addRow(tip_label(
            "heelID 由日期时间种子生成，与 CSV 的 ID 及 <heel id> 同步；"
            "单个数字仅替换 roll vec 的第一项，也可输入逗号分隔的完整向量。"
        ))
        heels_page = self.params_stack.addWidget(heels)

        self._pages = {
            core.TemplateType.HAIR.value: plain_page,
            core.TemplateType.ACCESSORY.value: plain_page,
            core.TemplateType.CLOTHES.value: clothes_page,
            core.TemplateType.BONE_CLOTHES.value: clothes_page,
            core.TemplateType.HEELS.value: heels_page,
        }

    def _on_type_changed(self) -> None:
        self.params_stack.setCurrentIndex(self._pages[self.type_combo.currentData()])

    def _regen_heel_id(self) -> None:
        self.heel_id_edit.setText(str(core.generate_mod_id()))

    def _current_type(self) -> str:
        return self.type_combo.currentData()

    def _build_task_from_form(self) -> core.ModTask | None:
        kind = self._current_type()
        name = self.name_edit.text().strip()
        address = self.addr_edit.text().strip()
        if not name or not address:
            QMessageBox.warning(self, "输入不完整", "请填写 mod 名称与模板地址。")
            return None
        task = core.ModTask(
            template_type=kind,
            mod_name=name,
            mod_address=address,
            backup=self.backup_check.isChecked(),
            csv_column_overrides=dict(self.column_overrides),
        )
        if kind in (core.TemplateType.CLOTHES.value, core.TemplateType.BONE_CLOTHES.value):
            task.mod_type = self.clothes_combo.currentData()
        elif kind == core.TemplateType.HEELS.value:
            try:
                task.heel_id = int(self.heel_id_edit.text().strip())
            except ValueError:
                task.heel_id = None
            task.foot01 = self.foot01_edit.text().strip()
            task.foot02 = self.foot02_edit.text().strip()
            task.toes01 = self.toes01_edit.text().strip()
        return task

    def reset_form(self) -> None:
        self.name_edit.clear()
        self.addr_edit.clear()
        self.backup_check.setChecked(False)
        self.type_combo.setCurrentIndex(0)

    def browse_address(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择 mod 模板文件夹", self.addr_edit.text())
        if path:
            self.addr_edit.setText(path)

    def _refresh_preview(self, address: str) -> None:
        path = Path(address.strip()) if address.strip() else None
        if path is None or not path.is_dir():
            self.preview_label.setText("选择模板地址后自动显示检测到的文件与 CSV 前几行")
            return
        files = core.locate_files(path)
        lines = [f"manifest: {[p.name for p in files['manifest']] or '未找到'}",
                 f"csv: {[str(p.relative_to(path)) for p in files['csv']] or '未找到'}",
                 f"unity3d: {[str(p.relative_to(path)) for p in files['unity3d']] or '未找到'}"]
        if files["xml"]:
            lines.append(f"xml: {[str(p.relative_to(path)) for p in files['xml']]}")
        if files["csv"]:
            text, _ = core.read_text_keep_encoding(files["csv"][0])
            lines.append("CSV 前 5 行：")
            lines.extend(text.splitlines()[:5])
        self.preview_label.setText("\n".join(lines))

    def run_current(self) -> None:
        task = self._build_task_from_form()
        if task is None:
            return
        self.run_btn.setEnabled(False)
        try:
            result = core.process_task(task, log=self.append_log)
        finally:
            self.run_btn.setEnabled(True)
        if not result.ok:
            QMessageBox.critical(self, "填写失败", result.error or "未知错误")

    def append_log(self, level: str, message: str) -> None:
        append_log(self.log_view, level, message)

    def clear_log(self) -> None:
        self.log_view.clear()

    def create_sample(self) -> None:
        parent = QFileDialog.getExistingDirectory(self, "选择示例模板的输出目录")
        if not parent:
            return
        kind = self._current_type()
        folder = core.create_sample_template(
            Path(parent) / f"示例_{core.TEMPLATE_LABELS[kind].replace(' mod 模板', '')}", kind
        )
        self.addr_edit.setText(str(folder))
        if not self.name_edit.text().strip():
            self.name_edit.setText("Sample" + kind.title().replace("_", ""))
        self.append_log("ok", f"已创建示例模板并填入表单：{folder}")

    def open_column_settings(self) -> None:
        dialog = ColumnSettingsDialog(self, self.column_overrides)
        if dialog.exec() == QDialog.Accepted:
            self.column_overrides = dialog.values()
            self.append_log("info", f"CSV 列设置已更新：{self.column_overrides or '自动识别表头'}")


class HomePage(QWidget):
    """初始界面：以功能卡片形式提供两个功能入口。"""

    def __init__(self, on_open, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._on_open = on_open
        self._build_ui()

    def _card(self, icon: str, title: str, desc: str, details: str, action_text: str, index: int) -> QFrame:
        card = QFrame()
        card.setObjectName("featureCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        icon_label = QLabel(icon)
        icon_label.setObjectName("cardIcon")
        icon_label.setStyleSheet("color: #2f6fe4;")
        title_label = QLabel(title)
        title_label.setObjectName("cardTitle")
        title_label.setStyleSheet("font-weight: 700; color: #1d4f9c;")
        desc_label = QLabel(desc)
        desc_label.setWordWrap(True)
        desc_label.setStyleSheet("color: #42546d;")
        detail_label = QLabel(details)
        detail_label.setObjectName("hintText")
        detail_label.setWordWrap(True)
        detail_label.setStyleSheet("color: #6c7c93;")

        btn = QPushButton(action_text)
        btn.setObjectName("primary")
        btn.setMinimumWidth(150)
        btn.clicked.connect(lambda: self._on_open(index))

        layout.addWidget(icon_label)
        layout.addWidget(title_label)
        layout.addWidget(desc_label)
        layout.addWidget(detail_label)
        layout.addWidget(btn, alignment=Qt.AlignLeft)
        return card

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        title = QLabel("HS2 Mod 工具集")
        title.setObjectName("heroTitle")
        title.setStyleSheet("font-weight: 700; color: #1d4f9c;")
        root.addWidget(title)
        subtitle = QLabel("请选择一个功能进入：")
        subtitle.setObjectName("hintText")
        subtitle.setStyleSheet("color: #53657d;")
        root.addWidget(subtitle)

        cards = QGridLayout()
        cards.setSpacing(16)
        for col in range(2):
            cards.setColumnStretch(col, 1)
        cards.addWidget(self._card(
            "📝", "HS2 Mod 模板填写",
            "一次填写一个 mod 模板：替换 manifest.xml 的 guid/name/author，更新 CSV 信息与 ID，重命名 .unity3d 文件。",
            "支持头发、饰品、衣服、带动骨衣服、高跟鞋模板；可设置服装分类、高跟鞋 heelID 与 roll vec，支持修改前备份与 CSV 列设置。",
            "进入模板填写 →", 1,
        ), 0, 0)
        cards.addWidget(self._card(
            "🦴", "Blender 蒙皮预处理",
            "在 Blender 后台清空 Armature 全部骨骼姿态，从人体网格表面插值传递权重到目标模型，校验后原子写回。",
            "不修改目标顶点/UV/矩阵/修改器；支持覆盖前备份、另存为、最大骨骼影响数与完整性校验。",
            "进入蒙皮预处理 →", 2,
        ), 0, 1)
        cards.addWidget(self._card(
            "👠", "权重处理（普通/高跟鞋）",
            "高跟鞋单独走 Pose→Rest→反向→烘鞋流程并输出 foot01/foot02/toes01 角度；普通模型直接传递人体权重。",
            "柔性匹配六根脚骨、显式世界矩阵管理、世界空间 BVH 插值与完整性校验；角度可一键填入模板参数。",
            "进入权重处理 →", 3,
        ), 1, 0)
        cards.addWidget(self._card(
            "🖼️", "贴图替换（Unity3D）",
            "把 .unity3d（AssetBundle）中的 Texture2D 替换为指定 PNG，按 RGBA32 与 mipmap 重新生成，并以原始打包设置无损重写。",
            "只替换选中的 Texture2D，其余对象字节保持无损；支持检测贴图与尺寸/格式/像素回读校验，覆盖前可备份。",
            "进入贴图替换 →", 4,
        ), 1, 1)
        cards.addWidget(self._card(
            "👗", "衣物 Mod 生成（无额外骨骼/多材质）",
            "复制衣服 mod 模板并复用模板填写：写入预览图，用 UnityPy + SB3U 导入 FBX 的 Armature 骨骼与 1-5 个单材质网格到 B/1、B/2…，"
            "复制 AIT cloth 并为每个网格绑定各自 mainTex，设置 CmpClothes.rendCheckVisible 数组；校验后打包为仅存储的 .zipmod（兼容单材质）。",
            "输入 mod 名、空输出目录、预览图；来源可选 FBX + 1-5 张贴图，或 .blend + 衣物名称自动提取。路径支持 / 与 \\；"
            "SB3U 工具地址在设置中保存；先在暂存目录生成，校验通过才移入输出目录。",
            "进入衣物 Mod 生成 →", 5,
        ), 2, 0)
        root.addLayout(cards, 0)

        tip = QLabel("提示：也可通过顶部导航或“工具”菜单在功能间切换；所有操作均在当前窗口内完成。")
        tip.setObjectName("hintText")
        tip.setStyleSheet("color: #6c7c93;")
        root.addWidget(tip)
        root.addStretch(1)


class MainWindow(QMainWindow):
    """初始主窗口：整合首页、模板填写、蒙皮预处理、权重处理、贴图替换与衣物 Mod 生成六个视图。"""

    PAGE_HOME = 0
    PAGE_MOD = 1
    PAGE_SKIN = 2
    PAGE_WEIGHT = 3
    PAGE_TEXTURE = 4
    PAGE_CLOTHES = 5

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("HS2 Mod 工具集")
        self.setMinimumSize(980, 760)
        self.resize(1120, 840)
        self.setFont(QFont("Microsoft YaHei UI", 9))
        apply_font_sizes(load_font_sizes())
        self._build_menu()
        self._build_ui()
        self.show_page(self.PAGE_HOME)

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("文件")
        self._add_action(file_menu, "返回初始界面", lambda: self.show_page(self.PAGE_HOME))
        file_menu.addSeparator()
        self._add_action(file_menu, "退出", self.close)

        tool_menu = self.menuBar().addMenu("工具")
        self._add_action(tool_menu, "HS2 Mod 模板填写", lambda: self.show_page(self.PAGE_MOD))
        self._add_action(tool_menu, "Blender 蒙皮预处理", lambda: self.show_page(self.PAGE_SKIN))
        self._add_action(tool_menu, "权重处理（普通/高跟鞋）", lambda: self.show_page(self.PAGE_WEIGHT))
        self._add_action(tool_menu, "贴图替换（Unity3D）", lambda: self.show_page(self.PAGE_TEXTURE))
        self._add_action(tool_menu, "衣物 Mod 生成（无额外骨骼/多材质）", lambda: self.show_page(self.PAGE_CLOTHES))
        tool_menu.addSeparator()
        self._add_action(tool_menu, "SB3U 工具地址设置...", self.open_sb3u_settings)
        self._add_action(tool_menu, "创建示例模板...", self.create_sample)
        self._add_action(tool_menu, "CSV 列设置...", self.open_column_settings)
        self._add_action(tool_menu, "字体大小设置...", self.open_font_settings)
        tool_menu.addSeparator()
        self._add_action(tool_menu, "清空当前日志", self.clear_log)

        help_menu = self.menuBar().addMenu("帮助")
        self._add_action(help_menu, "使用说明", self.show_help)

    @staticmethod
    def _add_action(menu, text: str, slot) -> None:
        action = menu.addAction(text)
        action.triggered.connect(slot)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(8)

        nav = QHBoxLayout()
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[int, QPushButton] = {}
        for index, text in ((self.PAGE_HOME, "初始界面"),
                            (self.PAGE_MOD, "HS2 Mod 模板填写"),
                            (self.PAGE_SKIN, "Blender 蒙皮预处理"),
                            (self.PAGE_WEIGHT, "权重处理"),
                            (self.PAGE_TEXTURE, "贴图替换"),
                            (self.PAGE_CLOTHES, "衣物 Mod 生成")):
            btn = QPushButton(text)
            btn.setObjectName("nav")
            btn.setCheckable(True)
            self.nav_group.addButton(btn, index)
            self.nav_buttons[index] = btn
            nav.addWidget(btn)
        nav.addStretch(1)
        self.nav_group.idClicked.connect(self.show_page)
        root.addLayout(nav)

        self.stack = QStackedWidget()
        self.home_page = HomePage(self.show_page, self)
        self.mod_page = ModTemplatePage(self)
        self.skin_page = SkinTransferPage(self)
        self.weight_page = WeightPage(self)
        self.weight_page.angles_ready.connect(self.fill_angles_to_template)
        self.texture_page = TextureRepackPage(self)
        self.clothes_page = ClothesModPage(self)
        clothes_scroll = QScrollArea()
        clothes_scroll.setWidgetResizable(True)
        clothes_scroll.setFrameShape(QScrollArea.NoFrame)
        clothes_scroll.setWidget(self.clothes_page)
        weight_scroll = QScrollArea()
        weight_scroll.setWidgetResizable(True)
        weight_scroll.setFrameShape(QScrollArea.NoFrame)
        weight_scroll.setWidget(self.weight_page)
        self.stack.addWidget(self.home_page)   # 0
        self.stack.addWidget(self.mod_page)    # 1
        self.stack.addWidget(self.skin_page)   # 2
        self.stack.addWidget(weight_scroll)    # 3
        self.stack.addWidget(self.texture_page)  # 4
        self.stack.addWidget(clothes_scroll)  # 5
        root.addWidget(self.stack, 1)

    def fill_angles_to_template(self, fields: dict) -> None:
        """把高跟鞋输出的 foot01/foot02/toes01 填入模板填写页并切换到高跟鞋模板。"""
        self.show_page(self.PAGE_MOD)
        self.mod_page.type_combo.setCurrentIndex(
            self.mod_page.type_combo.findData("heels")
        )
        for role in ("foot01", "foot02", "toes01"):
            if role in fields:
                getattr(self.mod_page, f"{role}_edit").setText(str(fields[role]))
        self.mod_page.append_log(
            "ok",
            f"已从权重处理填入高跟鞋角度：foot01={fields.get('foot01')}，"
            f"foot02={fields.get('foot02')}，toes01={fields.get('toes01')}",
        )

    def show_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for key, btn in self.nav_buttons.items():
            btn.setChecked(key == index)

    @property
    def _current_log_view(self):
        index = self.stack.currentIndex()
        if index == self.PAGE_SKIN:
            return self.skin_page.log_view
        if index == self.PAGE_MOD:
            return self.mod_page.log_view
        if index == self.PAGE_WEIGHT:
            return self.weight_page.log_view
        if index == self.PAGE_TEXTURE:
            return self.texture_page.log_view
        if index == self.PAGE_CLOTHES:
            return self.clothes_page.log_view
        return None

    def clear_log(self) -> None:
        view = self._current_log_view
        if view is not None:
            view.clear()

    def create_sample(self) -> None:
        self.show_page(self.PAGE_MOD)
        self.mod_page.create_sample()

    def open_column_settings(self) -> None:
        self.show_page(self.PAGE_MOD)
        self.mod_page.open_column_settings()

    def open_font_settings(self) -> None:
        dialog = FontSettingsDialog(self, load_font_sizes())
        if dialog.exec() == QDialog.Accepted:
            apply_font_sizes(dialog.values())

    def open_sb3u_settings(self) -> None:
        dialog = Sb3uSettingsDialog(self, current=self.clothes_page.current_sb3u_path())
        if dialog.exec() == QDialog.Accepted:
            self.clothes_page.refresh_sb3u_label()
            self.show_page(self.PAGE_CLOTHES)
            self.clothes_page.append_log("ok", "SB3U 工具地址已保存。")

    def show_help(self) -> None:
        text = (
            "初始界面提供六个功能入口：\n"
            "1. HS2 Mod 模板填写：选择模板类型、填写 mod 名称与模板地址及对应参数，点击“开始填写”。\n"
            "   - 衣服/带动骨衣服：选择服装类型（240-247，写入 CSV 的 A1 位置）。\n"
            "   - 高跟鞋：heelID 由日期时间种子生成且与 CSV 的 ID 相同，填写 foot01/foot02/toes01。\n"
            "   - 若 CSV 无表头，可在“工具 → CSV 列设置”指定列号。\n"
            "2. Blender 蒙皮预处理：选择 Blender 程序与 .blend 工程，设置 Armature、人体源网格与目标网格，\n"
            "   点击“开始清空姿态并传递权重”。处理前请关闭 Blender GUI 中打开的同一工程。\n"
            "3. 权重处理（普通/高跟鞋）：高跟鞋模型单独走 Pose→Rest→反向→烘鞋流程并输出 foot01/foot02/toes01\n"
            "   三个角度，普通模型清空姿态后直接传递人体权重；可先“解析脚骨与角度”查看六根脚骨并手工覆盖，\n"
            "   完成后点“把三个角度填入模板参数”即可联动高跟鞋模板填写。\n"
            "4. 贴图替换（Unity3D）：选择 .unity3d 与替换 PNG，可先“检测贴图”选择目标 Texture2D 并设置\n"
            "   mipmap 层数；按 RGBA32 重建贴图、以原始打包设置无损重写，回读校验通过后原子写回，覆盖前可备份。\n\n"
            "5. 衣物 Mod 生成（无额外骨骼/多材质，最多 5 个材质，兼容单材质）：选择空输出目录、mod 名、预览图与服装类型，\n"
            "   在“工具 → SB3U 工具地址设置...”中配置 SB3UtilityScript.exe；生成时复制并填写模板、写入预览图，\n"
            "   用 UnityPy + SB3U 导入 Armature 骨骼与 1-5 个单材质网格到 B/1、B/2…，复制 AIT cloth 并绑定各自 mainTex，\n"
            "   把 CmpClothes.rendCheckVisible 设为与全部网格对应的数组；回读校验后输出 abdata、manifest.xml 与仅存储的 mod名.zipmod。\n"
            "   要求 FBX 的 ImportedFrame 首项为 Armature，每个 ImportedMesh 为单材质（最多 5 个）；输出目录需为空。\n"
            "   来源可选：直接指定 FBX + 贴图（多张用 ; 按 ImportedMesh 顺序分隔，单张可复用），或 .blend + 衣物名称自动拆分提取。\n"
            "   所有路径输入支持正斜杠 /、反斜杠 \\、引号和相对路径。\n\n"
            "通用操作：替换 manifest.xml 的 guid/name/author 为 modName；CSV 的 ID 设为日期时间种子随机数，\n"
            "Name/MainData/ThumbTex 设为 modName，MainAB 设为 chara/{modName}.unity3d；重命名 .unity3d 文件。"
        )
        QMessageBox.information(self, "使用说明", text)


def main() -> int:
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()

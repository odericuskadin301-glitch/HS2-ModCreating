"""HS2 Mod 工具集入口（初始界面整合模板填写与 Blender 蒙皮预处理）。"""

from __future__ import annotations

import sys
import traceback

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from ui import MainWindow


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("HS2 Mod 工具集")
    window = MainWindow()
    window.show()

    def excepthook(exc_type, exc_value, exc_tb):
        detail = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        QMessageBox.critical(window, "未预期的错误", detail)

    sys.excepthook = excepthook
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

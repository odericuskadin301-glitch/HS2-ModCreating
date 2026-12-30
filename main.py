"""HS2 Mod 工具集入口（BA 风格 HTML/CSS/JS 前端 + QWebEngine 桌面外殼）。

後端仍為純 Python；本檔只負責：
- 啟動 QApplication 與本機 127.0.0.1 靜態 HTTP 服務（ES 模組與點擊光效需 HTTP）
- 建立 QWebEngineView + QWebChannel 註冊 Bridge
- 保留全域例外處理，避免未預期錯誤直接崩潰
"""

from __future__ import annotations

import functools
import http.server
import socketserver
import sys
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QIcon
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMessageBox

from bridge import Bridge

WEB_DIR = Path(__file__).resolve().parent / "web"


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass


class _ReuseTCPServer(socketserver.TCPServer):
    allow_reuse_address = True


def _start_server(root: Path) -> tuple[_ReuseTCPServer, int]:
    handler = functools.partial(_QuietHandler, directory=str(root))
    server = _ReuseTCPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, server.server_address[1]


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("HS2 Mod 工具集")
    app_icon = QIcon(str(WEB_DIR / "assets" / "app-icon.ico"))
    app.setWindowIcon(app_icon)

    server, port = _start_server(WEB_DIR)
    bridge = Bridge()
    channel = QWebChannel()
    channel.registerObject("bridge", bridge)

    view = QWebEngineView()
    view.setWindowIcon(app_icon)
    view.setWindowTitle("HS2 Mod 工具集")
    view.setMinimumSize(980, 740)
    view.resize(1180, 860)
    view.page().setWebChannel(channel)
    view.load(QUrl(f"http://127.0.0.1:{port}/index.html"))
    view.show()

    def excepthook(exc_type, exc_value, exc_tb):
        detail = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        QMessageBox.critical(view, "未预期的错误", detail)

    sys.excepthook = excepthook
    try:
        return app.exec()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())

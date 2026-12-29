"""持久化用户设置（与 style.py 共用同一 QSettings 组织/应用名）。"""

from __future__ import annotations

from PySide6.QtCore import QSettings

_ORG = "HS2ModTool"
_APP = "HS2ModTool"
SB3U_KEY = "sb3u_path"


def get_sb3u_path() -> str:
    """读取设置中的 SB3U 工具路径（SB3UtilityScript.exe）。"""
    value = QSettings(_ORG, _APP).value(SB3U_KEY, "")
    return str(value or "").strip()


def set_sb3u_path(path: str) -> None:
    settings = QSettings(_ORG, _APP)
    settings.setValue(SB3U_KEY, (path or "").strip())
    settings.sync()

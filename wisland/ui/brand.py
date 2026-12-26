# -*- coding: utf-8 -*-
"""应用图标：W 字岛（品牌蓝圆角方 + 白色 W，峰顶悬一颗胶囊）。

优先用 data/wisland.ico（本地可替换），没有就用随代码内置的 wisland/assets/wisland.ico。"""
from pathlib import Path

from PySide6 import QtGui

BUNDLED_ICON = Path(__file__).resolve().parent.parent / "assets" / "wisland.ico"


def icon_path() -> str:
    from ..core.config import DATA_DIR
    for p in (DATA_DIR / "wisland.ico", BUNDLED_ICON):
        if p.is_file():
            return str(p)
    return ""


def app_icon() -> QtGui.QIcon:
    p = icon_path()
    return QtGui.QIcon(p) if p else QtGui.QIcon()
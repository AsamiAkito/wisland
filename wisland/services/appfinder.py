# -*- coding: utf-8 -*-
"""给启动器「添加应用」用的应用发现：正在运行的程序、开始菜单里装好的程序，以及配置列表的增删。

- running_apps(windows)  当前有窗口的程序（按 exe 去重），名称取文件版本信息里的「文件说明」
- start_menu_apps()      扫描开始菜单 .lnk，解析到 exe（可放后台线程）
- resolve_lnk(path)      .lnk -> 目标 exe（解析不了就原样返回）
- add_item / remove_at   启动器列表的纯函数增删（按路径去重）
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes as W
from pathlib import Path

# 没有可直接启动的 exe 或不值得出现在「运行中」里的系统外壳进程
_SKIP_EXE = {"applicationframehost.exe", "textinputhost.exe", "systemsettings.exe", "searchhost.exe",
             "startmenuexperiencehost.exe", "shellexperiencehost.exe", "lockapp.exe"}
# 开始菜单里的卸载 / 说明类快捷方式
_SKIP_NAME = ("uninstall", "卸载", "readme", "read me", "release notes", "documentation", "帮助", "help",
              "说明", "license", "website", "官网")


def norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.expandvars(str(path or "")))).replace("\\", "/")


# ---------------------------------------------------------------- 文件说明（版本信息）
try:
    _ver = ctypes.WinDLL("version")
    _ver.GetFileVersionInfoSizeW.argtypes = [W.LPCWSTR, ctypes.POINTER(W.DWORD)]
    _ver.GetFileVersionInfoSizeW.restype = W.DWORD
    _ver.GetFileVersionInfoW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p]
    _ver.GetFileVersionInfoW.restype = W.BOOL
    _ver.VerQueryValueW.argtypes = [ctypes.c_void_p, W.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                    ctypes.POINTER(W.UINT)]
    _ver.VerQueryValueW.restype = W.BOOL
except Exception:  # noqa: BLE001
    _ver = None


def file_description(path: str) -> str:
    """exe 的「文件说明」（资源管理器属性里看到的名字，如 Google Chrome）；取不到返回空串。"""
    if _ver is None or not path:
        return ""
    try:
        size = _ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not _ver.GetFileVersionInfoW(path, 0, size, buf):
            return ""
        lp, n = ctypes.c_void_p(), W.UINT()
        if not _ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(lp), ctypes.byref(n)) or n.value < 4:
            return ""
        lang, cp = ctypes.cast(lp, ctypes.POINTER(ctypes.c_ushort * 2)).contents
        sub = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\FileDescription"
        if not _ver.VerQueryValueW(buf, sub, ctypes.byref(lp), ctypes.byref(n)) or not n.value or not lp.value:
            return ""
        return ctypes.wstring_at(lp.value).strip()
    except Exception:  # noqa: BLE001
        return ""


_names: dict[str, str] = {}


def display_name(path: str) -> str:
    """优先用「文件说明」；取不到或太长（常带公司名 / 版本说明）时用文件名。按路径缓存。"""
    key = norm(path)
    if key not in _names:
        desc = file_description(path)
        _names[key] = desc if desc and len(desc) <= 28 else Path(path).stem
    return _names[key]


# ---------------------------------------------------------------- 运行中的程序
def running_apps(windows) -> list[dict]:
    out, seen = [], set()
    for w in windows.list_windows(icons=False):     # 只要程序路径，不去取窗口图标（慢）
        path = w.get("path") or ""
        exe = (w.get("exe") or "").lower()
        if not path or exe in _SKIP_EXE or "\\windowsapps\\" in path.lower() or not os.path.isfile(path):
            continue
        key = norm(path)
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": display_name(path), "path": path.replace("\\", "/"), "title": w.get("title") or ""})
    out.sort(key=lambda a: a["name"].casefold())
    return out


# ---------------------------------------------------------------- 开始菜单
def resolve_lnk(path: str) -> str:
    from PySide6 import QtCore
    if not str(path).lower().endswith(".lnk"):
        return path
    target = QtCore.QFileInfo(str(path)).symLinkTarget()
    return target or path


def start_menu_roots() -> list[Path]:
    roots = []
    for var in ("ProgramData", "APPDATA"):
        base = os.environ.get(var)
        if base:
            roots.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return roots


def _skip_name(name: str) -> bool:
    low = name.lower()
    return any(w in low for w in _SKIP_NAME)


def start_menu_apps() -> list[dict]:
    out, seen = [], set()
    for root in start_menu_roots():
        if not root.is_dir():
            continue
        for lnk in root.rglob("*.lnk"):
            name = lnk.stem
            if _skip_name(name):
                continue
            target = resolve_lnk(str(lnk))
            if not target.lower().endswith(".exe") or not os.path.isfile(target):
                continue
            if "\\installer\\{" in target.lower().replace("/", "\\"):
                continue      # MSI 安装缓存里的图标占位 exe，不是真正的程序
            if _skip_name(Path(target).stem):
                continue
            key = norm(target)
            if key in seen:
                continue
            seen.add(key)
            out.append({"name": name, "path": target.replace("\\", "/")})
    out.sort(key=lambda a: a["name"].casefold())
    return out


# ---------------------------------------------------------------- 启动器列表增删
def make_item(app: dict) -> dict:
    item = {"name": app.get("name") or Path(app["path"]).stem, "path": app["path"]}
    if str(app["path"]).lower().endswith(".exe"):
        item["exe"] = os.path.basename(app["path"])
    return item


def add_item(items: list, app: dict) -> tuple[list, bool]:
    """返回 (新列表, 是否真的添加了)；同一路径已在列表里则不重复添加。"""
    items = list(items or [])
    key = norm(app["path"])
    if any(norm(i.get("path", "")) == key for i in items):
        return items, False
    items.append(make_item(app))
    return items, True


def remove_at(items: list, index: int) -> list:
    items = list(items or [])
    if 0 <= index < len(items):
        del items[index]
    return items

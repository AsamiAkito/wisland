"""置顶保持：前台窗口切换时重新声明灵动岛的 TOPMOST 层级。

不轮询：用 SetWinEventHook(EVENT_SYSTEM_FOREGROUND) 事件驱动，
回调在安装它的线程（Qt 主线程，消息循环会泵送）上执行。
"""
from __future__ import annotations

import ctypes
import os
import sys
import traceback
from ctypes import wintypes as W

from PySide6 import QtCore

EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0000
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_NOOWNERZORDER = 0x0200
_SWP_FLAGS = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER

_WINEVENTPROC = ctypes.WINFUNCTYPE(None, W.HANDLE, W.DWORD, W.HWND, W.LONG, W.LONG, W.DWORD, W.DWORD)


class _Win32:
    """对 user32 的薄封装；测试时整体替换。"""

    def __init__(self) -> None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.SetWinEventHook.restype = W.HANDLE
        u.SetWinEventHook.argtypes = [W.DWORD, W.DWORD, W.HMODULE, _WINEVENTPROC,
                                      W.DWORD, W.DWORD, W.DWORD]
        u.UnhookWinEvent.restype = W.BOOL
        u.UnhookWinEvent.argtypes = [W.HANDLE]
        u.SetWindowPos.restype = W.BOOL
        u.SetWindowPos.argtypes = [W.HWND, W.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, W.UINT]
        u.GetWindowThreadProcessId.restype = W.DWORD
        u.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
        self._u = u

    def set_hook(self, cb) -> int:
        return self._u.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND,
                                       None, cb, 0, 0, WINEVENT_OUTOFCONTEXT)

    def unhook(self, h) -> None:
        self._u.UnhookWinEvent(h)

    def set_window_pos(self, hwnd, after, x, y, cx, cy, flags) -> bool:
        return bool(self._u.SetWindowPos(hwnd, after, x, y, cx, cy, flags))

    def window_pid(self, hwnd) -> int:
        pid = W.DWORD(0)
        self._u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)


class TopmostKeeper:
    """前台窗口属于其他进程时，不抢焦点地把岛重新置于最顶层。

    hwnd_getter: 返回灵动岛 HWND 的可调用对象
    should_raise: 返回 bool；岛可见且未因全屏隐藏时为 True
    """

    def __init__(self, hwnd_getter, should_raise, win32=None, own_pid: int | None = None,
                 delays=(50, 300), scheduler=None) -> None:
        self._hwnd_getter = hwnd_getter
        self._should_raise = should_raise
        self._w = win32 if win32 is not None else _Win32()
        self._own_pid = own_pid if own_pid is not None else os.getpid()
        self._delays = tuple(delays)
        # scheduler(delay_ms, fn)；默认用 Qt 单次定时器，测试可注入同步版本
        self._schedule = scheduler or (lambda ms, fn: QtCore.QTimer.singleShot(ms, fn))
        self._hook = None
        self._cb = None  # 持有回调引用，避免被 GC

    # ---- 安装 / 卸载 ----
    def start(self) -> bool:
        if self._hook:
            return True
        self._cb = _WINEVENTPROC(self._on_event)
        self._hook = self._w.set_hook(self._cb) or None
        if not self._hook:
            self._cb = None
        return bool(self._hook)

    def stop(self) -> None:
        if self._hook:
            try:
                self._w.unhook(self._hook)
            except Exception:  # noqa: BLE001
                pass
        self._hook = None
        self._cb = None

    # ---- 决策逻辑 ----
    def _on_event(self, hook, event, hwnd, id_obj, id_child, tid, ts) -> None:
        try:
            self.on_foreground(hwnd)
        except Exception:  # noqa: BLE001  回调里不能抛异常
            traceback.print_exc()

    def on_foreground(self, fg_hwnd) -> bool:
        """前台窗口变化；满足条件则安排延迟置顶，返回是否已安排。"""
        if not fg_hwnd or not self._should_raise():
            return False
        if self._w.window_pid(fg_hwnd) in (0, self._own_pid):
            return False  # 自己进程的菜单/弹窗同为置顶，不能压到它们上面
        for ms in self._delays:
            self._schedule(ms, self._raise)
        return True

    def _raise(self) -> None:
        # 延迟期间状态可能已变（全屏隐藏、已隐藏），执行前再判断一次
        if not self._should_raise():
            return
        hwnd = self._hwnd_getter()
        if hwnd:
            self._w.set_window_pos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, _SWP_FLAGS)


if sys.platform != "win32":  # pragma: no cover
    raise ImportError("zorder 仅支持 Windows")

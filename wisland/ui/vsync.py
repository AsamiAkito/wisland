# -*- coding: utf-8 -*-
"""跟显示器垂直同步（vblank）对齐的帧时钟。

普通 QTimer 每 16ms 出一帧，和显示器刷新不同步：在 180Hz 屏上 16ms = 2.88 个刷新周期，
大多数帧停留 3 次刷新、隔几帧又只停 2 次，动画忽快忽慢（120Hz 屏上同理）。这里用后台线程等待显示器的 vblank
（D3DKMTWaitForVerticalBlankEvent，与 Chromium 相同的做法），每 N 个 vblank 让主线程出一帧：
120Hz 下 N=2、180Hz 下 N=3 → 均匀的 60fps；空闲时 N 翻倍 → 30fps。帧数不变，只是节奏均匀，不增加 CPU。

接口模仿本项目用到的那部分 QTimer（timeout / start / stop / isActive / interval / setInterval），
打不开显卡适配器（远程桌面、虚拟显示器等）时自动退回普通 QTimer。
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes as W

from PySide6 import QtCore

MONITOR_DEFAULTTONEAREST = 2


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", W.DWORD), ("HighPart", W.LONG)]


class _OPENADAPTERFROMHDC(ctypes.Structure):
    _fields_ = [("hDc", W.HDC), ("hAdapter", W.UINT), ("AdapterLuid", _LUID), ("VidPnSourceId", W.UINT)]


class _WAITFORVBLANK(ctypes.Structure):
    _fields_ = [("hAdapter", W.UINT), ("hDevice", W.UINT), ("VidPnSourceId", W.UINT)]


class _CLOSEADAPTER(ctypes.Structure):
    _fields_ = [("hAdapter", W.UINT)]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD),
                ("szDevice", W.WCHAR * 32)]


class _Vblank:
    """打开某个显示器所在的显卡输出，阻塞等待它的下一次 vblank。只在后台线程里用。"""

    def __init__(self):
        self._gdi = ctypes.WinDLL("gdi32")
        self._u32 = ctypes.WinDLL("user32")
        g, u = self._gdi, self._u32
        g.CreateDCW.restype = W.HDC
        g.CreateDCW.argtypes = [W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, ctypes.c_void_p]
        g.DeleteDC.argtypes = [W.HDC]
        g.D3DKMTOpenAdapterFromHdc.restype = W.LONG
        g.D3DKMTOpenAdapterFromHdc.argtypes = [ctypes.POINTER(_OPENADAPTERFROMHDC)]
        g.D3DKMTWaitForVerticalBlankEvent.restype = W.LONG
        g.D3DKMTWaitForVerticalBlankEvent.argtypes = [ctypes.POINTER(_WAITFORVBLANK)]
        g.D3DKMTCloseAdapter.restype = W.LONG
        g.D3DKMTCloseAdapter.argtypes = [ctypes.POINTER(_CLOSEADAPTER)]
        u.MonitorFromWindow.restype = W.HMONITOR
        u.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
        u.GetMonitorInfoW.restype = W.BOOL
        u.GetMonitorInfoW.argtypes = [W.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)]
        self.device = ""
        self._wait = None

    def device_of(self, hwnd: int) -> str:
        hm = self._u32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        mi = _MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if not hm or not self._u32.GetMonitorInfoW(hm, ctypes.byref(mi)):
            return ""
        return mi.szDevice

    def open(self, device: str) -> bool:
        self.close()
        if not device:
            return False
        hdc = self._gdi.CreateDCW(None, device, None, None)
        if not hdc:
            return False
        try:
            oa = _OPENADAPTERFROMHDC(hDc=hdc)
            if self._gdi.D3DKMTOpenAdapterFromHdc(ctypes.byref(oa)) != 0:
                return False
        finally:
            self._gdi.DeleteDC(hdc)
        self._wait = _WAITFORVBLANK(hAdapter=oa.hAdapter, hDevice=0, VidPnSourceId=oa.VidPnSourceId)
        self.device = device
        return True

    def wait(self) -> bool:
        """阻塞到下一次 vblank（ctypes 调用期间释放 GIL）。"""
        return self._wait is not None and self._gdi.D3DKMTWaitForVerticalBlankEvent(ctypes.byref(self._wait)) == 0

    def close(self):
        if self._wait is not None:
            self._gdi.D3DKMTCloseAdapter(ctypes.byref(_CLOSEADAPTER(hAdapter=self._wait.hAdapter)))
        self._wait = None
        self.device = ""


class FrameClock(QtCore.QObject):
    """对齐 vblank 的帧时钟；不可用时内部改用 QTimer。timeout 总在主线程触发。"""
    timeout = QtCore.Signal()
    _vtick = QtCore.Signal()                 # 后台线程 → 主线程
    _fallback = QtCore.Signal()

    def __init__(self, parent=None, hwnd_getter=None, use_vsync: bool = True):
        super().__init__(parent)
        self._interval = 16
        self._active = False
        self._timer = QtCore.QTimer(self)
        self._timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self._timer.setInterval(self._interval)
        self._timer.timeout.connect(self.timeout)
        self._hwnd_getter = hwnd_getter
        self._vsync = bool(use_vsync and hwnd_getter is not None)
        self._run = threading.Event()        # 有动画时置位；空闲时线程不等 vblank
        self._pending = False                # 已发出、主线程还没处理的一帧（主线程慢时丢帧，不排队）
        self._stop = False
        self.period = 1 / 60                 # 实测的 vblank 间隔（秒）
        self._vtick.connect(self._on_vtick, QtCore.Qt.ConnectionType.QueuedConnection)
        self._fallback.connect(self._use_timer, QtCore.Qt.ConnectionType.QueuedConnection)
        self._hwnd = 0                       # 主线程取好再交给后台线程：后台线程不能碰 Qt 控件
        self._got_tick = False
        self._watchdog = QtCore.QTimer(self, singleShot=True, interval=250, timeout=self._check_alive)
        self._thread = None
        if self._vsync:
            self._thread = threading.Thread(target=self._loop, name="wisland-vsync", daemon=True)
            self._thread.start()

    # ---- QTimer 兼容接口 ----
    def interval(self) -> int:
        return self._interval

    def setInterval(self, ms: int):
        self._interval = int(ms)
        if not self._vsync and self._timer.interval() != self._interval:
            self._timer.setInterval(self._interval)

    def isActive(self) -> bool:
        return self._active

    def start(self):
        self._active = True
        if self._vsync:
            try:
                self._hwnd = int(self._hwnd_getter()) if self._hwnd_getter else 0
            except Exception:  # noqa: BLE001
                self._hwnd = 0
            self._got_tick = False
            self._watchdog.start()
            self._run.set()
        else:
            self._timer.start()

    def stop(self):
        self._active = False
        self._run.clear()
        self._timer.stop()
        self._watchdog.stop()

    def shutdown(self):
        self._stop = True
        self._run.set()
        self.stop()

    @property
    def vsync(self) -> bool:
        return self._vsync

    # ---- 主线程 ----
    def _check_alive(self):
        """看门狗：启动 250ms 内一帧都没来，说明等不到 vblank，立刻退回 QTimer，绝不让动画停住。"""
        if self._active and self._vsync and not self._got_tick:
            self._use_timer()

    def _on_vtick(self):
        self._pending = False
        self._got_tick = True
        if self._active and self._vsync:
            self.timeout.emit()

    def _use_timer(self):
        """vblank 不可用：换成普通 QTimer，状态保持不变。"""
        if not self._vsync:
            return
        self._vsync = False
        self._stop = True                    # 让后台线程退出，不再和 QTimer 一起空转
        self._run.set()
        self._timer.setInterval(self._interval)
        if self._active:
            self._timer.start()

    # ---- 后台线程 ----
    def _divisor(self) -> int:
        return max(1, round(self._interval / 1000 / self.period))

    def _loop(self):
        try:
            vb = _Vblank()
        except Exception:  # noqa: BLE001
            self._fallback.emit()
            return
        count = 0
        fails = 0
        last = None
        measured = False
        checked = 0.0
        while not self._stop:
            if not self._run.is_set():
                last = None
                self._run.wait()
                continue
            now = time.perf_counter()
            if now - checked > 1.0 or not vb.device:      # 灵动岛可能被拖到了另一块屏
                checked = now
                try:
                    dev = vb.device_of(self._hwnd)      # hwnd 为 0 时取主显示器
                except Exception:  # noqa: BLE001
                    dev = ""
                if dev and dev != vb.device and not vb.open(dev):
                    fails += 1
            if not vb.wait():
                fails += 1
                if fails >= 5:
                    vb.close()
                    self._fallback.emit()
                    return
                time.sleep(0.016)
                continue
            fails = 0
            t = time.perf_counter()
            if last is not None and 0.002 < t - last < 0.05:
                if not measured:
                    self.period, measured = t - last, True             # 首次测量直接采用
                else:
                    self.period += (t - last - self.period) * 0.05     # 之后平滑估计刷新周期
            last = t
            if not measured:
                continue                                               # 周期未知前不出帧，免得按 60Hz 估算出错
            count += 1
            if count >= self._divisor():
                count = 0
                if not self._pending and self._run.is_set():
                    self._pending = True
                    self._vtick.emit()
        vb.close()

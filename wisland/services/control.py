# -*- coding: utf-8 -*-
"""控制中心用到的系统能力：输入法状态 / 切换、Windows 电源模式（性能）与电池状态。"""
from __future__ import annotations

import ctypes
import os
import traceback
import uuid
import winreg
from ctypes import wintypes as W

from PySide6 import QtCore

_SELF_PID = os.getpid()

# ---------------------------------------------------------------------- Win32
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_u32.GetForegroundWindow.restype = W.HWND
_u32.IsWindow.argtypes = [W.HWND]
_u32.IsWindow.restype = W.BOOL
_u32.IsWindowVisible.argtypes = [W.HWND]
_u32.IsWindowVisible.restype = W.BOOL
_u32.SetForegroundWindow.argtypes = [W.HWND]
_u32.SetForegroundWindow.restype = W.BOOL
_u32.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
_u32.GetWindowThreadProcessId.restype = W.DWORD
_u32.GetKeyboardLayout.argtypes = [W.DWORD]
_u32.GetKeyboardLayout.restype = ctypes.c_void_p
_u32.SendMessageTimeoutW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT,
                                     ctypes.POINTER(ctypes.c_size_t)]
_u32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
_u32.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
_u32.PostMessageW.restype = W.BOOL
_u32.LoadKeyboardLayoutW.argtypes = [W.LPCWSTR, W.UINT]
_u32.LoadKeyboardLayoutW.restype = ctypes.c_void_p
_u32.keybd_event.argtypes = [W.BYTE, W.BYTE, W.DWORD, ctypes.c_size_t]

try:
    _imm = ctypes.WinDLL("imm32")
    _imm.ImmGetDefaultIMEWnd.argtypes = [W.HWND]
    _imm.ImmGetDefaultIMEWnd.restype = W.HWND
except OSError:  # pragma: no cover
    _imm = None

WM_INPUTLANGCHANGEREQUEST = 0x0050
WM_IME_CONTROL = 0x0283
IMC_GETCONVERSIONMODE = 0x0001
IMC_GETOPENSTATUS = 0x0005
IME_CMODE_NATIVE = 0x0001
KLF_ACTIVATE = 0x00000001
VK_SHIFT = 0x10
KEYEVENTF_KEYUP = 0x0002
SMTO_ABORTIFHUNG = 0x0002

# KLID → 友好名称（只列常见；其余用注册表的 Layout Text）
_LAYOUT_NAMES = {
    "00000804": "微软拼音",
    "00000404": "繁体中文",
    "00000409": "英语 (美国)",
    "00000809": "英语 (英国)",
    "00000411": "日语",
    "00000412": "韩语",
}
_LANG_NAMES = {
    0x0804: "微软拼音", 0x0404: "繁体中文", 0x0409: "英语 (美国)", 0x0809: "英语 (英国)",
    0x0411: "日语", 0x0412: "韩语", 0x0407: "德语", 0x040C: "法语", 0x0419: "俄语",
}


def _registry_layout_text(klid: str) -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\Keyboard Layouts\\" + klid) as k:
            return str(winreg.QueryValueEx(k, "Layout Text")[0] or "").strip()
    except OSError:
        return ""


class InputMethodService(QtCore.QObject):
    """当前前台窗口的输入法（键盘布局 + 中 / 英状态）。

    changed(dict)：{klid, lang, name, chinese, zh, supported}
      chinese=True  当前是中文输入法；zh=True 表示中文模式（否则英文模式）

    点击灵动岛后前台窗口会变成 Wisland 自己，所以这里只跟踪「外部前台窗口」：
    一直在后台记住最后一个外部前台窗口（_ext_hwnd），当前台是 Wisland 时就读 / 操作它。
    """

    changed = QtCore.Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state: dict = {"klid": "", "lang": 0, "name": "", "chinese": False, "zh": False, "supported": False}
        self._last = None
        self._layouts: list[tuple[str, str, int]] | None = None
        self._ext_hwnd = 0
        self._watch = QtCore.QTimer(self)
        self._watch.setInterval(700)
        self._watch.timeout.connect(self._watch_fg)

    # ---------------- 外部前台窗口跟踪 ----------------
    def start(self):
        self._watch.start()

    def stop(self):
        self._watch.stop()

    @staticmethod
    def _is_self(hwnd: int) -> bool:
        pid = W.DWORD(0)
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value == _SELF_PID

    def _fg_external(self) -> int:
        """当前前台窗口；如果前台是 Wisland 自己（灵动岛 / 菜单）就返回 0。"""
        hwnd = _u32.GetForegroundWindow() or 0
        if not hwnd or not _u32.IsWindow(hwnd) or self._is_self(hwnd):
            return 0
        return hwnd

    def _watch_fg(self):
        fg = self._fg_external()
        if fg:
            self._ext_hwnd = fg

    def _target_hwnd(self) -> int:
        """要读取 / 切换的窗口：外部前台窗口，否则用上次记住的外部窗口。"""
        fg = self._fg_external()
        if fg:
            self._ext_hwnd = fg
            return fg
        h = self._ext_hwnd or 0
        if h and _u32.IsWindow(h) and _u32.IsWindowVisible(h):
            return h
        return 0

    # ---------------- 已安装的输入法（HKCU\Keyboard Layout\Preload） ----------------
    def _installed(self) -> list[tuple[str, str, int]]:
        if self._layouts is not None:
            return self._layouts
        items: list[tuple[int, str]] = []
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Keyboard Layout\Preload") as k:
                i = 0
                while True:
                    try:
                        n, v, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        items.append((int(n), str(v).strip().upper()))
                    except ValueError:
                        pass
        except OSError:
            items = []
        items.sort(key=lambda t: t[0])
        out: list[tuple[str, str, int]] = []
        seen = set()
        for _, klid in items:
            if not klid or klid in seen:
                continue
            seen.add(klid)
            try:
                lang = int(klid, 16) & 0xFFFF
            except ValueError:
                lang = 0
            name = _LAYOUT_NAMES.get(klid) or _LANG_NAMES.get(lang) or _registry_layout_text(klid) or klid
            out.append((klid, name, lang))
        self._layouts = out
        return out

    def installed_layouts(self) -> list[dict]:
        return [{"klid": k, "name": n, "lang": l} for k, n, l in self._installed()]

    def reload_layouts(self):
        self._layouts = None

    # ---------------- 读取状态 ----------------
    def _ime_flags(self, hwnd: int) -> tuple[bool, bool, bool]:
        """读默认 IME 窗口的 (open 已取到, open 状态, conversion 模式)。"""
        if _imm is None or not hwnd:
            return False, False, False
        try:
            ime = _imm.ImmGetDefaultIMEWnd(hwnd)
            if not ime:
                return False, False, False
            res = ctypes.c_size_t(0)
            ok_open = bool(_u32.SendMessageTimeoutW(ime, WM_IME_CONTROL, IMC_GETOPENSTATUS, 0,
                                                    SMTO_ABORTIFHUNG, 80, ctypes.byref(res)))
            open_on = bool(res.value) if ok_open else False
            res2 = ctypes.c_size_t(0)
            ok_conv = bool(_u32.SendMessageTimeoutW(ime, WM_IME_CONTROL, IMC_GETCONVERSIONMODE, 0,
                                                    SMTO_ABORTIFHUNG, 80, ctypes.byref(res2)))
            native = bool(res2.value & IME_CMODE_NATIVE) if ok_conv else False
            return ok_open, open_on, native
        except Exception:  # noqa: BLE001
            return False, False, False

    def refresh(self) -> dict:
        st = {"klid": "", "lang": 0, "name": "", "chinese": False, "zh": False,
              "supported": bool(self._installed())}
        try:
            hwnd = self._target_hwnd()
            if hwnd:
                tid = _u32.GetWindowThreadProcessId(hwnd, None)
                hkl = int(_u32.GetKeyboardLayout(tid) or 0)
                lang = hkl & 0xFFFF
                chinese = (lang & 0x3FF) == 0x04
                match = None
                for klid, name, llang in self._installed():
                    if llang == lang:
                        match = (klid, name)
                        break
                st.update(lang=lang, chinese=chinese,
                          klid=match[0] if match else "",
                          name=(match[1] if match else (_LANG_NAMES.get(lang) or (f"键盘 {lang:04X}" if lang else ""))))
                if chinese:
                    ok_open, open_on, native = self._ime_flags(hwnd)
                    st["zh"] = open_on if ok_open else native
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        self.state = st
        key = (st["klid"], st["lang"], st["name"], st["chinese"], st["zh"], st["supported"])
        if key != self._last:
            self._last = key
            self.changed.emit(dict(st))
        return st

    # ---------------- 切换 ----------------
    def toggle_zh(self, delay_ms: int = 140):
        """轻按一下 Shift：微软拼音 / 搜狗等默认用它切换中 / 英。

        延后一点再发（等弹出菜单关闭）；如果前台是 Wisland 自己，先把焦点还给上次那个窗口。
        """
        def send():
            target = self._target_hwnd()
            if target and self._fg_external() != target:
                try:
                    _u32.SetForegroundWindow(target)
                except Exception:  # noqa: BLE001
                    pass
                QtCore.QTimer.singleShot(70, self._press_shift)
            else:
                self._press_shift()
        QtCore.QTimer.singleShot(max(0, int(delay_ms)), send)

    def _press_shift(self):
        try:
            _u32.keybd_event(VK_SHIFT, 0, 0, 0)
            QtCore.QTimer.singleShot(30, lambda: _u32.keybd_event(VK_SHIFT, 0, KEYEVENTF_KEYUP, 0))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return
        QtCore.QTimer.singleShot(260, self.refresh)
        QtCore.QTimer.singleShot(700, self.refresh)
        QtCore.QTimer.singleShot(1300, self.refresh)

    def set_layout(self, klid: str):
        """切到另一个输入法：给目标窗口发 WM_INPUTLANGCHANGEREQUEST（必要时先把焦点还给它）。"""
        try:
            target = self._target_hwnd()
            hkl = _u32.LoadKeyboardLayoutW(str(klid), KLF_ACTIVATE)
            if target and hkl:
                if self._fg_external() != target:
                    try:
                        _u32.SetForegroundWindow(target)
                    except Exception:  # noqa: BLE001
                        pass
                _u32.PostMessageW(target, WM_INPUTLANGCHANGEREQUEST, 0, int(hkl))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        QtCore.QTimer.singleShot(260, self.refresh)
        QtCore.QTimer.singleShot(850, self.refresh)


# ======================================================================
# 电源模式（Windows「电源模式」叠加方案）+ 电池
# ======================================================================
_OVERLAY_GUIDS = {
    "performance": "ded574b5-45a0-4f42-8737-46345c09c238",
    "efficiency": "961cc777-2547-4f9d-8174-7d86181b8a7a",
    "balanced": "00000000-0000-0000-0000-000000000000",
}
POWER_MODES = [
    ("efficiency", "最佳能效", "省电优先，续航更长"),
    ("balanced", "平衡", "性能与功耗自动调节"),
    ("performance", "最佳性能", "优先保证流畅度"),
]


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


def _make_guid(s: str) -> _GUID:
    g = _GUID()
    u = uuid.UUID(s)
    g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
    g.Data4 = (ctypes.c_ubyte * 8)(*u.bytes[8:])
    return g


def _guid_key(g: _GUID) -> str:
    return "{:08X}-{:04X}-{:04X}-{}-{}".format(
        g.Data1, g.Data2, g.Data3, bytes(g.Data4[:2]).hex().upper(), bytes(g.Data4[2:]).hex().upper())


_MODE_BY_GUID = {v.upper(): k for k, v in _OVERLAY_GUIDS.items()}


class PowerService(QtCore.QObject):
    """Windows 电源模式（设置 → 电源和电池 → 电源模式）与电池状态。

    changed(dict)：{mode, supported, percent, plugged}
      mode ∈ performance / balanced / efficiency / unknown
    """

    changed = QtCore.Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lib = None
        try:
            self._lib = ctypes.WinDLL("powrprof")
        except OSError:
            self._lib = None
        self._supported = bool(self._lib is not None
                               and hasattr(self._lib, "PowerGetActualOverlayScheme")
                               and hasattr(self._lib, "PowerSetActiveOverlayScheme"))
        self.state: dict = {"mode": "unknown", "supported": self._supported, "percent": None, "plugged": None}
        self._last = None

    def _actual_mode(self) -> str | None:
        if not self._supported:
            return None
        try:
            g = _GUID()
            if self._lib.PowerGetActualOverlayScheme(ctypes.byref(g)) == 0:
                return _MODE_BY_GUID.get(_guid_key(g).upper(), "unknown")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        return None

    def refresh(self) -> dict:
        st = dict(self.state)
        st["supported"] = self._supported
        mode = self._actual_mode()
        if mode is not None:
            st["mode"] = mode
        try:
            import psutil
            b = psutil.sensors_battery()
            if b is not None:
                st["percent"] = int(round(b.percent))
                st["plugged"] = bool(b.power_plugged)
            else:
                st["percent"] = None
                st["plugged"] = None
        except Exception:  # noqa: BLE001
            st["percent"] = None
            st["plugged"] = None
        self.state = st
        key = (st["mode"], st["supported"], st["percent"], st["plugged"])
        if key != self._last:
            self._last = key
            self.changed.emit(dict(st))
        return st

    def set_mode(self, mode: str) -> bool:
        gid = _OVERLAY_GUIDS.get(mode)
        if not self._supported or not gid:
            return False
        try:
            g = _make_guid(gid)
            ok = self._lib.PowerSetActiveOverlayScheme(ctypes.byref(g)) == 0
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            ok = False
        QtCore.QTimer.singleShot(350, self.refresh)
        QtCore.QTimer.singleShot(1100, self.refresh)
        return ok
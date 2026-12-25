# -*- coding: utf-8 -*-
"""荣耀电脑管家「性能模式」（智能模式 / 高能模式）接入。

底层用荣耀自带的 PerfModeSdk.dll（C:\\Program Files\\Honor\\MagicAnimation\\PerfModeSdk.dll，
就是 Magic 顶部栏电池浮窗用的那套接口）：
    PerfMode_GetCurrentMode(int*) -> 0 成功；mode: 0=智能模式 1=高能模式
    PerfMode_SetMode(int)         -> 0 成功
SDK 内部调用 root\\WMI 的 OEM WMI 方法（BIOS 的 TurboMode），只有管理员权限才调得动：
    * Wisland 自己以管理员身份运行时，直接在本进程里调用 SDK；
    * 普通权限运行时，通过常驻的管理员助手进程（计划任务 WislandHonorPerfHelper 启动
      wisland/services/honor_perf_helper.py）用 data/honor_bridge 下的 json 文件转达请求。
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import threading
import time
import traceback
from pathlib import Path

from PySide6 import QtCore

ROOT = Path(__file__).resolve().parents[2]
BRIDGE_DIR = ROOT / "data" / "honor_bridge"
REQ = BRIDGE_DIR / "request.json"
RESP = BRIDGE_DIR / "response.json"
ALIVE = BRIDGE_DIR / "alive.txt"
TASK_NAME = "WislandHonorPerfHelper"

# mode 值 → 名称（来自 PerfModeSdk 内部字符串 smart/high(turbo)）
HONOR_MODES = [
    (0, "智能模式", "自动调节性能与功耗"),
    (1, "高能模式", "释放满血性能"),
]
HONOR_LABEL = {k: label for k, label, _ in HONOR_MODES}

# PerfModeSdk 返回值（负数为错误）
_RET_TEXT = {
    -1: "参数错误",
    -2: "当前机型不支持",
    -3: "机型受限",
    -4: "未接通电源",
    -5: "电量过低",
    -6: "WMI 调用失败（需要管理员权限）或 BIOS 不支持",
    -7: "电源适配器不支持",
}

_seq_lock = threading.Lock()
_bridge_lock = threading.RLock()          # 同一进程内所有桥调用串行（性能轮询 / 蓝牙操作共用一条通道）
_seq = int(time.time() * 10) % 10000000


def _next_seq() -> int:
    global _seq
    with _seq_lock:
        _seq += 1
        return _seq


def sdk_dir() -> Path | None:
    bases = [os.environ.get("ProgramFiles") or r"C:\Program Files"]
    if r"C:\Program Files" not in bases:
        bases.append(r"C:\Program Files")
    for base in bases:
        p = Path(base) / "Honor" / "MagicAnimation"
        if (p / "PerfModeSdk.dll").exists():
            return p
    return None


def sdk_present() -> bool:
    return sdk_dir() is not None


def is_elevated() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def ret_text(r: int) -> str:
    return _RET_TEXT.get(int(r), f"返回码 {r}")


class Sdk:
    """PerfModeSdk.dll 的薄封装（必须在有管理员权限的进程里调用才有效）。"""

    def __init__(self):
        self.dll = None
        self.err = ""
        d = sdk_dir()
        if not d:
            self.err = "未找到 PerfModeSdk.dll"
            return
        try:
            os.add_dll_directory(str(d))
            dll = ctypes.CDLL(str(d / "PerfModeSdk.dll"))
            dll.PerfMode_SetConfigDirectory.argtypes = [ctypes.c_wchar_p]
            dll.PerfMode_SetConfigDirectory.restype = ctypes.c_int
            dll.PerfMode_GetCurrentMode.argtypes = [ctypes.POINTER(ctypes.c_int)]
            dll.PerfMode_GetCurrentMode.restype = ctypes.c_int
            dll.PerfMode_SetMode.argtypes = [ctypes.c_int]
            dll.PerfMode_SetMode.restype = ctypes.c_int
            try:
                dll.PerfMode_SetConfigDirectory(str(d / "config"))
            except Exception:  # noqa: BLE001
                pass
            self.dll = dll
        except Exception as e:  # noqa: BLE001
            self.err = f"加载 PerfModeSdk 失败：{e!r}"

    def get_mode(self) -> tuple[bool, int, str]:
        if self.dll is None:
            return False, -1, self.err
        try:
            m = ctypes.c_int(-1)
            r = int(self.dll.PerfMode_GetCurrentMode(ctypes.byref(m)))
            if r == 0 and m.value >= 0:
                return True, int(m.value), ""
            return False, -1, ret_text(r)
        except Exception as e:  # noqa: BLE001
            return False, -1, repr(e)

    def set_mode(self, mode: int) -> tuple[bool, str]:
        if self.dll is None:
            return False, self.err
        try:
            r = int(self.dll.PerfMode_SetMode(int(mode)))
            return (True, "") if r == 0 else (False, ret_text(r))
        except Exception as e:  # noqa: BLE001
            return False, repr(e)


# ---------------------------------------------------------------------- 文件桥
def helper_alive(max_age: float = 6.0) -> bool:
    try:
        return (time.time() - ALIVE.stat().st_mtime) < max_age
    except OSError:
        return False


def ensure_helper() -> bool:
    """助手没在跑就尝试用计划任务把它拉起来。"""
    if helper_alive():
        return True
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        subprocess.run(["schtasks", "/run", "/tn", TASK_NAME], capture_output=True,
                       startupinfo=si, timeout=6, creationflags=0x08000000)  # CREATE_NO_WINDOW
    except Exception:  # noqa: BLE001
        return False
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if helper_alive(1.5):
            return True
        time.sleep(0.15)
    return False


def bridge_call(op: str, mode: int | None = None, timeout: float = 1.2, **extra) -> dict | None:
    """让管理员助手执行一次操作（get / set / bt_set / bt_enum …），返回助手写回的 json；没响应返回 None。"""
    with _bridge_lock:
        try:
            BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
            seq = _next_seq()
            payload = {"id": seq, "op": op, "mode": mode, "t": time.time()}
            payload.update(extra)
            tmp = BRIDGE_DIR / "request.tmp"
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp, REQ)
        except Exception:  # noqa: BLE001
            return None
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                d = json.loads(RESP.read_text(encoding="utf-8"))
                if d.get("id") == seq:
                    return d
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.02)
        return None


class HonorPerfService(QtCore.QObject):
    """荣耀性能模式（智能模式 / 高能模式）。

    changed(dict)：{supported, elevated, ok, mode, error}
      mode: 0=智能模式 1=高能模式（ok=False 时无意义）
    """

    changed = QtCore.Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._elev = is_elevated()
        self._supported = sdk_present()
        self._sdk = Sdk() if (self._supported and self._elev) else None
        self.state: dict = {"supported": self._supported, "elevated": self._elev, "ok": False, "mode": -1, "error": ""}
        self._last = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._th: threading.Thread | None = None
        self._io = threading.Lock()

    # ---------------- 启停 ----------------
    def start(self):
        if not self._supported or self._th is not None:
            return
        self._stop.clear()
        self._th = threading.Thread(target=self._loop, name="honor-perf", daemon=True)
        self._th.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    # ---------------- 单次操作（可能耗时：走文件桥最多 ~1s） ----------------
    def _op(self, op: str, mode: int | None = None) -> dict:
        if self._elev and self._sdk is not None:
            if op == "get":
                ok, m, err = self._sdk.get_mode()
                return {"ok": ok, "mode": m, "err": err}
            ok, err = self._sdk.set_mode(int(mode))
            if not ok:
                return {"ok": False, "mode": -1, "err": err}
            ok2, m2, err2 = self._sdk.get_mode()
            return {"ok": True, "mode": m2 if ok2 else int(mode), "err": ""}
        with self._io:
            r = bridge_call(op, mode)
            if r is None:
                ensure_helper()
                r = bridge_call(op, mode, timeout=2.5)
        if r is None:
            return {"ok": False, "mode": -1, "err": "荣耀性能服务未响应（管理员助手未运行）"}
        return {"ok": bool(r.get("ok")), "mode": int(r.get("mode", -1)), "err": r.get("err") or ""}

    def _update(self, res: dict):
        st = dict(self.state)
        st["ok"] = bool(res.get("ok"))
        st["mode"] = int(res.get("mode", -1)) if res.get("ok") else -1
        st["error"] = res.get("err") or ""
        self.state = st
        key = (st["supported"], st["elevated"], st["ok"], st["mode"], st["error"])
        if key != self._last:
            self._last = key
            self.changed.emit(dict(st))

    # ---------------- 后台轮询（读当前模式） ----------------
    def _loop(self):
        while not self._stop.is_set():
            try:
                self._update(self._op("get"))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            # 2 秒一刷；也可以被 _wake 提前唤醒（set_mode 后马上刷新）
            self._wake.wait(2.0)
            self._wake.clear()

    def refresh(self):
        """立刻刷新一次（异步，不阻塞 UI）。"""
        if not self._supported:
            return
        def run():
            try:
                self._update(self._op("get"))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        threading.Thread(target=run, name="honor-perf-refresh", daemon=True).start()

    # ---------------- 切换模式（UI 线程调用） ----------------
    def set_mode(self, mode: int) -> bool:
        if not self._supported:
            return False
        def run():
            try:
                res = self._op("set", int(mode))
                if res.get("ok"):
                    self._update(res)
                else:
                    # 失败也刷新一下真实状态（可能被系统拒绝）
                    self._update(self._op("get"))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        threading.Thread(target=run, name="honor-perf-set", daemon=True).start()
        return True
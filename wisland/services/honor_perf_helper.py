# -*- coding: utf-8 -*-
"""Wisland 管理员助手（常驻后台，由计划任务 WislandHonorPerfHelper 以最高权限启动）。

普通权限的 Wisland 有两件事调不动，由这个助手代劳：
    1. 荣耀性能模式：PerfModeSdk.dll 读 / 切换 智能模式·高能模式（root\\WMI 需要管理员）；
    2. 蓝牙连接：BluetoothSetServiceState 启用设备服务需要管理员权限（见 services/bluetooth.py）。
通信方式：data/honor_bridge/request.json → response.json 文件桥，alive.txt 每秒心跳。
单实例（命名互斥量防重复启动）；不需要界面，pythonw.exe 静默运行。
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from wisland.services.honor_perf import ALIVE, BRIDGE_DIR, REQ, RESP, Sdk  # noqa: E402

_MUTEX_NAME = "Local\\WislandHonorPerfHelperMutex"
_write_lock = threading.Lock()


def _single_instance() -> bool:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CreateMutexW(None, False, _MUTEX_NAME)
    return ctypes.get_last_error() != 183      # ERROR_ALREADY_EXISTS


def _respond(out: dict):
    """写响应（可能被主循环 / 蓝牙线程同时调用，加锁；读取方刚好开着文件时稍等重试）。"""
    with _write_lock:
        tmp = BRIDGE_DIR / "response.tmp"
        tmp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        for _ in range(8):
            try:
                os.replace(tmp, RESP)
                return
            except PermissionError:
                time.sleep(0.02)


def _bt_connect_worker(op_id, addr):
    """蓝牙连接耗时较长（几秒到几十秒），放到独立线程里做，不阻塞性能模式轮询。"""
    out = {"id": op_id, "ok": False, "mode": -1, "err": ""}
    try:
        from wisland.services import bluetooth as _bt
        res = _bt.connect_device(addr)
        out.update(ok=bool(res.get("ok")), err=res.get("err") or "", data=res)
    except Exception as e:  # noqa: BLE001
        out["err"] = repr(e)
    _respond(out)


def main():
    if not _single_instance():
        return
    BRIDGE_DIR.mkdir(parents=True, exist_ok=True)
    sdk = Sdk()
    last_id = None
    hb = 0.0
    while True:
        try:
            now = time.time()
            if now - hb >= 1.0:                      # 心跳 1 秒写一次就够
                hb = now
                ALIVE.write_text(str(now), encoding="utf-8")
            if REQ.exists():
                try:
                    d = json.loads(REQ.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001  写到一半读到了，下轮再来
                    d = None
                if d and d.get("id") != last_id:
                    last_id = d.get("id")
                    op = d.get("op")
                    out = {"id": last_id, "ok": False, "mode": -1, "err": ""}
                    if op == "get":
                        ok, m, err = sdk.get_mode()
                        out.update(ok=ok, mode=m if ok else -1, err=err)
                    elif op == "set":
                        try:
                            want = int(d.get("mode", -1))
                        except (TypeError, ValueError):
                            want = -1
                        ok, err = sdk.set_mode(want) if want >= 0 else (False, "无效的模式")
                        if ok:
                            ok2, m2, err2 = sdk.get_mode()
                            out.update(ok=True, mode=(m2 if ok2 else want), err="")
                        else:
                            out.update(ok=False, mode=-1, err=err)
                    elif op == "bt_connect":
                        # 蓝牙连接：独立线程执行，这里直接进入下一轮（响应由线程写）
                        threading.Thread(target=_bt_connect_worker, args=(last_id, d.get("addr")),
                                         name="bt-connect", daemon=True).start()
                        continue
                    else:
                        out["err"] = f"未知操作 {op}"
                    _respond(out)
        except Exception as e:  # noqa: BLE001
            try:
                (BRIDGE_DIR / "helper_error.txt").write_text(repr(e), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
        time.sleep(0.1)


if __name__ == "__main__":
    main()
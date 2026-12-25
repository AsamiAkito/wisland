# -*- coding: utf-8 -*-
"""蓝牙设备连接 / 断开的 Win32 底层封装（ctypes）。

Windows 没有公开的「连接已配对蓝牙设备」高级 API，实际能用的两条路：
    1. 断开：对蓝牙无线电设备句柄发 IOCTL_BTH_DISCONNECT_DEVICE（0x41000C），
       入参就是对方蓝牙地址（8 字节）。普通权限就能调，验证有效。
    2. 连接：BluetoothSetServiceState(hRadio, &devInfo, &serviceGuid, ENABLE)
       逐个启用设备上的服务（A2DP 0x110B / HFP 0x111E / AVRCP 0x110C·0x110E 等），
       系统随后就会把设备连上。这个调用需要管理员权限，所以放在管理员助手里跑。

无线电句柄用 SetupAPI 枚举 GUID_BTHPORT_DEVICE_INTERFACE 后 CreateFile 打开
（等价于 BluetoothFindFirstRadio，后者在这台机器上直接返回 1306 错误）。
"""
from __future__ import annotations

import ctypes
import threading
import time
import uuid
from ctypes import wintypes as W

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_bth = ctypes.WinDLL("bthprops.cpl", use_last_error=True)

_GUID_BTHPORT = "0850302A-B344-4fda-9BE9-90576B8D46F0"
_IOCTL_BTH_DISCONNECT_DEVICE = 0x41000C

# 蓝牙标准服务 GUID（16 位短码 → 完整 128 位）
def _sig_uuid(short: int) -> str:
    return f"{short:08X}-0000-1000-8000-00805F9B34FB"


SVC_A2DP_SINK = _sig_uuid(0x110B)       # 音频接收（耳机 / 音箱）
SVC_AVRCP_TARGET = _sig_uuid(0x110C)
SVC_AVRCP_CONTROLLER = _sig_uuid(0x110E)
SVC_HFP_AG = _sig_uuid(0x111E)          # 免提音频网关
SVC_HSP_AG = _sig_uuid(0x1108)
SVC_HID = _sig_uuid(0x1124)
SVC_OBEX_PUSH = _sig_uuid(0x1105)
SVC_SPP = _sig_uuid(0x1101)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


def make_guid(s: str) -> GUID:
    u = uuid.UUID(str(s))
    g = GUID()
    g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
    g.Data4 = (ctypes.c_ubyte * 8)(*u.bytes[8:])
    return g


def guid_str(g: GUID) -> str:
    return (f"{g.Data1:08X}-{g.Data2:04X}-{g.Data3:04X}-" + bytes(g.Data4[:2]).hex().upper()
            + "-" + bytes(g.Data4[2:]).hex().upper())


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("InterfaceClassGuid", GUID), ("Flags", W.DWORD), ("Reserved", ctypes.c_size_t)]


class BLUETOOTH_ADDRESS(ctypes.Union):
    _fields_ = [("ullLong", ctypes.c_ulonglong), ("rgBytes", ctypes.c_ubyte * 6)]


class BLUETOOTH_RADIO_INFO(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD), ("address", BLUETOOTH_ADDRESS), ("szName", W.WCHAR * 248),
                ("ulClassofDevice", ctypes.c_ulong), ("lmpSubversion", W.USHORT), ("manufacturer", W.USHORT)]


class _SYSTEMTIME(ctypes.Structure):
    _fields_ = [("wYear", W.WORD), ("wMonth", W.WORD), ("wDayOfWeek", W.WORD), ("wDay", W.WORD),
                ("wHour", W.WORD), ("wMinute", W.WORD), ("wSecond", W.WORD), ("wMilliseconds", W.WORD)]


class BLUETOOTH_DEVICE_INFO(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD), ("Address", BLUETOOTH_ADDRESS), ("ulClassofDevice", ctypes.c_ulong),
                ("fConnected", W.BOOL), ("fRemembered", W.BOOL), ("fAuthenticated", W.BOOL),
                ("stLastSeen", _SYSTEMTIME), ("stLastUsed", _SYSTEMTIME), ("szName", W.WCHAR * 248)]


_setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), W.LPCWSTR, W.HWND, W.DWORD]
_setupapi.SetupDiGetClassDevsW.restype = W.HANDLE
_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [W.HANDLE, ctypes.c_void_p, ctypes.POINTER(GUID),
                                                  W.DWORD, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA)]
_setupapi.SetupDiEnumDeviceInterfaces.restype = W.BOOL
_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [W.HANDLE, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
                                                        ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD), ctypes.c_void_p]
_setupapi.SetupDiGetDeviceInterfaceDetailW.restype = W.BOOL
_k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
_k32.CreateFileW.restype = W.HANDLE
_k32.DeviceIoControl.argtypes = [W.HANDLE, W.DWORD, ctypes.c_void_p, W.DWORD, ctypes.c_void_p, W.DWORD,
                                 ctypes.POINTER(W.DWORD), ctypes.c_void_p]
_k32.DeviceIoControl.restype = W.BOOL
_k32.CloseHandle.argtypes = [W.HANDLE]
_bth.BluetoothSetServiceState.argtypes = [W.HANDLE, ctypes.POINTER(BLUETOOTH_DEVICE_INFO),
                                          ctypes.POINTER(GUID), W.DWORD]
_bth.BluetoothSetServiceState.restype = W.DWORD
_bth.BluetoothEnumerateInstalledServices.argtypes = [W.HANDLE, ctypes.POINTER(BLUETOOTH_DEVICE_INFO),
                                                     ctypes.POINTER(W.DWORD), ctypes.c_void_p]
_bth.BluetoothEnumerateInstalledServices.restype = W.DWORD
_bth.BluetoothGetRadioInfo.argtypes = [W.HANDLE, ctypes.POINTER(BLUETOOTH_RADIO_INFO)]
_bth.BluetoothGetRadioInfo.restype = W.DWORD


class _BLUETOOTH_FIND_RADIO_PARAMS(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD)]


_bth.BluetoothFindFirstRadio.argtypes = [ctypes.POINTER(_BLUETOOTH_FIND_RADIO_PARAMS), ctypes.POINTER(W.HANDLE)]
_bth.BluetoothFindFirstRadio.restype = W.HANDLE
_bth.BluetoothFindRadioClose.argtypes = [W.HANDLE]
_bth.BluetoothFindRadioClose.restype = W.BOOL
_bth.BluetoothGetDeviceInfo.argtypes = [W.HANDLE, ctypes.POINTER(BLUETOOTH_DEVICE_INFO)]
_bth.BluetoothGetDeviceInfo.restype = W.DWORD


def find_radio_via_api() -> tuple[int | None, int]:
    """BluetoothFindFirstRadio 拿官方无线电句柄；返回 (handle, err)。"""
    params = _BLUETOOTH_FIND_RADIO_PARAMS()
    params.dwSize = ctypes.sizeof(params)
    found = W.HANDLE()
    h = _bth.BluetoothFindFirstRadio(ctypes.byref(params), ctypes.byref(found))
    if h:
        return int(found.value or 0), 0
    return None, ctypes.get_last_error()


def get_device_info(handle: int, addr: int | str) -> tuple[int, BLUETOOTH_DEVICE_INFO]:
    """取已配对设备的完整信息（含 fRemembered / fAuthenticated / 名称）。"""
    info = _device_info(addr)
    rc = _bth.BluetoothGetDeviceInfo(handle, ctypes.byref(info))
    return int(rc), info


# 连接设备时要重新装载的服务：先音频接收（耳机 / 音箱），再遥控，最后免提
CONNECT_SERVICES = (SVC_A2DP_SINK, SVC_AVRCP_TARGET, SVC_AVRCP_CONTROLLER, SVC_HFP_AG)


def connect_device(addr: int | str, svcs: tuple[str, ...] = CONNECT_SERVICES) -> dict:
    """把已配对的蓝牙设备连上（需在管理员助手里调用）。

    做法：逐个「停用 → 启用」设备上的标准服务（BluetoothSetServiceState），
    系统会重新装载对应驱动并向设备发起连接；一旦 fConnected 变 True 就停。
    实测：先停用再启用 A2DP 就能让耳机重新连上；只启用（不停用）会返回错误码 87。
    返回 {"ok", "err", "steps": [{svc, dis, en, ms_dis, ms_en, conn}], "ms"}。
    """
    t0 = time.time()
    h, err = find_radio_via_api()
    if not h:
        h = radio_handle()
    if not h:
        return {"ok": False, "err": f"无法打开蓝牙无线电（{err}）", "steps": []}
    rc, info = get_device_info(h, addr)
    if rc != 0:
        return {"ok": False, "err": f"读取设备信息失败（错误码 {rc}）", "steps": []}
    if info.fConnected:
        return {"ok": True, "err": "", "steps": [], "ms": 0}
    steps: list[dict] = []
    for svc in svcs:
        t1 = time.time()
        rcd = set_service(h, addr, svc, False, info=info)
        t2 = time.time()
        rce = set_service(h, addr, svc, True, info=info)
        t3 = time.time()
        step = {"svc": svc[:8], "dis": rcd, "en": rce,
                "ms_dis": int((t2 - t1) * 1000), "ms_en": int((t3 - t2) * 1000), "conn": False}
        steps.append(step)
        if rcd != 0 and rce != 0:
            continue                       # 这个服务动不了，换下一个
        deadline = time.time() + 1.6
        while True:
            rc2, info2 = get_device_info(h, addr)
            if rc2 == 0:
                info = info2
            step["conn"] = bool(info.fConnected)
            if info.fConnected or time.time() >= deadline:
                break
            time.sleep(0.15)
        if info.fConnected:
            break
    ok = bool(info.fConnected)
    return {"ok": ok, "err": "" if ok else "设备未响应（可能没开机 / 不在范围内）",
            "steps": steps, "ms": int((time.time() - t0) * 1000)}

_handle_lock = threading.Lock()
_radio_cache: int | None = None


def _open_radio() -> int | None:
    guid = make_guid(_GUID_BTHPORT)
    hdev = _setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x2 | 0x10)  # PRESENT|DEVICEINTERFACE
    if not hdev:
        return None
    try:
        did = _SP_DEVICE_INTERFACE_DATA()
        did.cbSize = ctypes.sizeof(did)
        if not _setupapi.SetupDiEnumDeviceInterfaces(hdev, None, ctypes.byref(guid), 0, ctypes.byref(did)):
            return None
        need = W.DWORD(0)
        _setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(did), None, 0, ctypes.byref(need), None)
        buf = ctypes.create_string_buffer(need.value)
        ctypes.cast(buf, ctypes.POINTER(W.DWORD))[0] = 8      # x64 下 SP_DEVICE_INTERFACE_DETAIL_DATA_W.cbSize = 8
        if not _setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(did), buf, need.value,
                                                          ctypes.byref(need), None):
            return None
        path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
        h = _k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0, None)
        if h in (None, 0) or h == W.HANDLE(-1).value or h == -1:
            return None
        return int(h)
    finally:
        _k32.CloseHandle(hdev)


def radio_handle() -> int | None:
    """当前蓝牙无线电的设备句柄（缓存；调用失败时重新打开一次）。"""
    global _radio_cache
    with _handle_lock:
        if _radio_cache is not None:
            return _radio_cache
        h = _open_radio()
        _radio_cache = h
        return h


def radio_info(handle: int | None = None) -> dict:
    """读取本机蓝牙无线电（名称 / 地址），用于校验句柄。"""
    h = handle or radio_handle()
    if not h:
        return {}
    ri = BLUETOOTH_RADIO_INFO()
    ri.dwSize = ctypes.sizeof(ri)
    rc = _bth.BluetoothGetRadioInfo(h, ctypes.byref(ri))
    if rc != 0:
        return {}
    return {"name": str(ri.szName), "address": "".join(f"{b:02X}" for b in bytes(ri.address.rgBytes)[::-1])}


def _device_info(addr: int | str, name: str = "") -> BLUETOOTH_DEVICE_INFO:
    if isinstance(addr, str):
        addr = int(addr.replace(":", "").replace("-", ""), 16)
    info = BLUETOOTH_DEVICE_INFO()
    info.dwSize = ctypes.sizeof(BLUETOOTH_DEVICE_INFO)
    info.Address.ullLong = int(addr)
    if name:
        info.szName = name
    return info


def parse_addr(addr: int | str) -> int:
    if isinstance(addr, int):
        return addr
    return int(str(addr).replace(":", "").replace("-", ""), 16)


def set_service(handle: int | None, addr: int | str, service_guid: str, enable: bool,
                info: "BLUETOOTH_DEVICE_INFO | None" = None) -> int:
    """启用 / 停用设备上的某个服务（连接 / 断开用）。返回 Win32 错误码，0 = 成功。"""
    h = handle or radio_handle()
    if info is None:
        info = _device_info(addr)
    g = make_guid(service_guid)
    return int(_bth.BluetoothSetServiceState(h or None, ctypes.byref(info), ctypes.byref(g), 1 if enable else 0))


def enumerate_services(handle: int | None, addr: int | str) -> list[str]:
    """列出设备上已安装（系统认识）的服务 GUID 字符串。"""
    h = handle or radio_handle()
    if not h:
        return []
    info = _device_info(addr)
    cnt = W.DWORD(0)
    rc = _bth.BluetoothEnumerateInstalledServices(h, ctypes.byref(info), ctypes.byref(cnt), None)
    if cnt.value == 0:
        return []
    arr = (GUID * cnt.value)()
    rc2 = _bth.BluetoothEnumerateInstalledServices(h, ctypes.byref(info), ctypes.byref(cnt), arr)
    if rc2 != 0:
        return []
    return [guid_str(g) for g in arr[:cnt.value]]


def disconnect(addr: int | str) -> int:
    """强制断开与指定地址设备的蓝牙连接（保留配对）。返回 0 = 成功，否则 Win32 错误码。"""
    h = radio_handle()
    if not h:
        return 1168
    buf = ctypes.c_uint64(parse_addr(addr))
    ret = W.DWORD(0)
    ok = _k32.DeviceIoControl(h, _IOCTL_BTH_DISCONNECT_DEVICE, ctypes.byref(buf), 8, None, 0,
                              ctypes.byref(ret), None)
    return 0 if ok else ctypes.get_last_error()
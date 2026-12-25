# -*- coding: utf-8 -*-
"""屏幕录制服务。

采集：优先 Windows Graphics Capture（windows-capture），失败时退到 GDI BitBlt。
编码：把 BGRA 原始帧按目标帧率写入 ffmpeg 管道（libx264 / yuv420p）。
声音：系统声音（WASAPI loopback）与麦克风用 SoundCard 分轨写 WAV，结束时用 ffmpeg 混流成 MP4。
暂停：画面与声音同时停写，恢复后时间轴连续，不会留下暂停空档。
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import threading
import time
import wave
from ctypes import wintypes as W
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui

from ..core import bg
from ..core.config import ROOT, cfg, expand

CREATE_NO_WINDOW = 0x08000000
AUDIO_RATE = 48000
FRAME_RATES = (24, 30, 60)

# 画质档位：max_width = 输出最大宽度（None 保持原分辨率）
QUALITIES = {
    "light": {"label": "轻量", "max_width": 1280, "preset": "veryfast", "crf": 26},
    "standard": {"label": "高清", "max_width": 1920, "preset": "veryfast", "crf": 22},
    "high": {"label": "原画", "max_width": None, "preset": "ultrafast", "crf": 19},
}

_u32 = ctypes.WinDLL("user32")
_u32.IsWindow.argtypes = [W.HWND]
_u32.IsWindow.restype = W.BOOL
_u32.IsIconic.argtypes = [W.HWND]
_u32.IsIconic.restype = W.BOOL
_u32.GetWindowRect.argtypes = [W.HWND, ctypes.POINTER(W.RECT)]
_u32.GetWindowRect.restype = W.BOOL
_dwm = ctypes.WinDLL("dwmapi")
_dwm.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, ctypes.c_void_p, W.DWORD]
DWMWA_EXTENDED_FRAME_BOUNDS = 9


def fmt_duration(sec: float) -> str:
    sec = max(0, int(sec))
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _even(n: int) -> int:
    return max(2, int(n) - int(n) % 2)


def find_ffmpeg() -> str | None:
    """按配置 → PATH → 常见位置的顺序查找 ffmpeg.exe。"""
    cands: list[str] = []
    try:
        cands.append(str(cfg.get("recorder.ffmpeg_path") or ""))
    except Exception:  # noqa: BLE001
        pass
    cands.append(shutil.which("ffmpeg") or "")
    cands += [
        str(ROOT / "ffmpeg.exe"), str(ROOT / "bin" / "ffmpeg.exe"), str(ROOT / "runtime" / "ffmpeg.exe"),
        os.path.join(os.path.expanduser("~"), ".local", "ffmpeg", "bin", "ffmpeg.exe"),
        r"C:\ffmpeg\bin\ffmpeg.exe",
    ]
    for c in cands:
        c = expand(c.strip().strip('"')) if c else ""
        if c and os.path.isfile(c):
            return c
    return None


def list_audio_devices() -> dict[str, list[str]]:
    """列出可用的系统声音（loopback）与麦克风设备名。"""
    out = {"loopback": [], "mic": []}
    try:
        import soundcard as sc
        for m in sc.all_microphones(include_loopback=True):
            out["loopback" if getattr(m, "isloopback", False) else "mic"].append(m.name)
    except Exception:  # noqa: BLE001
        pass
    return out


def _pick_audio_device(kind: str, name: str = ""):
    """kind = loopback / mic；name 留空取系统默认设备。"""
    import soundcard as sc
    if kind == "loopback":
        devices = [d for d in sc.all_microphones(include_loopback=True) if getattr(d, "isloopback", False)]
        if name:
            for d in devices:
                if name in (d.name, d.id):
                    return d
        spk = sc.default_speaker()
        if spk is None:
            raise RuntimeError("没有可用的扬声器输出设备")
        for d in devices:
            if d.id == spk.id or d.name == spk.name:
                return d
        raise RuntimeError("默认输出设备不支持系统声音采集")
    devices = [d for d in sc.all_microphones(include_loopback=True) if not getattr(d, "isloopback", False)]
    if name:
        for d in devices:
            if name in (d.name, d.id):
                return d
    mic = sc.default_microphone()
    if mic is None:
        raise RuntimeError("没有可用的麦克风")
    return mic


# ============================================================ 视频编码（rawvideo -> ffmpeg）
class _VideoEncoder(threading.Thread):
    """后台线程按固定帧率把最新画面写给 ffmpeg；暂停时跳过写入。

    画面尺寸在首帧到达（或构造时指定）后固定：之后窗口变大变小都放进同一张画布
    （超出裁掉、不足补黑），保证管道里的 rawvideo 尺寸不变。"""

    def __init__(self, ffmpeg: str, path: str, log_path: str, fps: int,
                 quality: dict, size: tuple[int, int] | None = None):
        super().__init__(daemon=True, name="RecorderEncoder")
        self.ffmpeg = ffmpeg
        self.path = path
        self.log_path = log_path
        self.fps = int(fps)
        self.preset = quality["preset"]
        self.crf = quality["crf"]
        self.max_width = quality.get("max_width")
        self.width = self.height = 0
        if size:
            self.width, self.height = _even(size[0]), _even(size[1])
        self._lock = threading.Lock()
        self._latest: np.ndarray | None = None
        self._accept_until = 0.0
        self._min_interval = 0.75 / self.fps
        self._start_lock = threading.Lock()
        self._launched = False
        self.paused = threading.Event()
        self.stopping = threading.Event()
        self.frames = 0
        self.error = ""
        self.returncode: int | None = None
        self.proc: subprocess.Popen | None = None
        self._log = None

    # ---- 采集线程调用 ----
    def submit(self, buf: np.ndarray):
        if self.stopping.is_set():
            return
        now = time.perf_counter()
        if now < self._accept_until:
            return
        self._accept_until = now + self._min_interval
        if not self._launched:
            with self._start_lock:
                if not self._launched:
                    if not self.width:
                        self.width, self.height = _even(buf.shape[1]), _even(buf.shape[0])
                    self._launched = True
                    self.start()
        h = min(self.height, buf.shape[0])
        w = min(self.width, buf.shape[1])
        if buf.shape[0] == self.height and buf.shape[1] == self.width and buf.flags["C_CONTIGUOUS"]:
            arr = buf.copy()
        elif buf.shape[0] == self.height and buf.shape[1] == self.width:
            arr = np.ascontiguousarray(buf)
        else:
            # 尺寸变化：垫到固定画布（左上对齐）
            arr = np.zeros((self.height, self.width, 4), dtype=np.uint8)
            arr[:h, :w] = buf[:h, :w]
        with self._lock:
            self._latest = arr

    def run(self):
        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "bgra",
               "-video_size", f"{self.width}x{self.height}", "-framerate", str(self.fps),
               "-i", "pipe:0", "-an"]
        if self.max_width and self.width > self.max_width:
            cmd += ["-vf", f"scale=w={int(self.max_width)}:h=-2:flags=bicubic"]
        cmd += ["-c:v", "libx264", "-preset", self.preset, "-crf", str(self.crf),
                "-pix_fmt", "yuv420p", "-g", str(self.fps * 2), self.path]
        period = 1.0 / self.fps
        try:
            self._log = open(self.log_path, "wb")
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=self._log, creationflags=CREATE_NO_WINDOW)
        except Exception as e:  # noqa: BLE001
            self.error = f"无法启动 FFmpeg：{e}"
            self._close_log()
            return
        nxt = time.perf_counter()
        while not self.stopping.is_set():
            now = time.perf_counter()
            if now < nxt:
                time.sleep(min(0.004, nxt - now))
                continue
            nxt += period
            if nxt < now - 0.3:
                nxt = now + period
            if self.paused.is_set():
                continue
            with self._lock:
                buf = self._latest
            if buf is None:
                continue
            try:
                self.proc.stdin.write(buf)
            except Exception as e:  # noqa: BLE001
                if not self.stopping.is_set():
                    self.error = f"视频编码中断：{e}"
                break
            self.frames += 1
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.returncode = self.proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            self.proc.kill()
            self.returncode = -9
        if self.returncode not in (0, None) and not self.error and not self.stopping.is_set():
            text = self.read_log().strip().splitlines()
            self.error = f"FFmpeg 退出码 {self.returncode}" + (f"：{text[-1][:160]}" if text else "")
        self._close_log()

    def _close_log(self):
        try:
            if self._log:
                self._log.close()
        except Exception:  # noqa: BLE001
            pass
        self._log = None

    def read_log(self) -> str:
        try:
            return Path(self.log_path).read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            return ""


# ============================================================ 音频分轨（SoundCard -> WAV）
class _AudioTrack(threading.Thread):
    """单路音频写入 WAV（48 kHz 双声道 16-bit）。系统声音原样双声道，麦克风复制到双声道。"""

    def __init__(self, kind: str, device_name: str, path: str,
                 paused: threading.Event, stopping: threading.Event, on_error):
        super().__init__(daemon=True, name=f"RecorderAudio-{kind}")
        self.kind = kind
        self.device_name = device_name
        self.path = path
        self.paused = paused
        self.stopping = stopping
        self.on_error = on_error
        self.ready = threading.Event()
        self.frames = 0
        self.error = ""

    def run(self):
        block = 960  # 20ms @ 48k
        channels = 2 if self.kind == "loopback" else 1
        try:
            device = _pick_audio_device(self.kind, self.device_name)
            rec = device.recorder(samplerate=AUDIO_RATE, channels=channels, blocksize=block)
            with rec:
                with wave.open(self.path, "wb") as w:
                    w.setnchannels(2)
                    w.setsampwidth(2)
                    w.setframerate(AUDIO_RATE)
                    self.ready.set()
                    while not self.stopping.is_set():
                        data = rec.record(numframes=block)
                        if data is None or len(data) == 0:
                            continue
                        if self.paused.is_set():
                            continue
                        arr = np.asarray(data, dtype=np.float32)
                        if arr.ndim == 1:
                            stereo = np.repeat(arr[:, None], 2, axis=1)
                        elif arr.shape[1] == 1:
                            stereo = np.repeat(arr, 2, axis=1)
                        else:
                            stereo = arr[:, :2]
                        pcm = np.clip(stereo, -1.0, 1.0) * 32767.0
                        w.writeframes(pcm.astype("<i2").tobytes())
                        self.frames += len(arr)
        except Exception as e:  # noqa: BLE001
            if not self.stopping.is_set():
                self.error = str(e)
                try:
                    self.on_error(self.error)
                except Exception:  # noqa: BLE001
                    pass


# ============================================================ GDI 兼容采集（Windows Capture 不可用时）
class _GdiGrabber(threading.Thread):
    """用 BitBlt 从屏幕 DC 抓取矩形区域（物理像素，虚拟桌面坐标）。不支持遮挡 / 硬件加速窗口。"""

    def __init__(self, encoder: _VideoEncoder, x: int, y: int, w: int, h: int, fps: int):
        super().__init__(daemon=True, name="RecorderGdi")
        self.encoder = encoder
        self.x, self.y, self.w, self.h = x, y, _even(w), _even(h)
        self.interval = 1.0 / max(15, min(60, fps))
        self.stopping = threading.Event()

    def run(self):
        gdi = ctypes.WinDLL("gdi32")
        u32 = ctypes.WinDLL("user32")
        u32.GetDC.argtypes = [W.HWND]
        u32.GetDC.restype = W.HDC
        u32.ReleaseDC.argtypes = [W.HWND, W.HDC]
        gdi.CreateCompatibleDC.argtypes = [W.HDC]
        gdi.CreateCompatibleDC.restype = W.HDC
        gdi.CreateDIBSection.argtypes = [W.HDC, ctypes.c_void_p, W.UINT, ctypes.POINTER(ctypes.c_void_p),
                                         W.HANDLE, W.DWORD]
        gdi.CreateDIBSection.restype = W.HBITMAP
        gdi.SelectObject.argtypes = [W.HDC, W.HGDIOBJ]
        gdi.SelectObject.restype = W.HGDIOBJ
        gdi.DeleteObject.argtypes = [W.HGDIOBJ]
        gdi.DeleteDC.argtypes = [W.HDC]
        gdi.BitBlt.argtypes = [W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                               W.HDC, ctypes.c_int, ctypes.c_int, W.DWORD]
        gdi.BitBlt.restype = W.BOOL

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG),
                        ("biPlanes", W.WORD), ("biBitCount", W.WORD), ("biCompression", W.DWORD),
                        ("biSizeImage", W.DWORD), ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG),
                        ("biClrUsed", W.DWORD), ("biClrImportant", W.DWORD)]

        w, h = self.w, self.h
        sdc = u32.GetDC(None)
        mdc = gdi.CreateCompatibleDC(sdc)
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        hbmp = gdi.CreateDIBSection(mdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        gdi.SelectObject(mdc, hbmp)
        SRCCOPY = 0x00CC0020
        CAPTUREBLT = 0x40000000
        try:
            while not self.stopping.is_set() and not self.encoder.stopping.is_set():
                t0 = time.perf_counter()
                ok = gdi.BitBlt(mdc, 0, 0, w, h, sdc, self.x, self.y, SRCCOPY | CAPTUREBLT)
                if ok and bits.value:
                    raw = (ctypes.c_ubyte * (w * h * 4)).from_address(bits.value)
                    arr = np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 4)
                    self.encoder.submit(arr)
                dt = time.perf_counter() - t0
                if dt < self.interval:
                    time.sleep(self.interval - dt)
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                gdi.SelectObject(mdc, gdi.GetStockObject(0))
                gdi.DeleteObject(hbmp)
                gdi.DeleteDC(mdc)
                u32.ReleaseDC(None, sdc)
            except Exception:  # noqa: BLE001
                pass


def _window_rect_physical(hwnd: int) -> tuple[int, int, int, int]:
    """窗口可见边框的屏幕物理像素矩形 (x, y, w, h)。"""
    r = W.RECT()
    ok = _dwm.DwmGetWindowAttribute(int(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r))
    if ok != 0 or r.right <= r.left or r.bottom <= r.top:
        if not _u32.GetWindowRect(int(hwnd), ctypes.byref(r)):
            return 0, 0, 0, 0
    return int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)


# ============================================================ 会话
class _Session:
    def __init__(self):
        self.opts: dict = {}
        self.tmp_dir: Path | None = None
        self.encoder: _VideoEncoder | None = None
        self.grabber: _GdiGrabber | None = None
        self.capture = None
        self.control = None
        self.tracks: list[_AudioTrack] = []
        self.paused = threading.Event()
        self.stopping = threading.Event()
        self.accepting = True
        self.mode = "full"
        self.screen_index = 0
        self.region = None
        self.mon_logical = (0.0, 0.0)
        self.hwnd = 0
        self.window_title = ""


# ============================================================ 服务
class RecorderService(QtCore.QObject):
    state_changed = QtCore.Signal(str)
    tick = QtCore.Signal(float, int)          # 已录制秒数、当前文件大小（字节）
    finished = QtCore.Signal(dict)            # {ok, path, name, duration, size, error, cancelled}
    warning = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = "idle"
        self.count_left = 0
        self._opts: dict = {}
        self._session: _Session | None = None
        self._accum = 0.0
        self._since: float | None = None
        self._final_thread: threading.Thread | None = None
        self._count_timer = QtCore.QTimer(self)
        self._count_timer.setInterval(1000)
        self._count_timer.timeout.connect(self._countdown_tick)
        self._tick_timer = QtCore.QTimer(self, interval=250, timeout=self._emit_tick)

    # ---------------- 状态与查询 ----------------
    def is_active(self) -> bool:
        return self.state in ("countdown", "recording", "paused")

    def elapsed(self) -> float:
        e = self._accum
        if self.state == "recording" and self._since is not None:
            e += time.perf_counter() - self._since
        return max(0.0, e)

    def current_size(self) -> int:
        ses = self._session
        if not ses or not ses.tmp_dir:
            return 0
        total = 0
        try:
            for p in ses.tmp_dir.iterdir():
                if p.suffix.lower() in (".mp4", ".wav"):
                    try:
                        total += p.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    def output_dir(self) -> Path:
        raw = str(cfg.get("recorder.output_dir") or "data/recordings")
        p = Path(expand(raw))
        if not p.is_absolute():
            p = ROOT / p
        return p

    def list_recordings(self, limit: int = 10) -> list[dict]:
        d = self.output_dir()
        out = []
        try:
            if d.is_dir():
                for p in d.glob("*.mp4"):
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    out.append({"path": str(p), "name": p.name, "size": st.st_size, "mtime": st.st_mtime})
        except OSError:
            pass
        out.sort(key=lambda x: x["mtime"], reverse=True)
        return out[:limit]

    def delete_recording(self, path: str) -> bool:
        try:
            p = Path(path).resolve()
            if p.parent != self.output_dir().resolve() or p.suffix.lower() != ".mp4":
                return False
            p.unlink()
            return True
        except OSError:
            return False

    def open_output_dir(self):
        d = self.output_dir()
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(d))  # noqa: S606
        except OSError:
            pass

    # ---------------- 开始 ----------------
    def start(self, opts: dict) -> bool:
        if self.state != "idle":
            return False
        opts = dict(opts or {})
        ff = find_ffmpeg()
        if not ff:
            self._fail("找不到 FFmpeg，请安装后重试，或在 config.json → recorder.ffmpeg_path 填写 ffmpeg.exe 路径")
            return False
        try:
            self._validate(opts)
        except ValueError as e:
            self._fail(str(e))
            return False
        opts["_ffmpeg"] = ff
        self._opts = opts
        self._session = None
        self._accum = 0.0
        self._since = None
        try:
            self.count_left = max(0, int(opts.get("countdown") or 0))
        except (TypeError, ValueError):
            self.count_left = 0
        if self.count_left > 0:
            self._set_state("countdown")
            self._count_timer.start()
        else:
            self._begin()
        return True

    def _validate(self, opts: dict):
        mode = opts.get("mode")
        if mode not in ("full", "region", "window"):
            raise ValueError("请选择录制模式")
        if opts.get("fps") not in FRAME_RATES:
            opts["fps"] = 30
        if opts.get("quality") not in QUALITIES:
            opts["quality"] = "standard"
        if mode == "region":
            r = opts.get("region") or {}
            try:
                if float(r.get("w", 0)) < 8 or float(r.get("h", 0)) < 8:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValueError("请先选择录制区域") from None
        if mode == "window":
            hwnd = int(opts.get("hwnd") or 0)
            if not hwnd or not _u32.IsWindow(hwnd):
                raise ValueError("请选择要录制的窗口")
            if _u32.IsIconic(hwnd):
                raise ValueError("目标窗口已最小化，请先还原窗口再开始录制")

    def _countdown_tick(self):
        self.count_left -= 1
        if self.count_left <= 0:
            self._count_timer.stop()
            self.count_left = 0
            self._begin()
        else:
            self.state_changed.emit(self.state)

    def cancel(self) -> bool:
        """取消倒计时；录制中调用等同 discard()。"""
        if self.state == "countdown":
            self._count_timer.stop()
            self.count_left = 0
            self._set_state("idle")
            return True
        if self.state in ("recording", "paused"):
            self.discard()
            return True
        return False

    # ---------------- 引擎启动 ----------------
    def _begin(self):
        opts = self._opts
        ses = _Session()
        ses.opts = opts
        ses.mode = opts["mode"]
        ses.paused.clear()
        ses.stopping.clear()
        ses.accepting = True
        self._session = ses

        q = QUALITIES[opts["quality"]]
        fps = int(opts["fps"])
        ffmpeg = opts["_ffmpeg"]
        out_dir = self.output_dir()
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            ses.tmp_dir = out_dir / f".tmp_{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}"
            ses.tmp_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._fail(f"无法创建输出目录：{e}")
            return

        screens = QtGui.QGuiApplication.screens()
        fixed_size: tuple[int, int] | None = None
        if ses.mode == "region":
            r = opts["region"]
            ses.region = r
            ses.screen_index = max(0, min(len(screens) - 1, int(r.get("screen", 0))))
            scr = screens[ses.screen_index]
            dpr = scr.devicePixelRatio()
            ses.mon_logical = (float(scr.geometry().width()), float(scr.geometry().height()))
            fixed_size = (_even(round(float(r["w"]) * dpr)), _even(round(float(r["h"]) * dpr)))
        elif ses.mode == "full":
            ses.screen_index = max(0, min(len(screens) - 1, int(opts.get("screen", 0))))
            scr = screens[ses.screen_index]
            dpr = scr.devicePixelRatio()
            ses.mon_logical = (float(scr.geometry().width()), float(scr.geometry().height()))
            fixed_size = (_even(round(scr.geometry().width() * dpr)), _even(round(scr.geometry().height() * dpr)))
        else:
            ses.hwnd = int(opts.get("hwnd") or 0)
            ses.window_title = str(opts.get("title") or "")

        ses.encoder = _VideoEncoder(ffmpeg, str(ses.tmp_dir / "video.mp4"), str(ses.tmp_dir / "ffmpeg.log"),
                                    fps, q, fixed_size)
        ses.encoder.paused = ses.paused
        ses.encoder.stopping = ses.stopping

        # ---- 声音（失败不致命，只提示） ----
        if opts.get("system_audio"):
            t = _AudioTrack("loopback", "", str(ses.tmp_dir / "sys.wav"), ses.paused, ses.stopping, self._track_error)
            ses.tracks.append(t)
        if opts.get("microphone"):
            t = _AudioTrack("mic", str(opts.get("mic_device") or ""), str(ses.tmp_dir / "mic.wav"),
                            ses.paused, ses.stopping, self._track_error)
            ses.tracks.append(t)
        for t in ses.tracks:
            t.start()

        # ---- 画面 ----
        try:
            self._start_capture(ses, fps)
        except Exception as e:  # noqa: BLE001
            try:
                self._start_gdi(ses, fps)
                self.warning.emit("Windows Graphics Capture 不可用，已切换到兼容采集模式")
            except Exception as e2:  # noqa: BLE001
                self._fail(f"无法开始画面采集：{e2 or e}")

                def cleanup():
                    ses.stopping.set()
                    ses.encoder.stopping.set()
                    for t in ses.tracks:
                        t.join(timeout=1.0)
                    shutil.rmtree(ses.tmp_dir, ignore_errors=True)
                    self._session = None
                threading.Thread(target=cleanup, daemon=True).start()
                return

        self._accum = 0.0
        self._since = time.perf_counter()
        self._set_state("recording")
        self._tick_timer.start()
        self.tick.emit(0.0, 0)

    def _start_capture(self, ses: _Session, fps: int):
        from windows_capture import WindowsCapture  # 延迟导入：导入失败时走 GDI 兼容模式

        opts = ses.opts
        kwargs = {"cursor_capture": bool(opts.get("cursor", True)), "draw_border": False}
        if ses.mode == "window":
            kwargs["window_hwnd"] = int(ses.hwnd)
        else:
            kwargs["monitor_index"] = int(ses.screen_index) + 1
        cap = WindowsCapture(**kwargs)

        @cap.event
        def on_frame_arrived(frame, control):
            if not ses.accepting or ses.stopping.is_set():
                return
            try:
                buf = frame.frame_buffer
                if ses.mode == "region" and ses.region is not None:
                    r = ses.region
                    mw, mh = ses.mon_logical
                    fh, fw = buf.shape[0], buf.shape[1]
                    sx, sy = fw / max(1.0, mw), fh / max(1.0, mh)
                    x = max(0, min(fw - 2, round(float(r["x"]) * sx)))
                    y = max(0, min(fh - 2, round(float(r["y"]) * sy)))
                    w = max(2, min(fw - x, round(float(r["w"]) * sx)))
                    h = max(2, min(fh - y, round(float(r["h"]) * sy)))
                    ses.encoder.submit(buf[y:y + h, x:x + w])
                else:
                    ses.encoder.submit(buf)
            except Exception:  # noqa: BLE001
                pass

        @cap.event
        def on_closed():
            bg.ui(self._capture_closed)

        ses.capture = cap
        ses.control = cap.start_free_threaded()

    def _start_gdi(self, ses: _Session, fps: int):
        """兼容采集：按屏幕物理像素矩形 BitBlt。"""
        if ses.mode == "window":
            x, y, w, h = _window_rect_physical(ses.hwnd)
            if w < 8 or h < 8:
                raise RuntimeError("读取不到窗口位置")
        else:
            scr = QtGui.QGuiApplication.screens()[ses.screen_index]
            g = scr.geometry()
            dpr = scr.devicePixelRatio()
            if ses.mode == "region":
                r = ses.region
                x = round((g.x() + float(r["x"])) * dpr)
                y = round((g.y() + float(r["y"])) * dpr)
                w = round(float(r["w"]) * dpr)
                h = round(float(r["h"]) * dpr)
            else:
                x, y, w, h = round(g.x() * dpr), round(g.y() * dpr), round(g.width() * dpr), round(g.height() * dpr)
        if ses.encoder.width == 0:
            ses.encoder.width, ses.encoder.height = _even(w), _even(h)
        ses.grabber = _GdiGrabber(ses.encoder, x, y, w, h, fps)
        ses.grabber.start()

    def _track_error(self, msg: str):
        bg.ui(lambda m=msg: self.warning.emit(f"声音采集不可用：{m}"))

    def _capture_closed(self):
        if self.state in ("recording", "paused") and self._session is not None:
            if self._session.mode == "window":
                self.warning.emit("窗口已关闭，录制自动停止")
            self.stop()

    # ---------------- 暂停 / 继续 / 停止 ----------------
    def pause(self) -> bool:
        if self.state != "recording":
            return False
        ses = self._session
        if ses is not None:
            ses.paused.set()
        if self._since is not None:
            self._accum += time.perf_counter() - self._since
            self._since = None
        self._set_state("paused")
        self.tick.emit(self.elapsed(), self.current_size())
        return True

    def resume(self) -> bool:
        if self.state != "paused":
            return False
        ses = self._session
        if ses is not None:
            ses.paused.clear()
        self._since = time.perf_counter()
        self._set_state("recording")
        return True

    def stop(self):
        if self.state not in ("recording", "paused"):
            return
        if self.state == "recording" and self._since is not None:
            self._accum += time.perf_counter() - self._since
        self._since = None
        self._tick_timer.stop()
        self._set_state("finalizing")
        ses = self._session
        if ses is None:
            self._finish({"ok": False, "error": "没有正在进行的录制"})
            return
        ses.paused.set()          # 立即停写，避免收尾等待期间继续录进多余帧
        self._final_thread = threading.Thread(target=self._finalize, args=(ses,), daemon=True,
                                              name="RecorderFinalize")
        self._final_thread.start()

    def discard(self):
        if self.state not in ("recording", "paused"):
            return
        self._tick_timer.stop()
        self._accum = 0.0
        self._since = None
        ses = self._session
        self._set_state("finalizing")
        if ses is None:
            self._finish({"ok": False, "cancelled": True})
            return
        ses.paused.set()
        self._final_thread = threading.Thread(target=self._discard_worker, args=(ses,), daemon=True,
                                              name="RecorderDiscard")
        self._final_thread.start()

    def _halt_capture(self, ses: _Session):
        ses.accepting = False
        ses.stopping.set()
        ses.paused.set()
        try:
            if ses.control is not None:
                ses.control.stop()
                ses.control.wait()
        except Exception:  # noqa: BLE001
            pass
        if ses.grabber is not None:
            ses.grabber.stopping.set()
            ses.grabber.join(timeout=1.5)
        if ses.encoder is not None:
            ses.encoder.stopping.set()
            if ses.encoder.is_alive() or ses.encoder.frames:
                ses.encoder.join(timeout=20)
        for t in ses.tracks:
            t.join(timeout=3.0)

    def _discard_worker(self, ses: _Session):
        try:
            self._halt_capture(ses)
        finally:
            shutil.rmtree(ses.tmp_dir, ignore_errors=True) if ses.tmp_dir else None
        bg.ui(lambda: self._finish({"ok": False, "cancelled": True}))

    def _finalize(self, ses: _Session):
        self._halt_capture(ses)
        enc = ses.encoder
        opts = ses.opts
        try:
            self._mux(ses)
        except Exception as e:  # noqa: BLE001
            shutil.rmtree(ses.tmp_dir, ignore_errors=True) if ses.tmp_dir else None
            bg.ui(lambda m=str(e): self._finish({"ok": False, "error": m}))
            return
        path = getattr(ses, "final_path", "")
        info = {"ok": True, "path": str(path), "name": Path(path).name,
                "duration": enc.frames / float(enc.fps) if enc.fps else 0.0,
                "size": os.path.getsize(path) if path and os.path.exists(path) else 0,
                "width": enc.width, "height": enc.height, "mode": opts.get("mode"),
                "fps": enc.fps}
        shutil.rmtree(ses.tmp_dir, ignore_errors=True) if ses.tmp_dir else None
        bg.ui(lambda: self._finish(info))

    def _mux(self, ses: _Session):
        enc = ses.encoder
        opts = ses.opts
        ffmpeg = opts["_ffmpeg"]
        if enc.error:
            raise RuntimeError(enc.error)
        if enc.returncode not in (0, None) and enc.frames == 0:
            raise RuntimeError("没有可保存的画面")
        if enc.frames < 2:
            raise RuntimeError("录制时间太短，已丢弃")
        video = Path(enc.path)
        if not video.exists() or video.stat().st_size < 1024:
            raise RuntimeError("录制文件写入失败")
        tracks = [t for t in ses.tracks
                  if t.frames > 0 and os.path.exists(t.path) and os.path.getsize(t.path) > 44]
        out_dir = self.output_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        out = _unique_output(out_dir)
        mic_gain = 1.0
        try:
            mic_gain = float(opts.get("mic_gain") or 1.0)
        except (TypeError, ValueError):
            mic_gain = 1.0
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video)]
        if not tracks:
            cmd += ["-c:v", "copy", "-movflags", "+faststart", str(out)]
        elif len(tracks) == 1:
            t = tracks[0]
            gain = mic_gain if t.kind == "mic" else 1.0
            cmd += ["-i", t.path]
            if abs(gain - 1.0) > 0.01:
                cmd += ["-filter_complex", f"[1:a]volume={gain:.3f}[a]", "-map", "0:v:0", "-map", "[a]"]
            else:
                cmd += ["-map", "0:v:0", "-map", "1:a:0"]
            cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out)]
        else:
            sys_t = next((t for t in tracks if t.kind == "loopback"), None)
            mic_t = next((t for t in tracks if t.kind == "mic"), None)
            parts, labels, idx = [], [], 1
            for t in (sys_t, mic_t):
                if t is None:
                    continue
                cmd += ["-i", t.path]
                g = mic_gain if t.kind == "mic" else 1.0
                parts.append(f"[{idx}:a]volume={g:.3f}[a{idx}]")
                labels.append(f"[a{idx}]")
                idx += 1
            fc = ";".join(parts) + f";{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0,alimiter=limit=0.95[a]"
            cmd += ["-filter_complex", fc, "-map", "0:v:0", "-map", "[a]",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out)]
        r = subprocess.run(cmd, capture_output=True, timeout=300, creationflags=CREATE_NO_WINDOW)
        if r.returncode != 0 or not out.exists() or out.stat().st_size < 1024:
            err = (r.stderr or b"").decode("utf-8", errors="ignore").strip().splitlines()
            try:
                out.unlink(missing_ok=True)
            except OSError:
                pass
            raise RuntimeError("保存失败" + (f"：{err[-1][:160]}" if err else f"（FFmpeg 退出码 {r.returncode}）"))
        ses.final_path = str(out)

    # ---------------- 主线程收尾 / 事件 ----------------
    def _emit_tick(self):
        if self.state not in ("recording", "paused"):
            return
        el = self.elapsed()
        # 开始几秒还没收到任何画面 -> 采集失败
        ses = self._session
        if ses is not None and ses.encoder is not None and self.state == "recording":
            if el > 4.0 and not ses.encoder._launched and not ses.encoder.error:
                self.warning.emit("没有收到画面，录制已取消")
                self.discard()
                return
            if ses.encoder.error and not ses.stopping.is_set():
                msg = ses.encoder.error
                self._tick_timer.stop()
                self.discard()
                QtCore.QTimer.singleShot(0, lambda: self.warning.emit(msg))
                return
        self.tick.emit(el, self.current_size())

    def _set_state(self, st: str):
        if st != self.state:
            self.state = st
            self.state_changed.emit(st)

    def _fail(self, msg: str):
        self.warning.emit(msg)

    def _finish(self, info: dict):
        if self._opts is None:
            self._opts = {}
        self._session = None
        self._opts = {}
        self._accum = 0.0
        self._since = None
        self.count_left = 0
        self._set_state("idle")
        self.finished.emit(info)

    def shutdown(self):
        """退出程序时调用：尽量把正在进行的录制保存下来。"""
        self._count_timer.stop()
        if self.state == "countdown":
            self.count_left = 0
            self._set_state("idle")
            return
        if self.state in ("recording", "paused"):
            self.stop()
        if self._final_thread is not None and self._final_thread.is_alive():
            self._final_thread.join(timeout=20)


def _unique_output(out_dir: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    p = out_dir / f"录屏_{stamp}.mp4"
    n = 2
    while p.exists():
        p = out_dir / f"录屏_{stamp}_{n}.mp4"
        n += 1
    return p
# -*- coding: utf-8 -*-
"""录屏页：全屏 / 区域 / 窗口录制，系统声音与麦克风，暂停继续，最近录制列表。"""
from __future__ import annotations

import ctypes
import math
import os
import subprocess
import time
from ctypes import wintypes

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.config import cfg
from ...services.recorder import FRAME_RATES, QUALITIES, fmt_duration
from ..region_select import pick_region
from ..theme import G, W, icon_font, theme, ui_font
from ..widgets import (Card, Hoverable, IconButton, Label, PillButton, Segmented, Themed,
                       fmt_bytes, hbox, painter, vbox)
from .base import Page
from .system import styled_menu

Qt = QtCore.Qt
RED = QtGui.QColor("#ff453a")
QKEYS = ["light", "standard", "high"]
MODES = ["full", "region", "window"]
MODE_LABELS = {"full": "全屏", "region": "区域", "window": "窗口"}

_u32 = ctypes.WinDLL("user32")
_u32.IsWindow.argtypes = [wintypes.HWND]
_u32.IsWindow.restype = wintypes.BOOL
_u32.IsIconic.argtypes = [wintypes.HWND]
_u32.IsIconic.restype = wintypes.BOOL
_u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_u32.GetWindowTextW.restype = ctypes.c_int


def _window_title(hwnd: int) -> str:
    try:
        buf = ctypes.create_unicode_buffer(512)
        _u32.GetWindowTextW(int(hwnd), buf, 512)
        return buf.value
    except Exception:  # noqa: BLE001
        return ""


# ============================================================ 小部件
class Chip(Hoverable):
    """开关胶囊：开启时用主题强调色填充。"""
    toggled = QtCore.Signal(bool)

    def __init__(self, text: str, glyph: str = "", on: bool = False, parent=None):
        super().__init__(parent)
        self.text = text
        self.glyph = glyph
        self.on = bool(on)
        self.setFixedHeight(28)
        self._fit()
        self.clicked.connect(self._toggle)

    def _fit(self):
        fm = QtGui.QFontMetrics(ui_font(12, W.Medium))
        self.setFixedWidth(int(fm.horizontalAdvance(self.text)) + 30 + (19 if self.glyph else 0))

    def _toggle(self):
        self.on = not self.on
        self.toggled.emit(self.on)
        self.update()

    def set_on(self, on: bool):
        on = bool(on)
        if on != self.on:
            self.on = on
            self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        if self.on:
            bg = theme.on_color()
            bg.setAlphaF(min(1.0, bg.alphaF() * (0.94 + 0.06 * self._hover.x)))
        else:
            bg = theme.card(1.0 + 0.7 * self._hover.x)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        fg = theme.on_fg(0.96) if self.on else theme.text(0.74)
        p.setPen(fg)
        x = r.x() + 11
        if self.glyph:
            p.setFont(icon_font(12.5))
            p.drawText(QtCore.QRectF(x, r.y(), 16, r.height()), Qt.AlignmentFlag.AlignCenter, self.glyph)
            x += 19
        p.setFont(ui_font(12, W.Medium))
        p.drawText(QtCore.QRectF(x, r.y(), r.right() - x - 8, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text)


class AccentPill(Hoverable):
    """强调色胶囊按钮（开始录制 / 停止）。"""

    def __init__(self, text: str, glyph: str = "", height: int = 32, parent=None, color: QtGui.QColor | None = None):
        super().__init__(parent)
        self.text = text
        self.glyph = glyph
        self.color = QtGui.QColor(color or RED)
        self.setFixedHeight(height)
        self._fit()

    def _fit(self):
        fm = QtGui.QFontMetrics(ui_font(12.5, W.DemiBold))
        self.setFixedWidth(int(fm.horizontalAdvance(self.text)) + 26 + (20 if self.glyph else 0))

    def set_text(self, t: str):
        if t != self.text:
            self.text = t
            self._fit()
            self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        bg = QtGui.QColor(self.color)
        bg = bg.lighter(106 + int(10 * self._hover.x))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(QtGui.QColor("#ffffff"))
        x = r.x() + 13
        if self.glyph:
            p.setFont(icon_font(12.5))
            p.drawText(QtCore.QRectF(x, r.y(), 16, r.height()), Qt.AlignmentFlag.AlignCenter, self.glyph)
            x += 20
        p.setFont(ui_font(12.5, W.DemiBold))
        p.drawText(QtCore.QRectF(x, r.y(), r.right() - x - 10, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text)


class RecStatus(QtWidgets.QWidget, Themed):
    """左侧状态区：红点 / 大计时 / 摘要文字。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = "idle"
        self.elapsed = 0.0
        self.size = 0
        self.count_left = 0
        self.sub = ""
        self.notice = ""
        self.notice_err = False
        self.setMinimumHeight(62)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self._t = QtCore.QTimer(self, interval=33, timeout=self._tick)
        self._hook_theme()

    def _tick(self):
        if self.state in ("recording", "countdown"):
            self.update()
        else:
            self._t.stop()

    def set_state(self, st: str):
        self.state = st
        if st in ("recording", "countdown"):
            if not self._t.isActive():
                self._t.start()
        else:
            self._t.stop()
        self.update()

    def set_sub(self, text: str):
        if text != self.sub:
            self.sub = text
            self.update()

    def set_notice(self, msg: str, err: bool = False):
        self.notice = msg or ""
        self.notice_err = bool(err)
        self.update()

    def set_tick(self, elapsed: float, size: int, sub: str | None = None):
        self.elapsed = elapsed
        self.size = size
        if sub is not None and sub != self.sub:
            self.sub = sub
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        st = self.state
        cy = 26.0
        x = 2.0
        big_font = ui_font(28, W.DemiBold, num=True)
        if st == "paused":
            p.setFont(icon_font(18))
            p.setPen(RED)
            p.drawText(QtCore.QRectF(x, cy - 12, 22, 24), Qt.AlignmentFlag.AlignCenter, G.PAUSE)
            x += 28
            big, big_col = fmt_duration(self.elapsed), theme.text(0.6)
        elif st == "recording":
            t = time.monotonic()
            pulse = 0.5 + 0.5 * math.sin(t * 3.6)
            p.setPen(Qt.PenStyle.NoPen)
            ring = 6.0 + 5.0 * pulse
            c = QtGui.QColor(RED)
            c.setAlphaF(0.22 + 0.28 * (1 - pulse))
            p.setBrush(c)
            p.drawEllipse(QtCore.QPointF(x + 11, cy), ring, ring)
            p.setBrush(RED)
            p.drawEllipse(QtCore.QPointF(x + 11, cy), 5.5, 5.5)
            x += 28
            big, big_col = fmt_duration(self.elapsed), theme.text(0.96)
        elif st == "countdown":
            t = time.monotonic()
            pulse = 0.5 + 0.5 * math.sin(t * 5.0)
            p.setPen(Qt.PenStyle.NoPen)
            c = QtGui.QColor(RED)
            c.setAlphaF(0.20 + 0.25 * (1 - pulse))
            p.setBrush(c)
            p.drawEllipse(QtCore.QPointF(x + 11, cy), 9.0, 9.0)
            p.setBrush(RED)
            p.drawEllipse(QtCore.QPointF(x + 11, cy), 5.5, 5.5)
            x += 28
            big, big_col = str(max(1, self.count_left)), RED
        elif st == "finalizing":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.text(0.35))
            p.drawEllipse(QtCore.QPointF(x + 11, cy), 5.5, 5.5)
            x += 28
            big, big_col, big_font = "正在保存…", theme.text(0.85), ui_font(21, W.DemiBold)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(RED)
            p.drawEllipse(QtCore.QPointF(x + 11, cy), 5.5, 5.5)
            x += 28
            big, big_col = fmt_duration(self.elapsed), theme.text(0.9)
        p.setFont(big_font)
        p.setPen(big_col)
        fm = QtGui.QFontMetrics(big_font)
        p.drawText(QtCore.QRectF(x, cy - 20, fm.horizontalAdvance(big) + 8, 40),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, big)
        # 第二行
        sub = self.notice or self.sub
        if self.notice:
            col = QtGui.QColor("#ff6b6b") if self.notice_err else theme.text(0.86)
        else:
            col = theme.text2()
        p.setFont(ui_font(12))
        p.setPen(col)
        avail = r.width() - x - 4
        fm2 = QtGui.QFontMetrics(p.font())
        p.drawText(QtCore.QRectF(x, cy + 16, max(10, avail), 20),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm2.elidedText(sub, Qt.TextElideMode.ElideRight, int(max(10, avail))))


class RecRow(Hoverable):
    """最近录制的一行：点击播放；右侧打开所在文件夹 / 删除。"""
    play = QtCore.Signal(str)
    reveal = QtCore.Signal(str)
    remove = QtCore.Signal(str)

    def __init__(self, info: dict, parent=None):
        super().__init__(parent)
        self.info = info
        self._hot = ""
        self.setFixedHeight(40)
        self.setMouseTracking(True)

    def _rects(self):
        cy = self.height() / 2.0
        rm = QtCore.QRectF(self.width() - 28, cy - 12, 24, 24)
        rv = QtCore.QRectF(self.width() - 54, cy - 12, 24, 24)
        return rv, rm

    def mouseMoveEvent(self, e):
        rv, rm = self._rects()
        pos = e.position()
        hot = "remove" if rm.adjusted(-3, -4, 3, 4).contains(pos) else (
            "reveal" if rv.adjusted(-3, -4, 3, 4).contains(pos) else "")
        if hot != self._hot:
            self._hot = hot
            self.setToolTip({"reveal": "打开所在文件夹", "remove": "删除"}.get(hot, self.info.get("path", "")))
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self._hot = ""
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            rv, rm = self._rects()
            pos = e.position()
            if rm.adjusted(-3, -4, 3, 4).contains(pos):
                self.remove.emit(self.info["path"])
                return
            if rv.adjusted(-3, -4, 3, 4).contains(pos):
                self.reveal.emit(self.info["path"])
                return
            self.play.emit(self.info["path"])
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0, 1, 0, -1)
        if self._hover.x > 0.01:
            c = theme.hover()
            c.setAlphaF(c.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, 12, 12)
        cy = r.center().y()
        cr = QtCore.QRectF(8, cy - 13, 26, 26)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card(1.5))
        p.drawEllipse(cr)
        p.setFont(icon_font(11.5))
        p.setPen(theme.text(0.9))
        p.drawText(cr, Qt.AlignmentFlag.AlignCenter, G.PLAY)
        rv, rm = self._rects()
        tx = cr.right() + 10
        tw = max(20.0, rv.left() - 8 - tx)
        name = self.info.get("name", "")
        meta = f"{fmt_bytes(self.info.get('size', 0))} · {time.strftime('%m-%d %H:%M', time.localtime(self.info.get('mtime', 0)))}"
        p.setFont(ui_font(12.5, W.Medium))
        p.setPen(theme.text(0.95))
        p.drawText(QtCore.QRectF(tx, r.top() + 3, tw, 19),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   QtGui.QFontMetrics(p.font()).elidedText(name, Qt.TextElideMode.ElideMiddle, int(tw)))
        p.setFont(ui_font(11))
        p.setPen(theme.text2())
        p.drawText(QtCore.QRectF(tx, r.top() + 21, tw, 15),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, meta)
        for rect, kind, glyph in ((rv, "reveal", G.FOLDER), (rm, "remove", G.TRASH)):
            if self._hot == kind:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.hover())
                p.drawEllipse(rect.adjusted(1, 1, -1, -1))
            p.setFont(icon_font(12))
            p.setPen(theme.text(0.8 if kind == "reveal" else 0.62))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph)


# ============================================================ 页面
class RecorderPage(Page):
    key, glyph, title, height = "rec", G.RECORD, "录屏", 390

    def __init__(self, ctx):
        super().__init__(ctx)
        self.rec = ctx.recorder
        self.state = "idle"
        self.window: dict | None = None
        self._overlay = None
        self._notice_seq = 0
        self._screen_inited = False

        # ---- 从配置恢复 ----
        raw = cfg.get("recorder") or {}
        self.mode = cfg.get("recorder.mode", "full")
        if self.mode not in MODES:
            self.mode = "full"
        self.quality = cfg.get("recorder.quality", "standard")
        if self.quality not in QUALITIES:
            self.quality = "standard"
        try:
            self.fps = int(cfg.get("recorder.fps", 30))
        except (TypeError, ValueError):
            self.fps = 30
        if self.fps not in FRAME_RATES:
            self.fps = 30
        self.sys_audio = bool(cfg.get("recorder.system_audio", True))
        self.mic = bool(cfg.get("recorder.microphone", False))
        self.cursor = bool(cfg.get("recorder.cursor", True))
        try:
            self.countdown = int(cfg.get("recorder.countdown", 3) or 0)
        except (TypeError, ValueError):
            self.countdown = 3
        self.countdown = max(0, min(10, self.countdown))
        try:
            self.screen_idx = max(0, int(cfg.get("recorder.screen_index", 0) or 0))
        except (TypeError, ValueError):
            self.screen_idx = 0
        self.region = self._clean_region(cfg.get("recorder.last_region"))
        self.window = self._clean_window(cfg.get("recorder.last_window"))
        self._screen_inited = "screen_index" in raw

        # ---- 状态卡片 ----
        self.status = RecStatus()
        self.b_start = AccentPill("开始录制", G.RECORD, height=32)
        self.b_pause = PillButton("暂停", G.PAUSE, height=30)
        self.b_stop = AccentPill("停止", G.STOP, height=32)
        self.b_discard = IconButton(G.TRASH, 30, 13, "丢弃本次录制")
        self.b_cancel = PillButton("取消", "", height=30)
        self.b_start.clicked.connect(self.start_recording)
        self.b_pause.clicked.connect(self._toggle_pause)
        self.b_stop.clicked.connect(self._stop)
        self.b_discard.clicked.connect(self._discard)
        self.b_cancel.clicked.connect(self._cancel)
        card_status = Card(radius=18)
        card_status.setLayout(hbox((self.status, 1), self.b_discard, self.b_pause, self.b_stop,
                                   self.b_cancel, self.b_start, spacing=6, margins=(16, 10, 12, 10)))

        # ---- 模式卡片 ----
        self.seg_mode = Segmented([MODE_LABELS[m] for m in MODES], height=28)
        self.seg_mode.setFixedWidth(174)
        self.seg_mode.set_index(MODES.index(self.mode))
        self.seg_mode.changed.connect(self._on_mode_index)
        self.b_screen = PillButton("屏幕", G.MONITOR, height=28)
        self.b_screen.clicked.connect(self._cycle_screen)
        self.b_region = PillButton("选择区域", G.SNIP, height=28)
        self.b_region.clicked.connect(self._choose_region)
        self.lbl_region = Label("未选择", 12, level=2)
        self.b_window = PillButton("选择窗口", G.WINDOWS, height=28)
        self.b_window.clicked.connect(self._choose_window)
        self.lbl_window = Label("未选择", 12, level=2)
        card_mode = Card(radius=16)
        card_mode.setLayout(hbox(self.seg_mode, self.b_screen, self.b_region, self.lbl_region,
                                 self.b_window, self.lbl_window, None, spacing=8, margins=(10, 8, 12, 8)))

        # ---- 选项卡片 ----
        self.chip_sys = Chip("系统声音", G.VOLUME, on=self.sys_audio)
        self.chip_mic = Chip("麦克风", G.LIVE, on=self.mic)
        self.chip_cursor = Chip("鼠标指针", G.POINTER, on=self.cursor)
        self.chip_sys.toggled.connect(lambda on: self._set_opt("system_audio", on))
        self.chip_mic.toggled.connect(lambda on: self._set_opt("microphone", on))
        self.chip_cursor.toggled.connect(lambda on: self._set_opt("cursor", on))
        self.seg_fps = Segmented([str(f) for f in FRAME_RATES], height=26)
        self.seg_fps.setFixedWidth(114)
        self.seg_fps.set_index(FRAME_RATES.index(self.fps))
        self.seg_fps.changed.connect(self._on_fps)
        self.seg_q = Segmented([QUALITIES[k]["label"] for k in QKEYS], height=26)
        self.seg_q.setFixedWidth(138)
        self.seg_q.set_index(QKEYS.index(self.quality))
        self.seg_q.changed.connect(self._on_quality)
        row1 = hbox(Label("声音", 11.5, level=2), self.chip_sys, self.chip_mic, None, spacing=6)
        row2 = hbox(Label("画面", 11.5, level=2), self.chip_cursor, None,
                    Label("帧率", 11.5, level=2), self.seg_fps, 4,
                    Label("画质", 11.5, level=2), self.seg_q, spacing=6)
        card_opt = Card(radius=16)
        card_opt.setLayout(vbox(row1, row2, spacing=6, margins=(14, 8, 12, 8)))

        # ---- 最近录制 ----
        self.lbl_recent = Label("最近录制", 12, W.DemiBold, level=2)
        self.b_open = PillButton("打开文件夹", G.OPEN, height=26)
        self.b_open.clicked.connect(lambda: self.rec.open_output_dir())
        recent_head = hbox(self.lbl_recent, None, self.b_open, spacing=6)
        self.recent_lay = QtWidgets.QVBoxLayout()
        self.recent_lay.setContentsMargins(0, 0, 0, 0)
        self.recent_lay.setSpacing(4)
        self.setLayout(vbox(card_status, card_mode, card_opt, recent_head, self.recent_lay, None, spacing=8))

        # ---- 服务信号 ----
        self.rec.state_changed.connect(self._on_state)
        self.rec.tick.connect(self._on_tick)
        self.rec.finished.connect(self._on_finished)
        self.rec.warning.connect(self._on_warning)

        self._apply_mode_ui()
        self._apply_state(self.rec.state)
        self.refresh_recent()

    # ---------------- 配置辅助 ----------------
    def _screens(self) -> list[QtGui.QScreen]:
        return QtGui.QGuiApplication.screens()

    def _save(self, key: str, value):
        cfg.set(f"recorder.{key}", value)

    def _clean_region(self, r):
        try:
            if not isinstance(r, dict):
                return None
            if float(r.get("w", 0)) < 16 or float(r.get("h", 0)) < 16:
                return None
            out = {"screen": int(r.get("screen", 0)), "x": int(round(float(r["x"]))), "y": int(round(float(r["y"]))),
                   "w": int(round(float(r["w"]))), "h": int(round(float(r["h"])))}
            if out["x"] < 0 or out["y"] < 0:
                return None
            return out
        except (TypeError, ValueError, KeyError):
            return None

    def _clean_window(self, w):
        try:
            if not isinstance(w, dict):
                return None
            hwnd = int(w.get("hwnd") or 0)
            title = str(w.get("title") or "")
            if not hwnd or not title or not _u32.IsWindow(hwnd) or _window_title(hwnd) != title:
                return None
            return {"hwnd": hwnd, "title": title, "exe": str(w.get("exe") or "")}
        except (TypeError, ValueError):
            return None

    def _target_screen(self) -> QtGui.QScreen:
        screens = self._screens()
        return screens[max(0, min(len(screens) - 1, int(self.screen_idx)))]

    def _region_phys(self) -> tuple[int, int]:
        r = self.region or {}
        screens = self._screens()
        try:
            scr = screens[max(0, min(len(screens) - 1, int(r.get("screen", 0))))]
            dpr = float(scr.devicePixelRatio() or 1.0)
        except Exception:  # noqa: BLE001
            dpr = 1.0
        return round(float(r.get("w", 0)) * dpr), round(float(r.get("h", 0)) * dpr)

    # ---------------- 界面同步 ----------------
    def _apply_mode_ui(self):
        full, region, win = self.mode == "full", self.mode == "region", self.mode == "window"
        self.b_screen.setVisible(full)
        self.b_region.setVisible(region)
        self.lbl_region.setVisible(region)
        self.b_window.setVisible(win)
        self.lbl_window.setVisible(win)
        screens = self._screens()
        n = max(1, len(screens))
        self.screen_idx = max(0, min(n - 1, int(self.screen_idx)))
        scr = screens[self.screen_idx]
        dpr = float(scr.devicePixelRatio() or 1.0)
        pw, ph = round(scr.geometry().width() * dpr), round(scr.geometry().height() * dpr)
        self.b_screen.set_text((f"屏幕 {self.screen_idx + 1}/{n} · " if n > 1 else "") + f"{pw}×{ph}")
        if self.region:
            rw, rh = self._region_phys()
            self.lbl_region.setText(f"{rw} × {rh}")
        else:
            self.lbl_region.setText("未选择")
        if self.window:
            t = self.window.get("title") or "窗口"
            self.lbl_window.setText(t)
            self.lbl_window.setToolTip(t)
        else:
            self.lbl_window.setText("未选择")
            self.lbl_window.setToolTip("")
        self._sync_status()

    def _status_sub(self) -> str:
        st = self.state
        if st in ("recording", "paused"):
            parts = [MODE_LABELS.get(self.mode, ""), QUALITIES[self.quality]["label"], f"{self.fps}fps"] + self._audio_parts()
            sz = fmt_bytes(self.rec.current_size())
            return ("已暂停 · " if st == "paused" else "") + " · ".join(parts) + f" · {sz}"
        if st == "countdown":
            return "即将开始录制 · " + " · ".join([MODE_LABELS.get(self.mode, ""), QUALITIES[self.quality]["label"], f"{self.fps}fps"])
        if st == "finalizing":
            return "正在合并音视频并写入文件…"
        parts = [MODE_LABELS.get(self.mode, "")]
        if self.mode == "region" and self.region:
            rw, rh = self._region_phys()
            parts.append(f"{rw}×{rh}")
        if self.mode == "window" and self.window:
            parts.append((self.window.get("title") or "")[:14])
        parts += [QUALITIES[self.quality]["label"], f"{self.fps}fps"] + self._audio_parts()
        if self.countdown:
            parts.append(f"{self.countdown}秒倒计时")
        return " · ".join(p for p in parts if p)

    def _audio_parts(self) -> list[str]:
        out = []
        if self.sys_audio:
            out.append("系统声音")
        if self.mic:
            out.append("麦克风")
        return out

    def _sync_status(self):
        self.status.set_state(self.state)
        self.status.count_left = self.rec.count_left
        self.status.elapsed = self.rec.elapsed() if self.state in ("recording", "paused") else 0.0
        self.status.set_sub(self._status_sub())

    def _apply_state(self, st: str):
        self.state = st
        self._sync_status()
        self.b_start.setVisible(st == "idle")
        self.b_cancel.setVisible(st == "countdown")
        active = st in ("recording", "paused")
        self.b_pause.setVisible(active)
        self.b_stop.setVisible(active)
        self.b_discard.setVisible(active)
        if active:
            paused = st == "paused"
            self.b_pause.set_text("继续" if paused else "暂停")
            self.b_pause.glyph = G.PLAY if paused else G.PAUSE
            self.b_pause.update()

    def _notice(self, msg: str, err: bool = False, ttl: int = 3500):
        self.status.set_notice(msg, err)
        self._notice_seq += 1
        seq = self._notice_seq

        def clear():
            if self._notice_seq == seq:
                self.status.set_notice("")
        QtCore.QTimer.singleShot(ttl, clear)

    # ---------------- 选项事件 ----------------
    def _set_opt(self, key: str, on: bool):
        setattr(self, key, bool(on))
        self._save(key, bool(on))
        self._sync_status()

    def _on_mode_index(self, i: int):
        if self.state != "idle":
            self.seg_mode.set_index(MODES.index(self.mode))
            return
        self.mode = MODES[i]
        self._save("mode", self.mode)
        self._apply_mode_ui()

    def _on_fps(self, i: int):
        if self.state != "idle":
            self.seg_fps.set_index(FRAME_RATES.index(self.fps))
            return
        self.fps = FRAME_RATES[i]
        self._save("fps", self.fps)
        self._sync_status()

    def _on_quality(self, i: int):
        if self.state != "idle":
            self.seg_q.set_index(QKEYS.index(self.quality))
            return
        self.quality = QKEYS[i]
        self._save("quality", self.quality)
        self._sync_status()

    def _cycle_screen(self):
        if self.state != "idle":
            return
        n = len(self._screens())
        if n <= 1:
            return
        self.screen_idx = (self.screen_idx + 1) % n
        self._save("screen_index", self.screen_idx)
        self._apply_mode_ui()

    def load_cfg(self):
        """外部改配置 / 重新加载配置后调用。"""
        self.mode = cfg.get("recorder.mode", "full")
        if self.mode not in MODES:
            self.mode = "full"
        self.quality = cfg.get("recorder.quality", "standard")
        if self.quality not in QUALITIES:
            self.quality = "standard"
        try:
            fps = int(cfg.get("recorder.fps", 30))
        except (TypeError, ValueError):
            fps = 30
        self.fps = fps if fps in FRAME_RATES else 30
        self.sys_audio = bool(cfg.get("recorder.system_audio", True))
        self.mic = bool(cfg.get("recorder.microphone", False))
        self.cursor = bool(cfg.get("recorder.cursor", True))
        try:
            self.countdown = max(0, min(10, int(cfg.get("recorder.countdown", 3) or 0)))
        except (TypeError, ValueError):
            self.countdown = 3
        self.region = self._clean_region(cfg.get("recorder.last_region"))
        self.window = self._clean_window(cfg.get("recorder.last_window"))
        self.seg_mode.set_index(MODES.index(self.mode))
        self.seg_fps.set_index(FRAME_RATES.index(self.fps))
        self.seg_q.set_index(QKEYS.index(self.quality))
        self.chip_sys.set_on(self.sys_audio)
        self.chip_mic.set_on(self.mic)
        self.chip_cursor.set_on(self.cursor)
        self._apply_mode_ui()

    # ---------------- 区域 / 窗口选择 ----------------
    def _choose_region(self):
        if self.state != "idle":
            return
        scr = self._target_screen()
        isl = self.island
        self._save("screen_index", self.screen_idx)
        st = {"done": False}
        if isl is not None:
            isl.locks.add("select")
            isl.hide()

        def done(res):
            if st["done"]:                        # 看门狗 / closeEvent / _finish 都可能触发，只认第一次
                return
            st["done"] = True
            self._overlay = None
            if isl is not None:
                isl.locks.discard("select")
                isl.show()
                isl.expand("rec")
                isl._kick()
            if res and res.get("w", 0) >= 16 and res.get("h", 0) >= 16:
                res["screen"] = int(res.get("screen", self.screen_idx))
                self.region = res
                self._save("last_region", res)
                self._apply_mode_ui()
                rw, rh = self._region_phys()
                self._notice(f"已选择录制区域：{rw} × {rh}", ttl=2800)

        def show():
            try:
                self._overlay = pick_region(scr, self.screen_idx, done)
            except Exception as e:  # noqa: BLE001
                done(None)
                self._notice(f"无法打开区域选择：{e}", err=True)
                return

            def watch():
                # 看门狗：遮罩没弹出来 / 被最小化 / 被关掉却没回调时，别让灵动岛一直藏着
                ov = self._overlay
                if ov is None or st["done"]:
                    return
                try:
                    if ov.isVisible() and not ov.isMinimized():
                        return
                except RuntimeError:                  # 遮罩对象已被销毁
                    done(None)
                    return
                done(None)
                try:
                    ov.hide()
                except RuntimeError:
                    pass

            QtCore.QTimer.singleShot(1000, watch)
            QtCore.QTimer.singleShot(2600, watch)

        QtCore.QTimer.singleShot(180, show)

    def _choose_window(self):
        if self.state != "idle":
            return
        wins = []
        try:
            wins = self.ctx.windows.list_windows()
        except Exception:  # noqa: BLE001
            wins = []
        m = styled_menu(self)
        if not wins:
            a = m.addAction("没有可录制的窗口")
            a.setEnabled(False)
        for w in wins[:24]:
            title = (w.get("title") or w.get("exe") or "窗口").replace("&", "&&")
            act = m.addAction("    " + title[:60])
            img = w.get("icon")
            if isinstance(img, QtGui.QImage) and not img.isNull():
                act.setIcon(QtGui.QIcon(QtGui.QPixmap.fromImage(img)))
            act.setToolTip(w.get("title") or "")
            act.triggered.connect(lambda _=False, ww=w: self._set_window(ww))
        isl = self.island
        if isl is not None:
            isl.locks.add("menu")
            m.aboutToHide.connect(lambda: isl.locks.discard("menu"))
        m.popup(QtGui.QCursor.pos())

    def _set_window(self, w: dict):
        hwnd = int(w.get("hwnd") or 0)
        if not hwnd:
            return
        self.window = {"hwnd": hwnd, "title": str(w.get("title") or "窗口"), "exe": str(w.get("exe") or "")}
        self._save("last_window", self.window)
        self._apply_mode_ui()
        if _u32.IsIconic(hwnd):
            self._notice("该窗口已最小化，开始录制前请先还原窗口", err=True, ttl=4000)
        else:
            self._notice(f"已选择窗口：{self.window['title']}", ttl=2400)

    # ---------------- 录制控制 ----------------
    def options(self) -> dict:
        mode = self.mode
        opts = {
            "mode": mode, "fps": self.fps, "quality": self.quality, "cursor": self.cursor,
            "system_audio": self.sys_audio, "microphone": self.mic,
            "mic_device": str(cfg.get("recorder.mic_device") or ""),
            "mic_gain": 1.0, "countdown": int(self.countdown),
        }
        try:
            opts["mic_gain"] = float(cfg.get("recorder.mic_gain", 1.0) or 1.0)
        except (TypeError, ValueError):
            opts["mic_gain"] = 1.0
        screens = self._screens()
        if mode == "full":
            opts["screen"] = max(0, min(len(screens) - 1, int(self.screen_idx)))
        elif mode == "region":
            if not self.region:
                raise ValueError("请先点击「选择区域」框选要录制的范围")
            opts["region"] = dict(self.region)
            opts["screen"] = int(self.region.get("screen", 0))
        else:
            w = self.window
            if not w or not w.get("hwnd") or not _u32.IsWindow(int(w["hwnd"])):
                raise ValueError("请先点击「选择窗口」选择要录制的窗口")
            opts["hwnd"] = int(w["hwnd"])
            opts["title"] = w.get("title", "")
            opts["screen"] = max(0, min(len(screens) - 1, int(self.screen_idx)))
        return opts

    def start_recording(self) -> bool:
        if self.rec.state != "idle":
            return False
        try:
            opts = self.options()
        except ValueError as e:
            self._notice(str(e), err=True, ttl=4000)
            if self.island is not None:
                self.island.activity({"glyph": G.RECORD, "title": "录屏", "sub": str(e)}, 3.0)
            return False
        self._save("screen_index", self.screen_idx)
        ok = self.rec.start(opts)
        if ok:
            self._notice("", ttl=1)
        return ok

    def _toggle_pause(self):
        if self.rec.state == "recording":
            self.rec.pause()
        elif self.rec.state == "paused":
            self.rec.resume()

    def _stop(self):
        self.rec.stop()

    def _discard(self):
        self.rec.discard()

    def _cancel(self):
        self.rec.cancel()

    # ---------------- 服务回调 ----------------
    def _on_state(self, st: str):
        if st != "idle":
            self._notice_seq += 1
            self.status.set_notice("")
        if st == "countdown":
            self.status.count_left = self.rec.count_left
        self._apply_state(st)
        if self.island is not None:
            self.island._kick()

    def _on_tick(self, el: float, size: int):
        if self.state in ("recording", "paused"):
            self.status.set_state(self.state)
            self.status.count_left = self.rec.count_left
            self.status.set_tick(el, size, sub=self._status_sub())

    def _on_finished(self, info: dict):
        self.refresh_recent()
        if info.get("ok"):
            self._notice(f"已保存：{info.get('name', '')}", ttl=5000)
        elif info.get("cancelled"):
            self._notice("已丢弃本次录制", ttl=3000)
        else:
            self._notice(info.get("error") or "录制失败", err=True, ttl=7000)
        self._apply_state(self.rec.state)
        if self.island is not None:
            self.island._kick()

    def _on_warning(self, msg: str):
        self._notice(msg, err=True, ttl=6500)

    # ---------------- 最近录制 ----------------
    def refresh_recent(self):
        while self.recent_lay.count():
            it = self.recent_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        items = self.rec.list_recordings(3)
        if not items:
            hint = Label("还没有录制文件，点「开始录制」试试", 12, level=3, align=Qt.AlignmentFlag.AlignCenter)
            hint.setFixedHeight(42)
            self.recent_lay.addWidget(hint)
        else:
            for it in items:
                row = RecRow(it)
                row.play.connect(self._play_file)
                row.reveal.connect(self._reveal_file)
                row.remove.connect(self._remove_file)
                self.recent_lay.addWidget(row)
        self._fit_height(len(items))

    def _fit_height(self, n_rows: int):
        """按内容收紧页面高度（不依赖布局的延迟计算，避免刚增删行时量错变矮）。
        基础版式：状态卡 82 + 模式卡 44 + 选项卡 78 + 标题 26 + 间距 + 空提示 42 = 304。"""
        if n_rows <= 0:
            h = 304
        else:
            h = 304 - 42 + 40 * n_rows + 4 * (n_rows - 1)      # 每行 40，行距 4
        self.set_height(max(290, min(430, h)))

    def _play_file(self, path: str):
        try:
            os.startfile(path)  # noqa: S606
        except OSError:
            self._notice("无法打开该文件", err=True)

    def _reveal_file(self, path: str):
        try:
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        except OSError:
            self.rec.open_output_dir()

    def _remove_file(self, path: str):
        if self.rec.delete_recording(path):
            self.refresh_recent()
            self._notice("已删除录制文件", ttl=2400)

    # ---------------- 页面生命周期 ----------------
    def on_show(self):
        super().on_show()
        if not self._screen_inited:
            self._screen_inited = True
            try:
                screens = self._screens()
                if self.island is not None and self.island.scr in screens:
                    self.screen_idx = screens.index(self.island.scr)
            except Exception:  # noqa: BLE001
                pass
        self._apply_mode_ui()
        self._apply_state(self.rec.state)
        self.refresh_recent()
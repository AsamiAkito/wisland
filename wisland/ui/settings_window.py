# -*- coding: utf-8 -*-
"""独立设置窗口：左侧分类，右侧分组设置行（沿用灵动岛的主题色板与自绘控件风格）。

用法：SettingsWindow(cb).open_center()，cb 里是 app.py 提供的回调：
    island / pages / theme(mode) / expand_mode(mode) / passthrough(on) / capture(on) /
    edge_strip(on) / reset_position() / wake() / autostart_get() / autostart_set(on) /
    set_page(key, on) / reload() / edit_config() / open_data() / open_rec() / quit()
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.config import cfg
from .anim import Spring, clamp
from .navdock import SideNavDock
from .theme import G, THEME_NAMES, W, icon_font, theme, ui_font
from .widgets import (Card, Hoverable, IconButton, Label, PaintCache, PillButton, ScrollArea, Themed,
                      hbox, painter, vbox)

Qt = QtCore.Qt

WIN_W, WIN_H = 900, 640
SIDE_W = 212
RADIUS = 18

# 窗口底色（不是毛玻璃，没有身后画面可取样，用主题色板推出来的实色）
_SURFACE = {
    "dark": ((34, 34, 41), (19, 19, 24)),
    "light": ((247, 248, 251), (231, 234, 241)),
    "rouge": ((26, 20, 26), (9, 9, 11)),
}

# 主题缩略预览用的配色：bg 顶/底、小胶囊、胶囊右端的点
_PREVIEW = {
    "dark": {"bg": ("#34343e", "#18181e"), "pill": "#f4f5f8", "dot": "#3b82f6"},
    "light": {"bg": ("#fcfdff", "#dee2ec"), "pill": "#1b1d24", "dot": "#2f6fe0"},
    "rouge": {"bg": ("#2b1f27", "#0a090b"), "pill": "#ff7ca2", "dot": "#0a090b"},
    "sky": {"bg": ("#38affd", "#f6eee0"), "pill": "#ffffff", "dot": "#1667c9"},
}

PAGE_DESC = {
    "msg": "QQ / 微信 / 邮件的消息提醒记录",
    "stock": "自选股行情与涨跌幅提醒",
    "weather": "当前天气与未来几天预报",
    "ctl": "音量、亮度、WLAN、蓝牙、性能模式",
    "rec": "录屏控制与最近录制",
    "clip": "剪贴板历史",
    "trans": "剪贴板翻译与实时字幕",
    "usage": "模型与翻译的 token 用量",
    "tasks": "已打开窗口的切换与唤醒",
    "perf": "性能 / 高能模式开关与当前状态",
}

HOTKEY_LABELS = [
    ("toggle", "展开 / 收起灵动岛"),
    ("record", "开始 / 停止录屏"),
    ("record_pause", "暂停 / 继续录屏"),
    ("translate", "翻译剪贴板"),
    ("clipboard", "打开剪贴板历史"),
]

SECTIONS = [
    ("appearance", G.SUN, "外观", "主题决定灵动岛的玻璃配色，所有页面与这个设置窗口同步换肤。"),
    ("island", G.SLIDERS, "灵动岛", "展开方式、穿透与截图行为；找不到灵动岛时可以在这里把它叫回来。"),
    ("pages", G.WINDOWS, "页面", "选择展开后导航栏里出现哪些页面；隐藏的页面会停止对应的后台刷新。"),
    ("system", G.GEAR, "系统", "开机自启、配置文件、数据目录与快捷键。"),
]


def _force_foreground(w: QtWidgets.QWidget):
    """从后台进程（灵动岛不抢焦点）里把设置窗口提到最前。"""
    try:
        u = ctypes.WinDLL("user32")
        k = ctypes.WinDLL("kernel32")
        hwnd = int(w.winId())
        fg = u.GetForegroundWindow()
        tid1 = u.GetWindowThreadProcessId(fg, None)
        tid2 = k.GetCurrentThreadId()
        if tid1 and tid1 != tid2:
            u.AttachThreadInput(tid2, tid1, True)
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
        if tid1 and tid1 != tid2:
            u.AttachThreadInput(tid2, tid1, False)
    except Exception:  # noqa: BLE001
        pass


# ============================================================ 小部件
class GlyphBadge(QtWidgets.QWidget, Themed, PaintCache):
    """圆角图标徽章（页面列表用）。"""
    def __init__(self, glyph: str, size: int = 32, px: int = 14, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.px = px
        self.setFixedSize(size, size)
        self._hook_theme()

    def paintEvent(self, e):
        self.paint_cached((self.glyph, self.px, theme.pal_name), self._draw)

    def _draw(self, p: QtGui.QPainter):
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QtGui.QPen(theme.text(0.08), 1))
        p.setBrush(theme.card(1.0))
        p.drawRoundedRect(r, 9, 9)
        p.setFont(icon_font(self.px))
        p.setPen(theme.text(0.88))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.glyph)


class BrandMark(QtWidgets.QWidget, Themed, PaintCache):
    """设置窗左上角的应用标记（W 字岛，与 app 图标同一稿）：品牌蓝圆角方 + 白色 W，峰顶悬一颗胶囊。"""
    def __init__(self, size: int = 34, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._hook_theme()

    def paintEvent(self, e):
        self.paint_cached((), self._draw)

    def _draw(self, p: QtGui.QPainter):
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        g = QtGui.QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0.0, QtGui.QColor("#6FA8FF"))
        g.setColorAt(1.0, QtGui.QColor("#2C5CE2"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(r, r.width() * 58.0 / 256.0, r.width() * 58.0 / 256.0)
        # 字形按 256 画布排版（见 wisland-icon/final/wisland-w-tile.svg），整体居中缩到 0.86
        k = r.width() / 256.0

        def m(x, y):
            return QtCore.QPointF(r.left() + (128 + (x - 128) * 0.86) * k,
                                  r.top() + (128 + (y - 128) * 0.86) * k)

        pen = QtGui.QPen(QtGui.QColor(255, 255, 255), 36 * 0.86 * k)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        path = QtGui.QPainterPath(m(62, 78))
        for x, y in ((92, 188), (128, 104), (164, 188), (194, 78)):
            path.lineTo(m(x, y))
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(255, 255, 255))
        pill = QtCore.QRectF(m(100, 50), m(156, 74))
        p.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)


class Divider(QtWidgets.QWidget, Themed):
    """设置行之间的细分隔线（左右留白，很淡）。"""
    def __init__(self, inset: int = 16, parent=None):
        super().__init__(parent)
        self.inset = inset
        self.setFixedHeight(1)
        self._hook_theme()

    def paintEvent(self, e):
        p = painter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.text(0.07))
        p.drawRect(QtCore.QRectF(self.inset, 0, max(0, self.width() - self.inset * 2), 1))


class Switch(Hoverable, PaintCache):
    """开关：开启时轨道填主题强调色，滑块弹性滑动。"""
    toggled = QtCore.Signal(bool)

    def __init__(self, on: bool = False, parent=None):
        super().__init__(parent)
        self.on = bool(on)
        self.knob = Spring(1.0 if on else 0.0, 320, 0.80, 0.01)
        self.setFixedSize(46, 28)
        self.clicked.connect(self._toggle)

    def set_on(self, on: bool, emit: bool = False):
        on = bool(on)
        if on != self.on:
            self.on = on
            self.knob.to(1.0 if on else 0.0)
            self._kick()
            if emit:
                self.toggled.emit(on)

    def _toggle(self):
        self.on = not self.on
        self.knob.to(1.0 if self.on else 0.0)
        self._kick()
        self.toggled.emit(self.on)

    def _tick(self):
        self.knob.step(0.016)
        super()._tick()
        if not self.knob.rest and not self._timer.isActive():
            self._timer.start()

    def paintEvent(self, e):
        key = (self.on, round(self.knob.x, 3), round(self._hover.x, 3), round(self._press.x, 3), theme.pal_name)
        self.paint_cached(key, self._draw)

    def _draw(self, p: QtGui.QPainter):
        r = QtCore.QRectF(self.rect()).adjusted(1, 3, -1, -3)
        rad = r.height() / 2
        t = clamp(self.knob.x, 0.0, 1.0)
        off, on = theme.track(), theme.on_color()
        col = QtGui.QColor(
            round(off.red() + (on.red() - off.red()) * t),
            round(off.green() + (on.green() - off.green()) * t),
            round(off.blue() + (on.blue() - off.blue()) * t),
            round(off.alpha() + (255 - off.alpha()) * t))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(r, rad, rad)
        kr = r.height() - 5.0
        kx = r.left() + 2.5 + t * (r.width() - kr - 5.0)
        p.setBrush(QtGui.QColor(255, 255, 255, 245))
        p.drawEllipse(QtCore.QRectF(kx, r.top() + 2.5, kr, kr))


class RadioRow(Hoverable, PaintCache):
    """整行可点的单选设置项：标题 + 说明 + 右侧单选圆点。"""
    def __init__(self, title: str, sub: str = "", parent=None):
        super().__init__(parent)
        self.title = title
        self.sub = sub
        self.sel = False
        self.setFixedHeight(58 if sub else 50)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)

    def set_sel(self, on: bool):
        on = bool(on)
        if on != self.sel:
            self.sel = on
            self.update()

    def paintEvent(self, e):
        key = (self.title, self.sub, self.sel, round(self._hover.x, 3), round(self._press.x, 3), theme.pal_name)
        self.paint_cached(key, self._draw)

    def _draw(self, p: QtGui.QPainter):
        w, h = self.width(), self.height()
        if self._hover.x > 0.01:
            bg = theme.hover()
            bg.setAlphaF(bg.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(QtCore.QRectF(4, 2, w - 8, h - 4), 12, 12)
        if self.sub:
            p.setFont(ui_font(13, W.DemiBold))
            p.setPen(theme.text(0.96))
            p.drawText(QtCore.QRectF(16, 8, w - 76, 20),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.title)
            p.setFont(ui_font(11.5))
            p.setPen(theme.text2())
            p.drawText(QtCore.QRectF(16, 28, w - 76, 18),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.sub)
        else:
            p.setFont(ui_font(13, W.DemiBold))
            p.setPen(theme.text(0.96))
            p.drawText(QtCore.QRectF(16, 0, w - 76, h),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.title)
        cx, cy, rad = w - 28.0, h / 2.0, 9.0
        p.setPen(Qt.PenStyle.NoPen)
        if self.sel:
            p.setBrush(theme.accent)
            p.drawEllipse(QtCore.QPointF(cx, cy), rad, rad)
            p.setBrush(theme.on_fg())
            p.drawEllipse(QtCore.QPointF(cx, cy), 3.4, 3.4)
        else:
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(theme.text(0.30), 1.6))
            p.drawEllipse(QtCore.QPointF(cx, cy), rad - 0.8, rad - 0.8)


class ThemePicker(QtWidgets.QWidget, Themed):
    """主题选择：3 + 2 张带配色预览的小卡片（macOS 外观面板式的图文选项）。"""
    changed = QtCore.Signal(str)
    CARD_W, CARD_H, GAP = 194, 118, 12
    COLS = 3

    def __init__(self, modes, parent=None):
        super().__init__(parent)
        self.modes = [m for m, _ in modes]
        self.labels = {m: n for m, n in modes}
        self.mode = "auto"
        self._hover = -1
        self._press = -1
        rows = (len(self.modes) + self.COLS - 1) // self.COLS
        self.setFixedSize(self.COLS * self.CARD_W + (self.COLS - 1) * self.GAP,
                          rows * self.CARD_H + (rows - 1) * self.GAP)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hook_theme()

    def _rects(self):
        for i, m in enumerate(self.modes):
            r, c = divmod(i, self.COLS)
            yield m, QtCore.QRectF(c * (self.CARD_W + self.GAP), r * (self.CARD_H + self.GAP),
                                   self.CARD_W, self.CARD_H)

    def _hit(self, pos: QtCore.QPointF) -> int:
        for i, (_, r) in enumerate(self._rects()):
            if r.contains(pos):
                return i
        return -1

    def set_mode(self, mode: str):
        if mode not in self.modes:
            mode = "dark"
        if mode != self.mode:
            self.mode = mode
            self.update()

    def mousePressEvent(self, e):
        # 必须自己接住按下事件：不接的话 QWidget 默认实现会 ignore 并冒泡到
        # SettingsWindow.mousePressEvent 的 startSystemMove()，进入系统拖动循环后
        # 原地单击的松开事件被吞掉，卡片"点了没反应 / 要拖一下才切换"。
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = self._hit(e.position())
            self._hover = self._press
            self.update()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        i = self._hit(e.position())
        if i != self._hover:
            self._hover = i
            self.update()

    def leaveEvent(self, e):
        if self._hover != -1:
            self._hover = -1
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        i = self._hit(e.position())
        was = self._press
        self._press = -1
        if was != -1 or i != -1:
            self._hover = i
            self.update()
        if i >= 0 and i == was:
            m = self.modes[i]
            if m != self.mode:
                self.mode = m
                self.update()
                self.changed.emit(m)
        e.accept()

    def paintEvent(self, e):
        p = painter(self)
        for i, (m, r) in enumerate(self._rects()):
            self._paint_card(p, r, m, i == self._hover, m == self.mode, i == self._press)
        p.end()

    def _paint_card(self, p: QtGui.QPainter, r: QtCore.QRectF, mode: str, hover: bool, selected: bool, pressed: bool = False):
        rr = r.adjusted(1, 1, -1, -1)
        if pressed and not selected:
            rr = rr.adjusted(2, 2, -2, -2)          # 按下时轻微内缩，给一点"按下去"的手感
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.hover() if hover and not selected else theme.card(0.55 if not selected else 0.85))
        p.drawRoundedRect(rr, 14, 14)
        pv = QtCore.QRectF(rr.x() + 8, rr.y() + 8, rr.width() - 16, 66)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(pv, 9, 9)
        p.save()
        p.setClipPath(clip)
        if mode == "auto":
            half = pv.width() / 2
            self._paint_pal(p, QtCore.QRectF(pv.x(), pv.y(), half + 1, pv.height()), "light")
            self._paint_pal(p, QtCore.QRectF(pv.x() + half, pv.y(), half, pv.height()), "dark")
        else:
            self._paint_pal(p, pv, mode)
        p.restore()
        p.setFont(ui_font(12.5, W.DemiBold if selected else W.Medium))
        p.setPen(theme.text(0.98 if selected else 0.80))
        p.drawText(QtCore.QRectF(rr.x() + 12, pv.bottom(), rr.width() - 24, rr.bottom() - pv.bottom() - 2),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.labels.get(mode, mode))
        if selected:
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(theme.accent, 2.0))
            p.drawRoundedRect(rr.adjusted(1, 1, -1, -1), 12, 12)

    @staticmethod
    def _paint_pal(p: QtGui.QPainter, rc: QtCore.QRectF, mode: str):
        pal = _PREVIEW.get(mode, _PREVIEW["dark"])
        g = QtGui.QLinearGradient(rc.topLeft(), rc.bottomRight())
        g.setColorAt(0, QtGui.QColor(pal["bg"][0]))
        g.setColorAt(1, QtGui.QColor(pal["bg"][1]))
        p.fillRect(rc, g)
        cw, ch = rc.width() * 0.46, max(12.0, rc.height() * 0.26)
        cr = QtCore.QRectF(rc.center().x() - cw / 2, rc.center().y() - ch / 2, cw, ch)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(pal["pill"]))
        p.drawRoundedRect(cr, ch / 2, ch / 2)
        d = ch * 0.36
        p.setBrush(QtGui.QColor(pal["dot"]))
        p.drawEllipse(QtCore.QPointF(cr.right() - ch * 0.46, cr.center().y()), d / 2, d / 2)


# ============================================================ 行 / 卡片辅助
def _caption(text: str) -> QtWidgets.QHBoxLayout:
    return hbox(Label(text, 11.5, W.DemiBold, level=2), None, spacing=0, margins=(6, 2, 0, 0))


def _card(*rows: QtWidgets.QWidget) -> Card:
    c = Card(radius=16)
    lay = QtWidgets.QVBoxLayout(c)
    lay.setContentsMargins(0, 5, 0, 5)
    lay.setSpacing(0)
    for w in rows:
        lay.addWidget(w)
    c.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
    return c


def _text_col(title: str, sub: str) -> QtWidgets.QVBoxLayout:
    col = QtWidgets.QVBoxLayout()
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(1)
    col.addStretch(1)
    col.addWidget(Label(title, 13, W.DemiBold))
    if sub:
        col.addWidget(Label(sub, 11.5, level=2))
    col.addStretch(1)
    return col


def _row(title: str, sub: str = "", right=None, height: int | None = None, badge: str | None = None) -> QtWidgets.QWidget:
    w = QtWidgets.QWidget()
    w.setFixedHeight(height or (56 if sub else 50))
    lay = QtWidgets.QHBoxLayout(w)
    lay.setContentsMargins(16, 0, 14, 0)
    lay.setSpacing(12)
    if badge:
        lay.addWidget(GlyphBadge(badge, 32, 14))
    lay.addLayout(_text_col(title, sub), 1)
    if isinstance(right, QtWidgets.QLayout):
        lay.addLayout(right)
    elif right is not None:
        lay.addWidget(right)
    return w


# ============================================================ 设置窗口
class SettingsWindow(QtWidgets.QWidget):
    def __init__(self, cb: dict):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.cb = cb
        self.pages = list(cb.get("pages") or [])
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Wisland 设置")
        self.setFixedSize(WIN_W, WIN_H)
        self._placed = False
        self._section = "appearance"
        self.page_switches: dict[str, Switch] = {}
        self.expand_rows: dict[str, RadioRow] = {}

        ico = self._icon_path()
        if ico:
            self.setWindowIcon(QtGui.QIcon(ico))

        root = QtWidgets.QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 左侧栏 ----
        side = QtWidgets.QWidget()
        side.setFixedWidth(SIDE_W)
        slay = QtWidgets.QVBoxLayout(side)
        slay.setContentsMargins(12, 20, 10, 16)
        slay.setSpacing(0)
        brand = hbox(BrandMark(34),
                     vbox(Label("Wisland", 15.5, W.DemiBold), Label("设置", 11, level=2), spacing=0),
                     spacing=10, margins=(6, 0, 0, 0))
        slay.addLayout(brand)
        slay.addSpacing(18)
        self.nav = SideNavDock([(k, glyph, title) for k, glyph, title, _ in SECTIONS])
        self.nav.changed.connect(self.show_section)
        slay.addWidget(self.nav)
        slay.addStretch(1)
        slay.addLayout(hbox(Label("改动即时保存生效", 11, level=3), None, margins=(10, 0, 0, 0)))
        root.addWidget(side)

        # ---- 右侧 ----
        right = QtWidgets.QWidget()
        rlay = QtWidgets.QVBoxLayout(right)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.setSpacing(0)
        head = QtWidgets.QWidget()
        hlay = QtWidgets.QVBoxLayout(head)
        hlay.setContentsMargins(30, 28, 30, 8)
        hlay.setSpacing(2)
        self.h_title = Label("", 26, W.DemiBold)
        self.h_sub = Label("", 12.5, level=2)
        hlay.addWidget(self.h_title)
        hlay.addWidget(self.h_sub)
        rlay.addWidget(head)

        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self._pane_appearance())
        self.stack.addWidget(self._pane_island())
        self.stack.addWidget(self._pane_pages())
        self.stack.addWidget(self._pane_system())
        rlay.addWidget(self.stack, 1)
        root.addWidget(right, 1)

        self.btn_close = IconButton(G.CLOSE, 32, 13, "关闭 (Esc)", self)
        self.btn_close.clicked.connect(self.hide)
        self.btn_close.move(WIN_W - 32 - 14, 14)
        self.btn_close.raise_()

        theme.changed.connect(self._on_theme)
        self.show_section("appearance")
        self.reload()

    # ---------------- 基础 ----------------
    @staticmethod
    def _icon_path() -> str:
        from .brand import icon_path
        return icon_path()

    def _on_theme(self):
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.btn_close.move(WIN_W - 32 - 14, 14)
        self.btn_close.raise_()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QtGui.QPainterPath()
        path.addRoundedRect(r, RADIUS, RADIUS)
        p.setPen(Qt.PenStyle.NoPen)
        if theme.pal.get("tint2"):                      # 晴空渐变
            g = QtGui.QLinearGradient(r.topLeft(), QtCore.QPointF(r.left() + r.width() * 0.35, r.bottom()))
            c1, c2 = QtGui.QColor(*theme.pal["tint"]), QtGui.QColor(*theme.pal["tint2"])
            c1.setAlpha(255)
            c2.setAlpha(255)
            g.setColorAt(0, c1)
            g.setColorAt(1, c2)
            p.fillPath(path, g)
        else:
            top, bot = _SURFACE.get(theme.pal_name, _SURFACE["dark"])
            g = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
            g.setColorAt(0, QtGui.QColor(*top))
            g.setColorAt(1, QtGui.QColor(*bot))
            p.fillPath(path, g)
        # 侧栏与内容之间的细分隔
        p.setPen(QtGui.QPen(theme.text(0.07), 1))
        p.drawLine(SIDE_W, 14, SIDE_W, WIN_H - 14)
        # 外圈描边
        rg = QtGui.QLinearGradient(r.topLeft(), r.bottomLeft())
        rg.setColorAt(0, theme.rim_top())
        rg.setColorAt(1, theme.rim_bottom())
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.setPen(QtGui.QPen(QtGui.QBrush(rg), 1.0))
        p.drawPath(path)
        p.end()

    # ---------------- 四个页面 ----------------
    def _new_pane(self) -> tuple[ScrollArea, QtWidgets.QVBoxLayout]:
        sa = ScrollArea()
        lay = QtWidgets.QVBoxLayout(sa.inner)
        lay.setContentsMargins(30, 6, 30, 22)
        lay.setSpacing(10)
        return sa, lay

    def _pane_appearance(self) -> QtWidgets.QWidget:
        sa, lay = self._new_pane()
        self.theme_picker = ThemePicker(THEME_NAMES)
        self.theme_picker.changed.connect(self._on_pick_theme)
        lay.addLayout(_caption("主题"))
        lay.addWidget(self.theme_picker, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addLayout(hbox(Label("跟随背景自动：按身后画面亮度在深色 / 浅色之间切换。", 11.5, level=3),
                           None, margins=(6, 4, 0, 0)))
        lay.addStretch(1)
        return sa

    def _pane_island(self) -> QtWidgets.QWidget:
        sa, lay = self._new_pane()
        lay.addLayout(_caption("展开方式"))
        rows = []
        for m, t, s in (("hover", "悬停展开", "鼠标移上去自动展开，移开自动收起"),
                        ("always", "常驻展开", "一直保持展开，不会因鼠标移开而收起"),
                        ("never", "长关", "一直收起：悬停和单击都不展开，双击灵动岛恢复")):
            rr = RadioRow(t, s)
            rr.clicked.connect(lambda m=m: self._on_pick_expand(m))
            self.expand_rows[m] = rr
            rows.append(rr)
        lay.addWidget(_card(rows[0], Divider(), rows[1], Divider(), rows[2]))
        lay.addSpacing(4)
        lay.addLayout(_caption("行为"))
        self.sw_pt = Switch()
        self.sw_pt.toggled.connect(lambda on: self._call("passthrough", on))
        self.sw_cap = Switch(True)
        self.sw_cap.toggled.connect(lambda on: self._call("capture", on))
        self.sw_strip = Switch()
        self.sw_strip.toggled.connect(lambda on: self._call("edge_strip", on))
        lay.addWidget(_card(
            _row("可穿透", "鼠标点击直接穿过灵动岛，只保留右键菜单", self.sw_pt),
            Divider(),
            _row("参与截图 / 录屏", "关闭后，截图与录屏里不会出现灵动岛", self.sw_cap),
            Divider(),
            _row("收起时显示极简细边", "收起后只在屏幕边缘留一条 4px 细条", self.sw_strip),
        ))
        lay.addSpacing(4)
        lay.addLayout(_caption("位置"))
        btn_wake = PillButton("展开灵动岛", G.EYE, height=30)
        btn_wake.clicked.connect(lambda: self._call("wake"))
        btn_reset = PillButton("复位到顶部居中", G.REFRESH, height=30)
        btn_reset.clicked.connect(lambda: self._call("reset_position"))
        lay.addWidget(_card(
            _row("找不到灵动岛？", "立即展开它；位置跑偏了就一键复位到屏幕顶部居中",
                 hbox(btn_wake, btn_reset, spacing=8)),
        ))
        lay.addStretch(1)
        return sa

    def _pane_pages(self) -> QtWidgets.QWidget:
        sa, lay = self._new_pane()
        lay.addLayout(_caption("导航里显示的页面"))
        rows = []
        for pg in self.pages:
            if pg.key == "home":
                continue
            sw = Switch(True)
            sw.toggled.connect(lambda on, k=pg.key: self._on_pick_page(k, on))
            self.page_switches[pg.key] = sw
            rows.append(_row(pg.title, PAGE_DESC.get(pg.key, ""), sw, height=56, badge=pg.glyph))
        card = Card(radius=16)
        clay = QtWidgets.QVBoxLayout(card)
        clay.setContentsMargins(0, 5, 0, 5)
        clay.setSpacing(0)
        for i, w in enumerate(rows):
            if i:
                clay.addWidget(Divider())
            clay.addWidget(w)
        card.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        lay.addWidget(card)
        lay.addLayout(hbox(Label("主页固定显示，不能隐藏。", 11.5, level=3), None, margins=(6, 2, 0, 0)))
        lay.addStretch(1)
        return sa

    def _pane_system(self) -> QtWidgets.QWidget:
        sa, lay = self._new_pane()
        lay.addLayout(_caption("启动"))
        self.sw_auto = Switch()
        self.sw_auto.toggled.connect(lambda on: self._call("autostart_set", on))
        lay.addWidget(_card(_row("开机自启", "登录 Windows 后自动启动 Wisland", self.sw_auto)))
        lay.addSpacing(4)
        lay.addLayout(_caption("配置"))
        b_reload = PillButton("重新加载", G.REFRESH, height=30)
        b_reload.clicked.connect(lambda: self._call("reload"))
        b_edit = PillButton("打开", G.OPEN, height=30)
        b_edit.clicked.connect(lambda: self._call("edit_config"))
        b_data = PillButton("打开", G.FOLDER, height=30)
        b_data.clicked.connect(lambda: self._call("open_data"))
        b_rec = PillButton("打开", G.FOLDER, height=30)
        b_rec.clicked.connect(lambda: self._call("open_rec"))
        lay.addWidget(_card(
            _row("重新加载配置", "改完 config.json 后立即生效，不用重启", b_reload),
            Divider(),
            _row("编辑 config.json", "用默认编辑器打开配置文件", b_edit),
            Divider(),
            _row("打开数据目录", "录屏、剪贴板、日志都在这里", b_data),
            Divider(),
            _row("打开录屏文件夹", "查看已保存的录制文件", b_rec),
        ))
        lay.addSpacing(4)
        lay.addLayout(_caption("快捷键"))
        hk_rows = []
        hotkeys = cfg.get("hotkeys") or {}
        for k, label in HOTKEY_LABELS:
            hk_rows.append(_row(label, "", Label(str(hotkeys.get(k, "")), 12.5, W.DemiBold, num=True,
                                                 align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                                height=36))
        card = Card(radius=16)
        klay = QtWidgets.QVBoxLayout(card)
        klay.setContentsMargins(0, 5, 0, 5)
        klay.setSpacing(0)
        for i, w in enumerate(hk_rows):
            if i:
                klay.addWidget(Divider())
            klay.addWidget(w)
        card.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        lay.addWidget(card)
        lay.addLayout(hbox(Label("改 config.json 的 hotkeys 后，点「重新加载配置」生效。", 11.5, level=3),
                           None, margins=(6, 2, 0, 0)))
        lay.addSpacing(4)
        lay.addLayout(_caption("其他"))
        b_quit = PillButton("退出 Wisland", G.POWER, height=30)
        b_quit.clicked.connect(lambda: self._call("quit"))
        lay.addWidget(_card(_row("退出 Wisland", "关闭灵动岛和所有后台服务（正在录屏会先保存）", b_quit)))
        lay.addStretch(1)
        return sa

    # ---------------- 交互 ----------------
    def _call(self, name: str, *args):
        fn = self.cb.get(name)
        if fn is not None:
            try:
                fn(*args)
            except Exception as e:  # noqa: BLE001
                print("设置操作失败:", name, repr(e))
        self.reload()

    def _on_pick_theme(self, mode: str):
        self._call("theme", mode)

    def _on_pick_expand(self, mode: str):
        self._call("expand_mode", mode)

    def _on_pick_page(self, key: str, on: bool):
        self._call("set_page", key, on)

    def show_section(self, key: str):
        idx = next((i for i, (k, *_) in enumerate(SECTIONS) if k == key), 0)
        self._section = SECTIONS[idx][0]
        self.nav.set_current(self._section)
        self.stack.setCurrentIndex(idx)
        for k, _, title, sub in SECTIONS:
            if k == self._section:
                self.h_title.setText(title)
                self.h_sub.setText(sub)
                break

    def reload(self):
        """从 cfg / 灵动岛同步所有开关与选项的当前状态（不触发信号）。"""
        isl = self.cb.get("island")
        self.theme_picker.set_mode(cfg.get("island.theme", "auto"))
        mode = isl.expand_mode() if isl is not None else cfg.get("island.expand_mode", "hover")
        for k, r in self.expand_rows.items():
            r.set_sel(k == mode)
        self.sw_pt.set_on(bool(isl.passthrough()) if isl is not None else False)
        self.sw_cap.set_on(bool(isl.capture_visible()) if isl is not None else True)
        self.sw_strip.set_on(bool(cfg.get("island.edge_strip", False)))
        try:
            self.sw_auto.set_on(bool(self.cb["autostart_get"]()))
        except Exception:  # noqa: BLE001
            pass
        keys = set(isl.nav.keys()) if isl is not None else set()
        for k, sw in self.page_switches.items():
            sw.set_on(k in keys)

    # ---------------- 窗口行为 ----------------
    def open_center(self):
        self.reload()
        if not self._placed:
            scr = QtGui.QGuiApplication.screenAt(QtGui.QCursor.pos()) or QtGui.QGuiApplication.primaryScreen()
            g = scr.availableGeometry()
            self.move(g.center() - QtCore.QPoint(WIN_W // 2, WIN_H // 2))
            self._placed = True
        self.show()
        self.raise_()
        self.activateWindow()
        _force_foreground(self)
        self.reload()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            h = self.windowHandle()
            if h is not None and h.startSystemMove():
                e.accept()
                return
        super().mousePressEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(e)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QtCore.QEvent.Type.ActivationChange and self.isActiveWindow():
            self.reload()

    def closeEvent(self, e):
        e.ignore()
        self.hide()
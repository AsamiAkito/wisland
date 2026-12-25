# -*- coding: utf-8 -*-
"""设置窗口左侧分类导航：竖排「跟手透镜 + 选中形变」导航坞（SideNavDock）。

交互与手感参考 FlClash 使用的 prism_ui（github.com/chen08209/prism_ui，GPL-3.0）里
lib/navigation_dock.dart 的 NavigationDock：
  - 选中透镜是弹簧驱动的浮点位置，可跨条目滑动，途中被速度 / 刹车加速度拉出「果冻」形变；
  - 悬停时一枚半透明透镜贴着光标在各条之间跟手滑动，条目文字 / 图标朝光标轻移；
  - 停在当前条上时，选中透镜朝光标偏 20%；
  - 按下时透镜外扩、当前条内容放大；按住拖过条目即选中，松手回弹；拖过两端有橡皮筋；
  - 滚轮逐条切换。

**独立实现**：prism_ui 是 Dart/Flutter 项目且为 GPL-3.0，源码不能搬进本项目；这里只用
PySide6 的 QPainter + Spring 按上述行为和体验自行编写，没有复制其代码。检索过 PySide6 / Qt
同栈候选（PySide6-modern-widgets、ElaWidgetTools、PyQt-Fluent-Widgets），均无同类「跟手透镜」组件。
"""
from __future__ import annotations

import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

from .anim import Spring, clamp
from .theme import W, icon_font, theme, ui_font
from .widgets import Themed, painter

Qt = QtCore.Qt

# ---- 尺寸（逻辑像素） ----
ITEM_H = 40
GAP = 4
PITCH = ITEM_H + GAP          # 相邻条目中心距
PAD_T = 6                     # 上下留白：透镜外扩 / 果冻变高不被裁
PAD_X = 2
RADIUS = 11.0

# ---- 手感参数（Prism NavigationDock 的数值，按竖排换算） ----
LENS_GROWTH = 5.0             # 按下时透镜每侧外扩
LENS_MAGNIFY = 0.08           # 按下时当前条内容放大
HOVER_LEAN = 0.20             # 悬停当前条：透镜朝光标偏 20%
HOVER_MAGNET = 0.10           # 悬停条目内容朝光标跟移的比例
HOVER_MAGNET_MAX = 4.0
JELLY_STRETCH = 0.20          # 沿滑动方向拉长（tanh 饱和）
JELLY_SQUASH = 0.15           # 刹车时反向挤压
JELLY_ASPECT = 1.4            # 厚度方向跟着反向缩放的倍率
JELLY_SPEED = 3.0             # 速度单位：条距 / 秒
JELLY_BRAKE = 25.0            # 刹车加速度单位：条距 / 秒²
DRAG_SLOP = 4
RUBBER = 0.35                 # 拖过两端的橡皮筋系数


def _mix(a: QtGui.QColor, b: QtGui.QColor, t: float) -> QtGui.QColor:
    t = clamp(t, 0.0, 1.0)
    return QtGui.QColor(round(a.red() + (b.red() - a.red()) * t),
                        round(a.green() + (b.green() - a.green()) * t),
                        round(a.blue() + (b.blue() - a.blue()) * t),
                        round(a.alpha() + (b.alpha() - a.alpha()) * t))


class SideNavDock(QtWidgets.QWidget, Themed):
    """左侧分类导航坞：items = [(key, glyph, title), ...]。"""

    changed = QtCore.Signal(str)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self._items = [(it[0], it[1], it[2]) for it in items]
        self._keys = [k for k, _, _ in self._items]
        self._index = 0
        self._hover_i: int | None = None
        self._cursor_y: float | None = None
        self._inside = False
        self._pressing = False
        self._dragging = False
        self._press_y = 0.0

        self.setFixedHeight(PAD_T * 2 + len(self._items) * PITCH - GAP)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._hook_theme()

        c0 = self._centers()[0] if self._items else 0.0
        self.lens = Spring(c0, 260, 0.60, 0.05)      # 选中透镜中心 y（可跨条滑动，带一点回弹）
        self.hover = Spring(c0, 480, 0.62, 0.05)     # 悬停透镜中心 y（跟手）
        self.hover_a = Spring(0.0, 520, 1.0, 0.01)   # 悬停存在感（条目文字提亮 / 磁吸）
        self.hover_vis = Spring(0.0, 520, 1.0, 0.01) # 悬停灰透镜的显隐（悬停当前条时隐藏）
        self.lift = Spring(0.0, 311, 0.593, 0.004)   # 按下抬升
        self.jelly = Spring(0.0, 100, 0.40, 0.003)   # 果冻拉伸
        self._v_prev = 0.0
        self._last = 0.0

        self._timer = QtCore.QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    # ---------------- 几何 ----------------
    def _rects(self) -> list[QtCore.QRectF]:
        w = float(self.width())
        return [QtCore.QRectF(PAD_X, PAD_T + i * PITCH, max(1.0, w - 2 * PAD_X), ITEM_H)
                for i in range(len(self._items))]

    def _centers(self) -> list[float]:
        return [PAD_T + i * PITCH + ITEM_H / 2.0 for i in range(len(self._items))]

    def _hit(self, y: float) -> int | None:
        for i in range(len(self._items)):
            top = PAD_T + i * PITCH - GAP / 2.0
            if top <= y <= top + ITEM_H + GAP:
                return i
        return None

    # ---------------- 公共接口 ----------------
    def keys(self) -> list[str]:
        return list(self._keys)

    def current(self) -> str:
        return self._keys[self._index]

    def set_current(self, key: str, emit: bool = False):
        i = self._keys.index(key) if key in self._keys else 0
        changed = i != self._index
        self._index = i
        self._kick()
        if changed and emit:
            self.changed.emit(key)

    def sizeHint(self) -> QtCore.QSize:
        return QtCore.QSize(200, self.height())

    # ---------------- 弹簧推进 ----------------
    def _kick(self):
        if not self._timer.isActive():
            self._last = time.perf_counter()
            self._v_prev = self.lens.v
            self._timer.start()

    def _tick(self):
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._last))
        self._last = now
        self._advance(dt)
        self.update()
        busy = (self._pressing
                or not (self.lens.rest and self.hover.rest and self.hover_a.rest
                        and self.hover_vis.rest and self.lift.rest and self.jelly.rest))
        if not busy:
            self._timer.stop()

    def _advance(self, dt: float):
        self._sync_targets()
        self.lens.step(dt)
        self.hover.step(dt)
        self.hover_a.step(dt)
        self.hover_vis.step(dt)
        self.lift.step(dt)
        self.jelly.step(dt)
        # 果冻：速度拉长，刹车挤压（单位都换算成「条距 / 秒」与「条距 / 秒²」）
        v = self.lens.v / PITCH
        a = (self.lens.v - self._v_prev) / max(dt, 1e-4) / PITCH
        self._v_prev = self.lens.v
        braking = max(0.0, -a if v > 0 else (a if v < 0 else 0.0))
        jt = JELLY_STRETCH * math.tanh(v / JELLY_SPEED) - JELLY_SQUASH * math.tanh(braking / JELLY_BRAKE)
        self.jelly.to(clamp(jt, -0.14, 0.26))

    def _sync_targets(self):
        cs = self._centers()
        if not cs:
            return
        cur = cs[self._index]
        y = self._cursor_y
        lo, hi = cs[0], cs[-1]
        # 选中透镜
        if self._dragging and y is not None:
            if y < lo:
                self.lens.to(lo - (lo - y) * RUBBER)
            elif y > hi:
                self.lens.to(hi + (y - hi) * RUBBER)
            else:
                self.lens.to(y)
        else:
            ty = cur
            if self._inside and y is not None and self._hover_i == self._index and not self._pressing:
                lim = 0.20 * ITEM_H
                ty = cur + clamp((y - cur) * HOVER_LEAN, -lim, lim)
            self.lens.to(ty)
        # 悬停透镜 / 存在感
        hovering = self._inside and y is not None and self._hover_i is not None and not self._pressing
        if y is not None and self._inside:
            self.hover.to(clamp(y, lo, hi))
        self.hover_a.to(1.0 if hovering else 0.0)
        self.hover_vis.to(1.0 if (hovering and self._hover_i != self._index) else 0.0)
        self.lift.to(1.0 if self._pressing else 0.0)

    # ---------------- 鼠标 ----------------
    def enterEvent(self, e):
        self._inside = True
        self._cursor_y = e.position().y()
        self._hover_i = self._hit(self._cursor_y)
        if self._hover_i is not None:
            self.hover.snap(clamp(self._cursor_y, self._centers()[0], self._centers()[-1]))
        self._kick()

    def leaveEvent(self, e):
        self._inside = False
        self._cursor_y = None
        if not self._pressing:
            self._hover_i = None
        self._kick()

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        y = e.position().y()
        self._press_y = y
        self._cursor_y = y
        self._inside = True
        i = self._hit(y)
        if i is None:
            return
        self._pressing = True
        self._dragging = False
        self._hover_i = i
        self.lift.to(1.0)
        if i != self._index:
            self._index = i
            self.changed.emit(self._keys[i])
        self._kick()

    def mouseMoveEvent(self, e):
        y = e.position().y()
        self._cursor_y = y
        self._inside = True
        i = self._hit(y)
        self._hover_i = i
        if self._pressing:
            if not self._dragging and abs(y - self._press_y) > DRAG_SLOP:
                self._dragging = True
            if self._dragging and i is not None and i != self._index:
                self._index = i
                self.changed.emit(self._keys[i])
        self._kick()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self._pressing = False
        self._dragging = False
        pos = e.position()
        self._cursor_y = pos.y()
        self._inside = self.rect().contains(pos.toPoint())
        self._hover_i = self._hit(pos.y()) if self._inside else None
        self.lift.to(0.0)
        self._kick()

    def wheelEvent(self, e):
        d = e.angleDelta().y()
        if not d:
            return
        i = int(clamp(self._index + (-1 if d > 0 else 1), 0, len(self._keys) - 1))
        if i != self._index:
            self._index = i
            self.changed.emit(self._keys[i])
            self._kick()
        e.accept()

    # ---------------- 绘制 ----------------
    def _lens_rect(self, cy: float, lift: float, j: float) -> QtCore.QRectF:
        w = float(self.width())
        g = LENS_GROWTH * lift
        lh = (ITEM_H - 2.0 + 2.0 * g) * (1.0 + j)
        lw = (w - 2.0 * PAD_X - 2.0 + 2.0 * g) * (1.0 - j * JELLY_ASPECT)
        lw = min(lw, w - 2.0)
        lw = max(lw, (ITEM_H + 2.0 * g) * 0.9)
        lh = max(lh, 18.0)
        return QtCore.QRectF((w - lw) / 2.0, cy - lh / 2.0, lw, lh)

    def paintEvent(self, e):
        if not self._items:
            return
        p = painter(self)
        cs = self._centers()
        rects = self._rects()
        lift = clamp(self.lift.x, 0.0, 1.35)
        j = clamp(self.jelly.x, -0.16, 0.30)
        ha = clamp(self.hover_a.x, 0.0, 1.0)
        hv = clamp(self.hover_vis.x, 0.0, 1.0)
        cur_y = self._cursor_y if (self._inside and not self._pressing) else None

        # 1) 悬停透镜（非当前条）
        if hv > 0.01:
            hr = self._lens_rect(self.hover.x, 0.0, 0.0)
            c = theme.hover()
            c.setAlphaF(clamp(c.alphaF() * hv, 0.0, 1.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(hr, RADIUS, RADIUS)

        # 2) 选中透镜
        lr = self._lens_rect(self.lens.x, lift, j)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.active_pill())
        p.drawRoundedRect(lr, RADIUS, RADIUS)

        # 3) 图标 + 文字
        #    选中文字色不跟着「选中索引」瞬间切换，而是按透镜对该条的覆盖比例渐变：
        #    透镜还在半路 / 回弹越界时，被盖住的条目文字已经变深、露在外面的保持浅色，不会出现"黑字落在深底上看不见"。
        scale = 1.0 + LENS_MAGNIFY * lift
        lh_half = (ITEM_H - 2.0 + 2.0 * LENS_GROWTH * lift) * (1.0 + j) / 2.0
        ltop, lbot = self.lens.x - lh_half, self.lens.x + lh_half
        pill_fg = theme.pill_text()
        for i, (_, glyph, title) in enumerate(self._items):
            r = rects[i]
            sel = i == self._index
            prox = clamp(1.0 - abs(self.hover.x - cs[i]) / PITCH, 0.0, 1.0) * ha
            dy = 0.0
            if cur_y is not None and prox > 0.001:
                dy = clamp((cur_y - cs[i]) * HOVER_MAGNET, -HOVER_MAGNET_MAX, HOVER_MAGNET_MAX) * prox
            cov = clamp((min(cs[i] + ITEM_H / 2.0, lbot) - max(cs[i] - ITEM_H / 2.0, ltop)) / ITEM_H * 1.06, 0.0, 1.0)
            fg = _mix(theme.text(0.72 + 0.16 * prox), pill_fg, cov)
            p.save()
            if sel and lift > 0.001:
                c = r.center()
                p.translate(c.x(), c.y() + dy)
                p.scale(scale, scale)
                p.translate(-c.x(), -c.y())
                dy = 0.0
            p.setFont(icon_font(14))
            p.setPen(fg)
            p.drawText(QtCore.QRectF(r.x() + 12, r.y() + dy, 18, r.height()), Qt.AlignmentFlag.AlignCenter, glyph)
            p.setFont(ui_font(13, W.DemiBold if cov > 0.55 else W.Medium))
            p.drawText(QtCore.QRectF(r.x() + 38, r.y() + dy, r.width() - 46, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title)
            p.restore()
        p.end()
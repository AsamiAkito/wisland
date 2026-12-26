# -*- coding: utf-8 -*-
"""录屏区域选择遮罩：在目标屏幕上显示冻结的截图，拖动鼠标框选矩形。

选定后回调 on_done({"screen": 屏幕序号, "x", "y", "w", "h"})（逻辑像素，相对该屏幕左上角）；
右键 / Esc / 窗口被关闭时回调 on_done(None)。
"""
from __future__ import annotations

import ctypes

from PySide6 import QtCore, QtGui, QtWidgets

from .theme import G, W, icon_font, ui_font
from .widgets import painter

RED = QtGui.QColor("#ff453a")


def _activate(w: QtWidgets.QWidget):
    """尽量把自己的窗口提到前台，保证 Esc 等键盘事件能收到。"""
    try:
        u = ctypes.WinDLL("user32")
        k = ctypes.WinDLL("kernel32")
        hwnd = int(w.winId())
        fg = u.GetForegroundWindow()
        tid1 = u.GetWindowThreadProcessId(fg, None)
        tid2 = k.GetCurrentThreadId()
        u.AttachThreadInput(tid2, tid1, True)
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
        u.AttachThreadInput(tid2, tid1, False)
    except Exception:  # noqa: BLE001
        pass


class RegionSelector(QtWidgets.QWidget):
    def __init__(self, screen: QtGui.QScreen, index: int, shot: QtGui.QPixmap, on_done):
        super().__init__(None, QtCore.Qt.WindowType.FramelessWindowHint | QtCore.Qt.WindowType.WindowStaysOnTopHint
                         | QtCore.Qt.WindowType.Tool)
        self.screen = screen
        self.index = index
        self.shot = shot
        self.on_done = on_done
        self.dpr = float(screen.devicePixelRatio() or 1.0)
        self.start: QtCore.QPointF | None = None
        self.cur: QtCore.QPointF | None = None
        self.dragging = False
        self._done = False
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.CursorShape.CrossCursor)
        self.setGeometry(screen.geometry())
        self.setWindowTitle("选择录制区域")
        # 冻结截图预先缩放成与控件逻辑尺寸一致（设备像素比对齐），拖动时直接贴图，不反复缩放
        lw, lh = screen.geometry().width(), screen.geometry().height()
        pw, ph = max(1, round(lw * self.dpr)), max(1, round(lh * self.dpr))
        img = QtGui.QImage(pw, ph, QtGui.QImage.Format.Format_RGB32)
        img.fill(QtGui.QColor(16, 16, 20))
        if shot is not None and not shot.isNull():
            pp = QtGui.QPainter(img)
            pp.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            pp.drawImage(QtCore.QRectF(0, 0, pw, ph), shot.toImage())
            pp.end()
        pm = QtGui.QPixmap.fromImage(img)
        pm.setDevicePixelRatio(self.dpr)
        self._bg = pm

    # ---------- 几何 ----------
    def _clamp(self, pt: QtCore.QPointF) -> QtCore.QPointF:
        return QtCore.QPointF(max(0.0, min(self.width(), pt.x())), max(0.0, min(self.height(), pt.y())))

    def _sel(self) -> QtCore.QRectF | None:
        if self.start is None or self.cur is None:
            return None
        return QtCore.QRectF(self.start, self.cur).normalized()

    # ---------- 事件 ----------
    def showEvent(self, e):
        super().showEvent(e)
        self.raise_()
        self.activateWindow()
        _activate(self)
        self.setFocus(QtCore.Qt.FocusReason.ActiveWindowFocusReason)
        try:
            self.grabKeyboard()
        except Exception:  # noqa: BLE001
            pass

    def keyPressEvent(self, e):
        if e.key() in (QtCore.Qt.Key.Key_Escape,):
            self._finish(None)
            return
        super().keyPressEvent(e)

    def mousePressEvent(self, e):
        if e.button() == QtCore.Qt.MouseButton.RightButton:
            self._finish(None)
            return
        if e.button() == QtCore.Qt.MouseButton.LeftButton:
            self.start = self._clamp(e.position())
            self.cur = self.start
            self.dragging = True
            self.update()

    def mouseMoveEvent(self, e):
        if self.dragging and self.start is not None:
            self.cur = self._clamp(e.position())
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != QtCore.Qt.MouseButton.LeftButton or not self.dragging:
            return
        self.dragging = False
        self.cur = self._clamp(e.position())
        sel = self._sel()
        if sel is not None and sel.width() >= 16 and sel.height() >= 16:
            self._finish({
                "screen": int(self.index),
                "x": int(round(sel.x())), "y": int(round(sel.y())),
                "w": int(round(sel.width())), "h": int(round(sel.height())),
            })
        else:
            self.start = self.cur = None
            self.update()

    def closeEvent(self, e):
        if not self._done:
            self._done = True
            self.on_done(None)
        super().closeEvent(e)

    def changeEvent(self, e):
        super().changeEvent(e)
        # 被最小化（例如 Win+D / 显示桌面）时无法继续框选，按取消处理，保证灵动岛能恢复显示
        if e.type() == QtCore.QEvent.Type.WindowStateChange and self.isMinimized() and not self._done:
            self._finish(None)

    def _finish(self, result):
        if self._done:
            return
        self._done = True
        try:
            self.releaseKeyboard()
        except Exception:  # noqa: BLE001
            pass
        self.hide()
        self.on_done(result)
        self.close()

    # ---------- 绘制 ----------
    def paintEvent(self, e):
        p = painter(self)
        W_, H_ = self.width(), self.height()
        full = QtCore.QRectF(0, 0, W_, H_)
        p.drawPixmap(0, 0, self._bg)
        sel = self._sel()
        active = sel is not None and sel.width() >= 1 and sel.height() >= 1

        # 暗化未选中区域
        path = QtGui.QPainterPath()
        path.setFillRule(QtCore.Qt.FillRule.OddEvenFill)
        path.addRect(full)
        if active:
            path.addRect(sel)
        p.fillPath(path, QtGui.QColor(0, 0, 0, 108 if active else 72))

        if active:
            # 选框描边 + 四角手柄
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(RED, 2))
            p.drawRect(sel.adjusted(0.5, 0.5, -0.5, -0.5))
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor("#ffffff"))
            hs = 7.0
            for cx, cy in ((sel.left(), sel.top()), (sel.right(), sel.top()),
                           (sel.left(), sel.bottom()), (sel.right(), sel.bottom())):
                p.drawRoundedRect(QtCore.QRectF(cx - hs / 2, cy - hs / 2, hs, hs), 2, 2)
            # 尺寸标签（物理像素）
            pw, ph = round(sel.width() * self.dpr), round(sel.height() * self.dpr)
            self._chip(p, sel, f"{pw} × {ph}", True)
        else:
            self._hint(p, full)

    def _pill(self, p: QtGui.QPainter, rect: QtCore.QRectF, radius: float):
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(14, 14, 18, 218))
        p.drawRoundedRect(rect, radius, radius)

    def _chip(self, p: QtGui.QPainter, sel: QtCore.QRectF, text: str, num: bool):
        p.setFont(ui_font(13, W.DemiBold, num=num))
        fm = QtGui.QFontMetrics(p.font())
        tw, th = fm.horizontalAdvance(text), fm.height()
        w, h = tw + 22, th + 12
        x = sel.left()
        y = sel.top() - h - 8
        if y < 6:
            y = sel.top() + 8
        if x + w > self.width() - 6:
            x = self.width() - w - 6
        x = max(6.0, x)
        r = QtCore.QRectF(x, y, w, h)
        self._pill(p, r, h / 2)
        p.setPen(QtGui.QColor("#ffffff"))
        p.drawText(r, QtCore.Qt.AlignmentFlag.AlignCenter, text)

    def _hint(self, p: QtGui.QPainter, full: QtCore.QRectF):
        title = "拖动鼠标框选录制区域"
        sub = "松开即选定 · 右键或 Esc 取消"
        f1, f2 = ui_font(14, W.DemiBold), ui_font(12)
        fm1, fm2 = QtGui.QFontMetrics(f1), QtGui.QFontMetrics(f2)
        w = max(fm1.horizontalAdvance(title), fm2.horizontalAdvance(sub)) + 58
        h = 62.0
        r = QtCore.QRectF((full.width() - w) / 2, 28.0, w, h)
        self._pill(p, r, 18)
        # 左侧小图标
        p.setFont(icon_font(17))
        p.setPen(QtGui.QColor("#ffffff"))
        p.drawText(QtCore.QRectF(r.left() + 12, r.top(), 26, h), QtCore.Qt.AlignmentFlag.AlignCenter, G.SNIP)
        p.setFont(f1)
        p.setPen(QtGui.QColor("#ffffff"))
        p.drawText(QtCore.QRectF(r.left() + 44, r.top() + 10, w - 52, 22),
                   QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft, title)
        p.setFont(f2)
        p.setPen(QtGui.QColor(255, 255, 255, 165))
        p.drawText(QtCore.QRectF(r.left() + 44, r.top() + 31, w - 52, 20),
                   QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft, sub)


def pick_region(screen: QtGui.QScreen, index: int, on_done):
    """在该屏幕上弹出遮罩开始框选；返回遮罩窗口（调用方不需要保存）。"""
    shot = screen.grabWindow(0)
    sel = RegionSelector(screen, index, shot, on_done)
    sel.show()
    return sel
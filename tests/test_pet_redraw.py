import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets

from wisland.ui.pages.home import PetWidget


class PetRedrawTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.w = PetWidget()
        self.w.resize(200, 100)
        self.w.move(100, 100)
        self.center = self.w.mapToGlobal(QtCore.QPoint(100, 50))
        self.cursor = self.center + QtCore.QPoint(150, 0)      # 在「靠近」范围外，也不触发闲逛
        self.patch = patch.object(QtGui.QCursor, "pos", side_effect=lambda: self.cursor)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.addCleanup(self.w.deleteLater)
        self.updates = 0
        real = self.w.update

        def counted(*a):
            self.updates += 1
            real(*a)
        self.w.update = counted

    def settle(self, timeout=3.0):
        """画到静止为止（模拟真实循环：需要重绘就渲染一次）。

        PetFace 的弹簧按真实时间推进，所以按真实时间循环（每 5ms 一次），不按次数；
        先把下一次眨眼推远，免得等待期间又开始眨眼。"""
        self.w.face.blink_at = time.monotonic() + 1000
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not self.w._tick():
                return
            self.w.grab()
            time.sleep(0.005)
        self.fail("没有静止下来")

    def ticks(self, n=100):
        before = self.updates
        for _ in range(n):
            self.w._tick()
        return self.updates - before

    def test_idle_does_not_repaint(self):
        self.settle()
        self.assertEqual(self.ticks(), 0)

    def test_cursor_move_repaints(self):
        self.settle()
        self.cursor = self.center + QtCore.QPoint(150, 40)
        self.assertGreater(self.ticks(5), 0)

    def test_spring_in_motion_keeps_repainting_until_rest(self):
        self.settle()
        self.cursor = self.center + QtCore.QPoint(-150, 40)
        n = 0
        while self.w._tick() and n < 600:
            self.w.grab()
            n += 1
        self.assertGreater(n, 3)
        self.assertLess(n, 600)
        self.assertEqual(self.ticks(), 0)

    def test_blink_repaints_then_stops(self):
        self.settle()
        self.w.face.blink_at = time.monotonic()
        self.assertGreater(self.ticks(3), 0)
        end = time.monotonic() + 2.0
        while self.w.face.blink_at <= time.monotonic() < end:   # 眨眼进行中：逐帧画到眨完
            self.w._tick()
            self.w.grab()
            time.sleep(0.005)
        self.assertGreater(self.w.face.blink_at, time.monotonic(), "眨眼没有结束并重新排期")
        self.settle()               # 眼睑弹簧回到静止后不再重绘
        self.assertEqual(self.ticks(), 0)

    def test_surprise_repaints(self):
        self.settle()
        self.w.face.react("surprise")
        self.assertGreater(self.ticks(3), 0)

    def test_near_change_repaints(self):
        self.settle()
        self.cursor = self.center
        self.assertGreater(self.ticks(3), 0)

    def test_love_mood_pulses_every_tick(self):
        # 先在远处静止下来：光标一靠近，PetFace 会随机挑表情，挑到爱心 / 大笑就永远不会静止
        self.settle()
        self.cursor = self.center
        self.w.face.mood = "love"
        self.w.face._m = "love"
        self.assertEqual(self.ticks(20), 20)

    def test_wander_is_rate_limited(self):
        self.cursor = self.center + QtCore.QPoint(5000, 0)
        self.w.face.blink_at = 1e12
        t0 = 1000.0
        before = self.updates
        for i in range(100):                    # 模拟 1.6 秒内每 16ms 一次
            self.w._tick(t0 + i * 0.016)
        n = self.updates - before
        self.assertGreater(n, 10)
        self.assertLess(n, 60)


if __name__ == "__main__":
    unittest.main()

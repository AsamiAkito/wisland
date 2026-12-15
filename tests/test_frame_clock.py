"""对齐 vblank 的帧时钟：分频、丢帧不排队、退回 QTimer、看门狗。离屏验证；真实显示器用例需设置 WISLAND_TEST_VSYNC=1。"""

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtWidgets

from wisland.ui.vsync import FrameClock


class _App:
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class FrameClockTests(_App, unittest.TestCase):
    def test_timer_fallback_keeps_qtimer_semantics(self):
        clk = FrameClock(use_vsync=False)
        self.assertFalse(clk.vsync)
        clk.setInterval(33)
        self.assertEqual(clk.interval(), 33)
        self.assertFalse(clk.isActive())
        clk.start()
        self.assertTrue(clk.isActive())
        self.assertTrue(clk._timer.isActive())
        self.assertEqual(clk._timer.interval(), 33)
        clk.stop()
        self.assertFalse(clk.isActive() or clk._timer.isActive())

    def test_divisor_matches_refresh_rate(self):
        clk = FrameClock(use_vsync=False)
        for hz, ms, want in ((120, 16, 2), (120, 33, 4), (180, 16, 3), (180, 33, 6), (60, 16, 1), (144, 16, 2)):
            clk.period = 1 / hz
            clk.setInterval(ms)
            self.assertEqual(clk._divisor(), want, (hz, ms))

    def test_pending_frame_is_dropped_not_queued(self):
        clk = FrameClock(use_vsync=False)
        clk._vsync = True                 # 模拟 vblank 模式，不启动线程
        clk._active = True
        got = []
        clk.timeout.connect(lambda: got.append(1))
        clk._pending = True
        clk._on_vtick()
        self.assertEqual(got, [1])
        self.assertFalse(clk._pending)
        clk._active = False               # 停止后送达的帧不再触发
        clk._on_vtick()
        self.assertEqual(got, [1])

    def test_fallback_switches_to_timer_while_running(self):
        clk = FrameClock(use_vsync=False)
        clk._vsync = True
        clk.setInterval(16)
        clk.start()
        clk._use_timer()
        self.assertFalse(clk.vsync)
        self.assertTrue(clk._timer.isActive())

    def test_background_thread_never_touches_qt_widgets(self):
        # 后台线程里调用 winId() 会在窗口创建前把整个帧时钟挂死（灵动岛动画全停）
        self.assertNotIn("_hwnd_getter", FrameClock._loop.__code__.co_names)
        calls = []
        clk = FrameClock(use_vsync=False, hwnd_getter=lambda: calls.append(1) or 1234)
        clk._vsync = True                 # 不启动线程，只看 start() 在主线程取 hwnd
        clk.start()
        self.assertEqual((calls, clk._hwnd), ([1], 1234))
        clk.stop()

    def test_watchdog_falls_back_when_no_vblank_arrives(self):
        clk = FrameClock(use_vsync=False, hwnd_getter=lambda: 0)
        clk._vsync = True
        clk.setInterval(33)
        clk.start()
        self.assertTrue(clk._watchdog.isActive())
        clk._check_alive()                # 250ms 内一帧都没来
        self.assertFalse(clk.vsync)
        self.assertTrue(clk._timer.isActive())
        self.assertEqual(clk._timer.interval(), 33)

    def test_watchdog_keeps_vblank_once_ticks_arrive(self):
        clk = FrameClock(use_vsync=False, hwnd_getter=lambda: 0)
        clk._vsync = True
        clk.start()
        clk._on_vtick()
        clk._check_alive()
        self.assertTrue(clk.vsync)
        clk.stop()

    @unittest.skipUnless(os.name == "nt" and os.environ.get("WISLAND_TEST_VSYNC"), "需要真实显示器")
    def test_real_vblank_clock_started_before_window_exists(self):
        w = QtWidgets.QWidget(None, QtCore.Qt.WindowType.Tool)
        clk = FrameClock(hwnd_getter=lambda: int(w.winId()))
        ts = []
        clk.timeout.connect(lambda: ts.append(time.perf_counter()))
        clk.start()                       # 与灵动岛相同：窗口显示前就开始
        QtCore.QTimer.singleShot(200, w.show)
        end = time.perf_counter() + 1.0
        while time.perf_counter() < end:
            self.app.processEvents()
        clk.shutdown()
        self.assertGreater(len(ts), 30)

    @unittest.skipUnless(os.name == "nt" and os.environ.get("WISLAND_TEST_VSYNC"), "需要真实显示器")
    def test_real_vblank_clock(self):
        w = QtWidgets.QWidget()
        w.show()
        clk = FrameClock(hwnd_getter=lambda: int(w.winId()))
        ts = []
        clk.timeout.connect(lambda: ts.append(time.perf_counter()))
        clk.start()
        end = time.perf_counter() + 1.0
        while time.perf_counter() < end:
            self.app.processEvents()
        clk.shutdown()
        self.assertGreater(len(ts), 30)


if __name__ == "__main__":
    unittest.main()

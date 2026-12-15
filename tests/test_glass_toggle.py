"""「毛玻璃背景」开关：关闭后不读截图、底色不透明、后台停止截取。离屏验证。"""

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets

from wisland.ui import theme as theme_mod
from wisland.ui.glass import Backdrop
from wisland.ui.island import Island
from wisland.ui.shape import body_path


class _App:
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class GlassToggleTests(_App, unittest.TestCase):
    def test_backdrop_pause_clears_request_and_image(self):
        b = Backdrop()
        b._want = (QtCore.QRect(0, 0, 10, 10), (0, 0, 10, 10))
        b.state = (QtGui.QImage(4, 4, QtGui.QImage.Format.Format_ARGB32), QtCore.QRect(0, 0, 10, 10), 0.4)
        self.assertTrue(b.active())
        b.pause()
        self.assertFalse(b.active())
        self.assertIsNone(b.state[0])

    def test_glass_off_paints_opaque_theme_without_reading_backdrop(self):
        path = body_path(QtCore.QRectF(10, 10, 200, 40), (0, 0, 20, 20))

        class Boom:
            @property
            def state(self):
                raise AssertionError("关闭毛玻璃时不应读取截图")

        win = SimpleNamespace(glass=lambda: False, backdrop=Boom(), body=QtCore.QRectF(10, 10, 200, 40),
                              _bd_prev=("old",), _bd_shown=("old",), _win_origin=QtCore.QPoint())
        for name in ("sky", "dark", "light", "rouge"):
            theme_mod.theme._apply(name)
            img = QtGui.QImage(240, 70, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(0)
            p = QtGui.QPainter(img)
            Island._paint_glass(win, p, path)
            p.end()
            self.assertEqual(QtGui.qAlpha(img.pixel(110, 30)), 255, name)   # 不透出身后画面
        self.assertIsNone(win._bd_prev)


if __name__ == "__main__":
    unittest.main()

"""稳定贴边时的阴影缓存：只描一次、形状变化时重建、与直接描边逐像素一致。离屏验证。"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtGui, QtWidgets

from wisland.ui.island import Island
from wisland.ui.shape import body_path


class ShadowCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _window(self, key):
        return SimpleNamespace(_shadow_key=key, _shadow_cache=None,
                               devicePixelRatioF=lambda: 1.5, _stroke_shadow=Island._stroke_shadow)

    def _paint(self, win, path, painter):
        with patch.object(Island, "_stroke_shadow", wraps=Island._stroke_shadow) as stroke:
            win._stroke_shadow = stroke
            Island._paint_shadow(win, painter, path)
            return stroke.call_count

    def test_stable_shape_strokes_once_then_reuses_pixmap(self):
        path = body_path(QtCore.QRectF(100, 0, 214, 38), (0, 0, 19, 19))
        win = self._window(("top", 19.0, (400, 0, 856, 152)))
        painter = Mock()
        self.assertEqual(self._paint(win, path, painter), 1)       # 首帧：描进缓存图
        for _ in range(5):
            self.assertEqual(self._paint(win, path, painter), 0)   # 之后只贴图
        self.assertEqual(painter.drawPixmap.call_count, 6)
        painter.strokePath.assert_not_called()

    def test_shape_change_rebuilds_cache_and_moving_shape_draws_directly(self):
        path = body_path(QtCore.QRectF(100, 0, 214, 38), (0, 0, 19, 19))
        win = self._window(("top", 19.0, (400, 0, 856, 152)))
        self._paint(win, path, Mock())
        win._shadow_key = ("top", 19.0, (400, 0, 900, 152))
        self.assertEqual(self._paint(win, path, Mock()), 1)
        win._shadow_key = None                                    # 正在变形
        painter = Mock()
        self.assertEqual(self._paint(win, path, painter), 1)
        painter.drawPixmap.assert_not_called()

    def test_cached_shadow_matches_direct_strokes(self):
        path = body_path(QtCore.QRectF(100, 20, 214, 38), (0, 0, 19, 19))
        size = QtCore.QSize(600, 150)

        def render(fn):
            img = QtGui.QImage(size * 1.5, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
            img.setDevicePixelRatio(1.5)
            img.fill(0)
            p = QtGui.QPainter(img)
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
            fn(p)
            p.end()
            return img

        direct = render(lambda p: Island._stroke_shadow(p, path))
        win = self._window(("top", 19.0, (1,)))
        cached = render(lambda p: Island._paint_shadow(win, p, path))
        worst = 0
        for y in range(direct.height()):
            for x in range(direct.width()):
                worst = max(worst, abs(QtGui.qAlpha(direct.pixel(x, y)) - QtGui.qAlpha(cached.pixel(x, y))))
        self.assertLessEqual(worst, 2)


if __name__ == "__main__":
    unittest.main()

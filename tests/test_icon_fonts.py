"""图标字体回退（Windows 10 没有 Segoe Fluent Icons）：离屏验证，不启动桌面窗口。"""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtGui, QtWidgets

from wisland.ui import theme


class IconFontTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self._saved = (list(theme.ICON_FAMILIES), theme.G.EYE_OFF, theme._icon_fonts_resolved)
        theme._icon_fonts_resolved = False
        theme.ICON_FAMILIES[:] = [theme.FLUENT_FAMILY, theme.MDL2_FAMILY]
        theme._glyph_fonts.clear()

    def tearDown(self):
        theme.ICON_FAMILIES[:], theme.G.EYE_OFF, theme._icon_fonts_resolved = self._saved
        theme._glyph_fonts.clear()

    def _resolve(self, families):
        with patch.object(QtGui.QFontDatabase, "families", return_value=families):
            theme.resolve_icon_fonts()

    def test_missing_fluent_font_never_appears_in_icon_fonts(self):
        # Windows 10：没有 Fluent 字体时不再点名它，否则缺字形时 Qt 会遍历全部系统字体
        self._resolve(["Segoe MDL2 Assets", "Segoe UI Symbol", "Segoe UI"])
        self.assertEqual(theme.icon_font(14).families(), [theme.MDL2_FAMILY])
        weather = theme.glyph_font(19, theme.FLUENT_FAMILY).families()
        self.assertNotIn(theme.FLUENT_FAMILY, weather)
        self.assertEqual(weather[0], theme.MDL2_FAMILY)
        self.assertEqual(theme.glyph_font(16, "Segoe UI Symbol").families()[0], "Segoe UI Symbol")
        self.assertEqual(theme.G.EYE_OFF, "")

    def test_installed_fluent_font_is_kept(self):
        self._resolve(["Segoe Fluent Icons", "Segoe MDL2 Assets", "Segoe UI Symbol"])
        self.assertEqual(theme.icon_font(14).families()[0], theme.FLUENT_FAMILY)
        self.assertEqual(theme.glyph_font(19, theme.FLUENT_FAMILY).families()[0], theme.FLUENT_FAMILY)
        self.assertEqual(theme.G.EYE_OFF, "")

    def test_cached_font_is_returned_as_copy(self):
        self._resolve(["Segoe MDL2 Assets"])
        f = theme.icon_font(13)
        f.setFamilies(["Arial"])
        f.setPixelSize(40)
        again = theme.icon_font(13)
        self.assertEqual(again.families(), [theme.MDL2_FAMILY])
        self.assertEqual(again.pixelSize(), 13)


if __name__ == "__main__":
    unittest.main()

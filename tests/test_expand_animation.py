"""再次展开时形状仍从小长大（不被"不回落"状态直接钉到最终尺寸）：离屏验证。"""

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from wisland.ui.anim import Spring
from wisland.ui.island import Island


class _App:
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class ExpandAnimationTests(_App, unittest.TestCase):
    def _run_floor(self, win, frames):
        """只执行 _tick 里展开态"不回落"那一段 + 弹簧推进，记录每帧宽度。"""
        widths = []
        for _ in range(frames):
            win.sw.step(1 / 60)
            win.sh.step(1 / 60)
            for sp, key in ((win.sw, "w"), (win.sh, "h")):
                if win._floor_t.get(key) != sp.target:
                    win._floor_t[key] = sp.target
                    win._floor_on[key] = sp.x >= sp.target
                if sp.x >= sp.target:
                    win._floor_on[key] = True
                elif win._floor_on.get(key):
                    sp.x, sp.v = sp.target, 0.0
            widths.append(win.sw.x)
        return widths

    def test_second_expand_to_same_size_still_animates(self):
        # 第一次展开过冲后"不回落"状态会置位；收起再展开到同样尺寸时，必须重新从小长大
        win = SimpleNamespace(sw=Spring(214, 300, 0.62, 0.2), sh=Spring(34, 300, 0.62, 0.2),
                              _floor_t={}, _floor_on={})
        win.sw.to(640, 420, 0.62)
        win.sh.to(306, 420, 0.62)
        self._run_floor(win, 60)
        self.assertTrue(win._floor_on.get("w"))
        win.sw.snap(214)                  # 收起完成
        win.sh.snap(34)
        win._floor_t.clear()              # Island.expand 里的复位
        win._floor_on.clear()
        win.sw.to(640, 420, 0.62)
        win.sh.to(306, 420, 0.62)
        widths = self._run_floor(win, 4)
        self.assertLess(widths[0], 400, "第二次展开第一帧就到了最终尺寸：动画被跳过")
        self.assertLess(widths[1], widths[3])

    def test_expand_resets_floor_state(self):
        src = Island.expand.__code__.co_names
        self.assertIn("_floor_t", src)
        self.assertIn("_floor_on", src)


if __name__ == "__main__":
    unittest.main()

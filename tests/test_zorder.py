import unittest

from wisland.services import zorder
from wisland.services.zorder import TopmostKeeper


class FakeWin32:
    def __init__(self, pids):
        self.pids = pids
        self.calls = []
        self.hooked = None
        self.unhooked = None

    def window_pid(self, hwnd):
        return self.pids.get(hwnd, 0)

    def set_window_pos(self, *a):
        self.calls.append(a)
        return True

    def set_hook(self, cb):
        self.hooked = cb
        return 123

    def unhook(self, h):
        self.unhooked = h


def make(visible=True, pids=None):
    w = FakeWin32(pids or {1: 100, 2: 999})
    state = {"ok": visible}
    k = TopmostKeeper(lambda: 0xABC, lambda: state["ok"], win32=w, own_pid=100,
                      scheduler=lambda ms, fn: fn())
    return k, w, state


class TopmostKeeperTest(unittest.TestCase):
    def test_own_process_no_raise(self):
        k, w, _ = make()
        self.assertFalse(k.on_foreground(1))
        self.assertEqual(w.calls, [])

    def test_other_process_raises_topmost_noactivate(self):
        k, w, _ = make()
        self.assertTrue(k.on_foreground(2))
        self.assertTrue(w.calls)
        hwnd, after, x, y, cx, cy, flags = w.calls[0]
        self.assertEqual(hwnd, 0xABC)
        self.assertEqual(after, zorder.HWND_TOPMOST)
        self.assertTrue(flags & zorder.SWP_NOACTIVATE)
        self.assertTrue(flags & zorder.SWP_NOOWNERZORDER)

    def test_hidden_or_fullscreen_no_raise(self):
        k, w, _ = make(visible=False)
        self.assertFalse(k.on_foreground(2))
        self.assertEqual(w.calls, [])

    def test_state_change_before_deferred_raise(self):
        w = FakeWin32({2: 999})
        state = {"ok": True}
        pending = []
        k = TopmostKeeper(lambda: 1, lambda: state["ok"], win32=w, own_pid=100,
                          scheduler=lambda ms, fn: pending.append(fn))
        k.on_foreground(2)
        state["ok"] = False  # 延迟期间进入全屏隐藏
        for fn in pending:
            fn()
        self.assertEqual(w.calls, [])

    def test_null_foreground_ignored(self):
        k, w, _ = make()
        self.assertFalse(k.on_foreground(0))

    def test_start_stop_hook(self):
        k, w, _ = make()
        self.assertTrue(k.start())
        self.assertIsNotNone(k._cb)
        k.stop()
        self.assertEqual(w.unhooked, 123)
        self.assertIsNone(k._cb)


if __name__ == "__main__":
    unittest.main()

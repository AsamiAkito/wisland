import os
import sys
import unittest

from wisland.services import appfinder
from wisland.services.appfinder import add_item, norm, remove_at, running_apps


class FakeWindows:
    def __init__(self, rows):
        self.rows = rows

    def list_windows(self, icons=True):
        return self.rows


class LauncherListTests(unittest.TestCase):
    def test_add_skips_same_path_regardless_of_slash_and_case(self):
        items = [{"name": "A", "path": "C:/Windows/notepad.exe", "exe": "notepad.exe"}]
        out, added = add_item(items, {"name": "B", "path": "c:\\windows\\NOTEPAD.exe"})
        self.assertFalse(added)
        self.assertEqual(out, items)

    def test_add_new_exe_records_exe_name(self):
        out, added = add_item([], {"name": "Calc", "path": "C:/Windows/System32/calc.exe"})
        self.assertTrue(added)
        self.assertEqual(out, [{"name": "Calc", "path": "C:/Windows/System32/calc.exe", "exe": "calc.exe"}])

    def test_add_non_exe_has_no_exe_field(self):
        out, _ = add_item([], {"name": "doc", "path": "C:/x/readme.txt"})
        self.assertNotIn("exe", out[0])

    def test_remove_at_ignores_bad_index(self):
        items = [{"path": "a"}, {"path": "b"}]
        self.assertEqual(remove_at(items, 0), [{"path": "b"}])
        self.assertEqual(remove_at(items, 5), items)
        self.assertEqual(items, [{"path": "a"}, {"path": "b"}])   # 不改原列表


class RunningAppsTests(unittest.TestCase):
    def test_dedupes_by_exe_and_skips_shell_hosts(self):
        py = sys.executable
        rows = [
            {"path": py, "exe": os.path.basename(py), "title": "one"},
            {"path": py, "exe": os.path.basename(py), "title": "two"},
            {"path": "C:\\Windows\\System32\\ApplicationFrameHost.exe", "exe": "ApplicationFrameHost.exe", "title": "x"},
            {"path": "", "exe": "", "title": "no path"},
            {"path": "C:\\nope\\missing.exe", "exe": "missing.exe", "title": "gone"},
        ]
        out = running_apps(FakeWindows(rows))
        self.assertEqual(len(out), 1)
        self.assertEqual(norm(out[0]["path"]), norm(py))
        self.assertEqual(out[0]["title"], "one")

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_file_description_reads_version_info(self):
        self.assertTrue(appfinder.file_description(os.path.expandvars("%WINDIR%/explorer.exe")))
        self.assertEqual(appfinder.file_description("C:/definitely/not/here.exe"), "")


if __name__ == "__main__":
    unittest.main()

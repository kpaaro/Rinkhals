"""file_watch.FileWatch: a callback when a file is written, through inotify.

file_watch is stdlib plus inotify_simple (Moonraker's own dependency), so it is
loaded here by file path. Its use for the external spool setting is tested in
test_mmu_bypass.py.
"""

import asyncio
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "files/4-apps/home/rinkhals/apps/40-moonraker/file_watch.py"
)


def load_file_watch_module():
    name = "file_watch_under_test"
    spec = importlib.util.spec_from_file_location(name, MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


FILE_WATCH = load_file_watch_module()


class FileWatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "setting")
        self.calls = 0

    def tearDown(self):
        self.tmp.cleanup()

    def _changed(self):
        self.calls += 1

    async def _settle(self):
        for _ in range(10):
            await asyncio.sleep(0.01)

    async def test_a_finished_write_to_the_file_calls_back(self):
        # gkapi rewrites the file in place (KS1: MODIFY then CLOSE_WRITE); one call per write.
        watch = FILE_WATCH.FileWatch(asyncio.get_running_loop(), self.path, self._changed)
        self.addCleanup(watch.close)
        for label in ("created", "rewritten"):
            with self.subTest(label):
                before = self.calls
                with open(self.path, "w") as f:
                    f.write('{"type": "PLA"}')
                with open(os.path.join(self.tmp.name, "other"), "w") as f:
                    f.write("x")  # another file in the folder
                await self._settle()
                self.assertEqual(self.calls, before + 1)

    async def test_a_watch_that_cannot_be_made_raises_oserror(self):
        # The caller logs OSError and carries on without the watch.
        loop = asyncio.get_running_loop()
        cases = [
            ("folder missing", os.path.join(self.tmp.name, "nope", "setting"), None),
            ("inotify_simple not installed", self.path, mock.patch.object(FILE_WATCH, "INotify", None)),
        ]
        for label, path, patch in cases:
            with self.subTest(label):
                with patch or mock.patch.object(FILE_WATCH, "INotify", FILE_WATCH.INotify):
                    with self.assertRaises(OSError):
                        FILE_WATCH.FileWatch(loop, path, self._changed)


if __name__ == "__main__":
    unittest.main()

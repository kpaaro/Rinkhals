"""Calls back when a file is written, through Linux inotify.

For printer-side files that change without any other notice, such as settings
gkapi writes when they are edited on the touchscreen. Uses inotify_simple,
the library Moonraker's own file manager watches its folders with, so it is
already installed wherever Moonraker runs.

A general helper for Moonraker components, not tied to one of them.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Callable

try:
    from inotify_simple import INotify, flags
except ImportError:  # Moonraker installs it; checked when a watch is made.
    INotify = None


class FileWatch:
    """Runs on_change() in the event loop each time path is closed after a write.

    The parent folder is watched, filtered on the file name, so the file need
    not exist yet. CLOSE_WRITE fires once the writer is done, never on a half
    written file. Raises OSError when the folder does not exist or inotify
    cannot be used (inotify_simple not installed). Call close() when done.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop, path: str,
                 on_change: Callable[[], None]):
        self._loop = loop
        self._path = path
        folder, self._name = os.path.split(path)
        self._on_change = on_change
        if INotify is None:
            raise OSError("inotify_simple is not installed")
        self._inotify = INotify()
        try:
            self._inotify.add_watch(folder or ".", flags.CLOSE_WRITE)
        except OSError:
            self._inotify.close()
            raise
        loop.add_reader(self._inotify.fd, self._read)
        self._closed = False

    def _read(self) -> None:
        events = self._inotify.read(timeout=0)
        if not any(event.name == self._name for event in events):
            return
        try:
            self._on_change()
        except Exception:
            logging.exception(f"File watch on {self._path}: callback failed")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._loop.remove_reader(self._inotify.fd)
        self._inotify.close()

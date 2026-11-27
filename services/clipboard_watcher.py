"""Windows clipboard watcher for zero-click background video extraction."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from services.downloader import COOKIES_FILE
from services.url_utils import detect_platform, extract_urls

_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002


def _configure_win32_clipboard() -> tuple[Any, Any]:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    return user32, kernel32


def read_clipboard_text() -> str | None:
    """Read current Unicode text from the OS clipboard without blocking."""
    if os.name != "nt":
        if sys.platform == "darwin" and shutil.which("pbpaste"):
            try:
                return subprocess.check_output(["pbpaste"], text=True, timeout=2)
            except Exception:
                return None
        for cmd in (["wl-paste", "--no-newline"], ["xclip", "-o", "-selection", "clipboard"], ["xsel", "-ob"]):
            if shutil.which(cmd[0]):
                try:
                    return subprocess.check_output(cmd, text=True, timeout=2)
                except Exception:
                    return None
        return None
    user32, kernel32 = _configure_win32_clipboard()

    if not user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
        return None
    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception:
        return None
    finally:
        user32.CloseClipboard()


def write_clipboard_text(text: str) -> bool:
    """Write Unicode text to the OS clipboard reliably."""
    if os.name != "nt":
        if sys.platform == "darwin" and shutil.which("pbcopy"):
            try:
                subprocess.run(["pbcopy"], input=text, text=True, check=True, timeout=2)
                return True
            except Exception:
                return False
        for cmd in (["wl-copy"], ["xclip", "-i", "-selection", "clipboard"], ["xsel", "-ib"]):
            if shutil.which(cmd[0]):
                try:
                    subprocess.run(cmd, input=text, text=True, check=True, timeout=2)
                    return True
                except Exception:
                    return False
        return False
    user32, kernel32 = _configure_win32_clipboard()
    data = (text + "\0").encode("utf-16-le")

    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(hmem)
        if not user32.SetClipboardData(_CF_UNICODETEXT, hmem):
            return False
        return True
    except Exception:
        return False
    finally:
        user32.CloseClipboard()


class ClipboardWatcher:
    """Polls clipboard for newly copied Bilibili/Douyin links and queues tasks automatically."""

    def __init__(
        self,
        task_manager: Any,
        reader: Callable[[], str | None] = read_clipboard_text,
        poll_interval: float = 1.0,
    ) -> None:
        self._task_manager = task_manager
        self._reader = reader
        self._poll_interval = poll_interval
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._enabled = False
        self._captured_count = 0
        self._last_url: str | None = None
        self._last_raw_text: str | None = None
        self._seen_urls: set[str] = set()
        self._config: dict[str, Any] = {
            "mode": "video",
            "quality": "best",
            "include_subtitles": True,
            "download_playlist": False,
            "cookie_mode": "auto",
            "cookie_browser": "edge",
            "auto_open_folder": False,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "captured_count": self._captured_count,
                "last_url": self._last_url,
                "config": dict(self._config),
            }

    def _effective_cookie_mode(self, configured_mode: str) -> str:
        if configured_mode == "auto":
            return "file" if COOKIES_FILE.exists() else "none"
        return configured_mode

    def poll_once(self) -> list[str]:
        """Run one clipboard check cycle; returns newly queued URLs."""
        text = self._reader()
        if not text:
            return []

        with self._lock:
            if not self._enabled or text == self._last_raw_text:
                return []
            self._last_raw_text = text
            cfg = dict(self._config)

        urls = [
            u
            for u in extract_urls(text)
            if detect_platform(u) in {"bilibili", "douyin"}
        ]
        if not urls:
            return []

        queued: list[str] = []
        cookie_mode = self._effective_cookie_mode(str(cfg.get("cookie_mode", "auto")))
        for url in urls:
            with self._lock:
                if url in self._seen_urls:
                    continue
                self._seen_urls.add(url)

            self._task_manager.create_task(
                url=url,
                mode=str(cfg.get("mode", "video")),
                quality=str(cfg.get("quality", "best")),
                include_subtitles=bool(cfg.get("include_subtitles", True)),
                download_playlist=bool(cfg.get("download_playlist", False)),
                cookie_mode=cookie_mode,
                cookie_browser=str(cfg.get("cookie_browser", "edge")),
                auto_open_folder=bool(cfg.get("auto_open_folder", False)),
            )
            queued.append(url)
            with self._lock:
                self._captured_count += 1
                self._last_url = url

        return queued

    def _run_loop(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            try:
                self.poll_once()
            except Exception:
                pass

    def toggle(self, enabled: bool, config: dict[str, Any] | None = None, start_thread: bool = True) -> dict[str, Any]:
        with self._lock:
            if config:
                self._config.update(config)
            if enabled:
                if not self._enabled:
                    self._enabled = True
                    self._seen_urls.clear()
                    self._last_raw_text = self._reader()
                    if self._last_raw_text:
                        for u in extract_urls(self._last_raw_text):
                            self._seen_urls.add(u)
                    self._stop_event.clear()
                    if start_thread:
                        self._thread = threading.Thread(target=self._run_loop, daemon=True)
                        self._thread.start()
            else:
                self._enabled = False
                self._stop_event.set()
        return self.status()

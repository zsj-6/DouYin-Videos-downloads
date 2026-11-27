"""Native Windows Desktop GUI entrypoint using pywebview (Edge WebView2)."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
ICON_PATH = BASE_DIR / "static" / "app.ico"


class _SafeLogStream:
    """Fallback stream when launched under pythonw.exe where stdout/stderr are None."""

    def __init__(self, log_path: Path) -> None:
        self._log_path = log_path
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._fp = self._log_path.open("a", encoding="utf-8", errors="replace")

    def write(self, data: str) -> int:
        if not data:
            return 0
        written = self._fp.write(data)
        self._fp.flush()
        return written

    def flush(self) -> None:
        self._fp.flush()

    def isatty(self) -> bool:
        return False


def _ensure_stdio() -> None:
    if sys.stdout is None or sys.stderr is None:
        stream = _SafeLogStream(DATA_DIR / "desktop.log")
        if sys.stdout is None:
            sys.stdout = stream  # type: ignore[assignment]
        if sys.stderr is None:
            sys.stderr = stream  # type: ignore[assignment]


def is_server_ready(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _launch_edge_app_fallback(url: str) -> None:
    profile = DATA_DIR / "edge_app_profile"
    profile.mkdir(parents=True, exist_ok=True)
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ]
    exe = next((str(p) for p in candidates if p and Path(p).exists()), None)
    if exe:
        proc = subprocess.Popen(
            [
                exe,
                f"--app={url}",
                "--window-size=1160,840",
                f"--user-data-dir={profile}",
            ]
        )
        proc.wait()


def main() -> None:
    _ensure_stdio()

    parser = argparse.ArgumentParser(description="视频素材提取助手桌面端")
    parser.add_argument("--port", type=int, default=8765, help="本地服务端口 (默认 8765)")
    args = parser.parse_args()

    import uvicorn
    import webview
    from app import app, clipboard_watcher

    server: uvicorn.Server | None = None
    owns_server = False

    if not is_server_ready(args.port):
        config = uvicorn.Config(app, host="127.0.0.1", port=args.port, log_config=None)
        server = uvicorn.Server(config)
        owns_server = True
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()

        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if is_server_ready(args.port):
                break
            time.sleep(0.15)

    url = f"http://127.0.0.1:{args.port}/"

    def on_closed() -> None:
        if owns_server and server is not None:
            try:
                clipboard_watcher.toggle(False)
            except Exception:
                pass
            server.should_exit = True

    try:
        window = webview.create_window(
            "视频素材提取助手 · B站 / 抖音 AI工作台",
            url=url,
            width=1160,
            height=840,
            min_size=(880, 620),
            text_select=True,
        )
        window.events.closed += on_closed
        start_kwargs: dict[str, object] = {}
        if ICON_PATH.exists():
            start_kwargs["icon"] = str(ICON_PATH)
        webview.start(**start_kwargs)
    except Exception:
        _launch_edge_app_fallback(url)
        on_closed()


if __name__ == "__main__":
    main()

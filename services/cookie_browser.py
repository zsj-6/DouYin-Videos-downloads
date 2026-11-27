"""Visible browser Cookie capture using Playwright + Edge/Chrome (user completes login/verification)."""

from __future__ import annotations

import threading
from typing import Any

from playwright.sync_api import sync_playwright

from services.downloader import COOKIES_FILE, DATA_DIR, ensure_dirs, get_cookie_status, save_cookies_text

BROWSER_PROFILE_LOCK = threading.Lock()

SITE_URLS: dict[str, str] = {
    "douyin": "https://www.douyin.com/",
    "bilibili": "https://www.bilibili.com/",
}

SITE_LABELS: dict[str, str] = {
    "douyin": "抖音",
    "bilibili": "B站",
}


def cookies_to_netscape(cookies: list[dict[str, Any]], existing_text: str = "") -> str:
    """Convert Playwright cookies to Netscape cookies.txt format, preserving existing entries."""
    merged: dict[tuple[str, str, str], str] = {}

    for raw_line in existing_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            key = (parts[0], parts[2], parts[5])
            merged[key] = "\t".join(parts[:7])

    for c in cookies:
        domain = str(c.get("domain") or "").replace("\t", "").strip()
        path = str(c.get("path") or "/").replace("\t", "").strip() or "/"
        name = str(c.get("name") or "").replace("\r", "").replace("\n", "").replace("\t", "")
        value = str(c.get("value") or "").replace("\r", "").replace("\n", "").replace("\t", "")
        if not domain or not name:
            continue

        include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
        secure = "TRUE" if c.get("secure") else "FALSE"
        exp_raw = c.get("expires")
        expires = str(int(exp_raw)) if isinstance(exp_raw, (int, float)) and exp_raw > 0 else "0"

        line = "\t".join([domain, include_subdomains, path, secure, expires, name, value])
        merged[(domain, path, name)] = line

    lines = ["# Netscape HTTP Cookie File", *merged.values()]
    return "\n".join(lines) + "\n"


class BrowserCookieSession:
    """Manages a single visible Playwright browser window for user-assisted Cookie capture."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = False
        self._site: str | None = None
        self._status_text = "未启动"
        self._error: str | None = None
        self._last_saved_count = 0
        self._action: str | None = None
        self._thread: threading.Thread | None = None
        self._done_event = threading.Event()
        self._done_event.set()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active": self._active,
                "site": self._site,
                "status_text": self._status_text,
                "error": self._error,
                "last_saved_count": self._last_saved_count,
            }

    def start(self, site: str) -> dict[str, Any]:
        if site not in SITE_URLS:
            raise ValueError(f"不支持的站点: {site}")

        with self._lock:
            if self._active:
                return {
                    "active": self._active,
                    "site": self._site,
                    "status_text": self._status_text,
                    "error": self._error,
                    "last_saved_count": self._last_saved_count,
                }
            self._active = True
            self._site = site
            self._action = None
            self._error = None
            self._last_saved_count = 0
            self._status_text = f"正在打开浏览器访问{SITE_LABELS[site]}，请在弹出窗口中完成加载/登录或验证..."
            self._done_event.clear()

            thread = threading.Thread(target=self._worker, args=(site,), daemon=True)
            self._thread = thread
            thread.start()

        return self.status()

    def save_and_close(self) -> dict[str, Any]:
        with self._lock:
            if not self._active:
                return {**self.status(), "cookies": get_cookie_status()}
            self._action = "save"
            self._status_text = "正在保存 Cookie 并关闭浏览器..."
        self._done_event.wait(timeout=8.0)
        return {**self.status(), "cookies": get_cookie_status()}

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            if not self._active:
                return self.status()
            self._action = "cancel"
            self._status_text = "正在取消..."
        self._done_event.wait(timeout=5.0)
        return self.status()

    def _get_action(self) -> str | None:
        with self._lock:
            return self._action

    def _persist_cookies(self, cookies: list[dict[str, Any]]) -> int:
        if not cookies:
            return 0
        existing = COOKIES_FILE.read_text(encoding="utf-8", errors="replace") if COOKIES_FILE.exists() else ""
        netscape_text = cookies_to_netscape(cookies, existing_text=existing)
        info = save_cookies_text(netscape_text)
        return int(info.get("cookie_entries") or 0)

    def _worker(self, site: str) -> None:
        ensure_dirs()
        profile_dir = DATA_DIR / "browser_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)

        latest_cookies: list[dict[str, Any]] = []
        target_url = SITE_URLS[site]
        site_label = SITE_LABELS[site]

        try:
            with BROWSER_PROFILE_LOCK:
                with sync_playwright() as p:
                    context = None
                    last_launch_err: Exception | None = None
                    for channel in ("msedge", "chrome"):
                        try:
                            context = p.chromium.launch_persistent_context(
                                user_data_dir=str(profile_dir),
                                channel=channel,
                                headless=False,
                                viewport=None,
                            )
                            break
                        except Exception as exc:
                            last_launch_err = exc

                    if context is None:
                        raise RuntimeError(f"无法启动 Edge/Chrome 浏览器窗口: {last_launch_err}")

                    try:
                        page = context.pages[0] if context.pages else context.new_page()
                        page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
                        try:
                            page.bring_to_front()
                        except Exception:
                            pass

                        with self._lock:
                            self._status_text = (
                                f"浏览器已打开{site_label}。请在窗口中完成登录或验证，然后点击「我已完成，保存 Cookie」（或直接关闭该浏览器窗口）。"
                            )

                        tick = 0
                        while True:
                            action = self._get_action()
                            if action == "cancel":
                                with self._lock:
                                    self._status_text = "已取消 Cookie 获取"
                                    self._active = False
                                self._done_event.set()
                                break

                            if action == "save":
                                latest_cookies = context.cookies()
                                saved_count = self._persist_cookies(latest_cookies)
                                with self._lock:
                                    self._last_saved_count = saved_count
                                    self._status_text = f"已保存 {saved_count} 条 Cookie"
                                    self._active = False
                                self._done_event.set()
                                break

                            if not context.pages:
                                raise RuntimeError("browser_closed_by_user")

                            active_page = context.pages[0]
                            if tick % 5 == 0:
                                latest_cookies = context.cookies()
                            tick += 1
                            active_page.wait_for_timeout(300)
                    except Exception as inner_exc:
                        if self._get_action() != "cancel" and latest_cookies:
                            saved_count = self._persist_cookies(latest_cookies)
                            with self._lock:
                                self._last_saved_count = saved_count
                                self._status_text = f"检测到窗口关闭，已自动保存 {saved_count} 条 Cookie"
                        elif "browser_closed_by_user" not in str(inner_exc):
                            raise
                    finally:
                        with self._lock:
                            self._active = False
                        self._done_event.set()
                        try:
                            context.close()
                        except Exception:
                            pass
        except Exception as exc:
            with self._lock:
                self._error = str(exc)
                self._status_text = f"获取 Cookie 失败: {exc}"
        finally:
            with self._lock:
                self._active = False
            self._done_event.set()


browser_cookie_session = BrowserCookieSession()

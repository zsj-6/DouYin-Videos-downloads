"""Visible-browser Douyin metadata & media stream extractor (replaces broken yt-dlp Douyin API)."""

from __future__ import annotations

import json
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote

import requests
from playwright.sync_api import sync_playwright

from services.cookie_browser import BROWSER_PROFILE_LOCK, browser_cookie_session, cookies_to_netscape
from services.downloader import (
    COOKIES_FILE,
    DATA_DIR,
    TaskCancelledError,
    ensure_dirs,
    find_ffmpeg_location,
    save_cookies_text,
)
from services.subtitle_parser import format_seconds
from services.url_utils import sanitize_filename

_VIDEO_ID_RE = re.compile(r"(?:/video/|modal_id=)(\d+)")


def extract_aweme_metadata(detail: dict[str, Any], fallback_url: str = "") -> dict[str, Any]:
    """Extract normalized video metadata, chapters, prioritized MP4 URLs, and caption URLs from aweme_detail."""
    aweme_id = str(detail.get("aweme_id") or "").strip()
    description = str(detail.get("desc") or "").strip()
    item_title = str(detail.get("item_title") or "").strip()
    first_line = next((ln.strip() for ln in description.splitlines() if ln.strip()), "")
    title = (item_title[:80] if item_title else (first_line[:80] if first_line else "")) or "抖音视频"

    author = detail.get("author") if isinstance(detail.get("author"), dict) else {}
    uploader = str(author.get("nickname") or "").strip() or "未知作者"

    video = detail.get("video") if isinstance(detail.get("video"), dict) else {}
    raw_duration = video.get("duration") if video.get("duration") is not None else detail.get("duration")
    duration: float | None = None
    if isinstance(raw_duration, (int, float)) and raw_duration > 0:
        duration = raw_duration / 1000.0 if raw_duration >= 1000 else float(raw_duration)

    chapter_abstract = str(detail.get("chapter_abstract") or "").strip()
    chapters: list[dict[str, Any]] = []
    raw_chapters = detail.get("chapter_list")
    if isinstance(raw_chapters, list):
        for item in raw_chapters:
            if not isinstance(item, dict):
                continue
            ch_desc = str(item.get("desc") or "").strip()
            ch_detail = str(item.get("detail") or "").strip()
            ts_raw = item.get("timestamp")
            ts_sec = int(float(ts_raw) / 1000.0) if isinstance(ts_raw, (int, float)) and ts_raw >= 0 else 0
            if ch_desc or ch_detail:
                chapters.append(
                    {
                        "timestamp_sec": ts_sec,
                        "desc": ch_desc,
                        "detail": ch_detail,
                    }
                )

    upload_date = ""
    create_time = detail.get("create_time")
    if isinstance(create_time, (int, float)) and create_time > 0:
        try:
            upload_date = datetime.fromtimestamp(create_time).strftime("%Y%m%d")
        except Exception:
            upload_date = ""

    thumbnail = ""
    for cover_key in ("cover", "origin_cover"):
        cover_obj = video.get(cover_key)
        if isinstance(cover_obj, dict):
            urls = cover_obj.get("url_list")
            if isinstance(urls, list) and urls:
                thumbnail = str(urls[0])
                break

    play_urls: list[str] = []
    seen_urls: set[str] = set()

    def add_url(candidate: Any) -> None:
        if not isinstance(candidate, str):
            return
        u = candidate.strip()
        if u.startswith(("http://", "https://")) and u not in seen_urls:
            seen_urls.add(u)
            play_urls.append(u)

    bit_rates = video.get("bit_rate")
    if isinstance(bit_rates, list):
        def _sort_key(item: dict[str, Any]) -> tuple[int, int]:
            is_h265 = int(item.get("is_h265") or 0)
            gear = str(item.get("gear_name") or "").lower()
            h264_pref = 0 if (is_h265 == 0 and "bytevc1" not in gear) else 1
            bps = int(item.get("bit_rate") or 0)
            return (h264_pref, -bps)

        valid_items = [x for x in bit_rates if isinstance(x, dict)]
        for item in sorted(valid_items, key=_sort_key):
            addr = item.get("play_addr")
            if isinstance(addr, dict):
                for u in addr.get("url_list") or []:
                    add_url(u)

    for addr_key in ("play_addr", "download_addr"):
        addr = video.get(addr_key)
        if isinstance(addr, dict):
            for u in addr.get("url_list") or []:
                add_url(u)

    caption_urls: list[str] = []
    seen_caps: set[str] = set()
    cla_info = video.get("cla_info") if isinstance(video.get("cla_info"), dict) else {}
    cap_infos = cla_info.get("caption_infos") if isinstance(cla_info.get("caption_infos"), list) else []
    valid_caps = [c for c in cap_infos if isinstance(c, dict)]

    def _cap_sort_key(item: dict[str, Any]) -> int:
        lang = str(item.get("lang") or item.get("language") or "").lower()
        return 0 if "zh" in lang else 1

    for cap in sorted(valid_caps, key=_cap_sort_key):
        cap_candidates: list[Any] = [cap.get("url")]
        if isinstance(cap.get("url_list"), list):
            cap_candidates.extend(cap["url_list"])
        for cu in cap_candidates:
            if isinstance(cu, str) and cu.startswith(("http://", "https://")) and cu not in seen_caps:
                seen_caps.add(cu)
                caption_urls.append(cu)

    webpage_url = f"https://www.douyin.com/video/{aweme_id}" if aweme_id else fallback_url

    return {
        "aweme_id": aweme_id,
        "title": title,
        "uploader": uploader,
        "duration": duration,
        "upload_date": upload_date,
        "thumbnail": thumbnail,
        "description": description,
        "chapter_abstract": chapter_abstract,
        "chapters": chapters,
        "play_urls": play_urls,
        "caption_urls": caption_urls,
        "webpage_url": webpage_url,
    }


def _extract_video_id_from_url(url: str) -> str | None:
    match = _VIDEO_ID_RE.search(url or "")
    return match.group(1) if match else None


def _try_extract_render_data(page: Any, target_id: str | None) -> dict[str, Any] | None:
    try:
        raw = page.evaluate(
            "() => { const el = document.getElementById('RENDER_DATA'); return el ? el.textContent : ''; }"
        )
        if not raw:
            return None
        decoded = json.loads(unquote(raw))
        if not isinstance(decoded, dict):
            return None

        stack: list[Any] = [decoded]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                if isinstance(cur.get("aweme_detail"), dict):
                    detail = cur["aweme_detail"]
                    if not target_id or str(detail.get("aweme_id") or "") == target_id:
                        return detail
                if "aweme_id" in cur and isinstance(cur.get("video"), dict):
                    if not target_id or str(cur.get("aweme_id") or "") == target_id:
                        return cur
                stack.extend(cur.values())
            elif isinstance(cur, list):
                stack.extend(cur)
    except Exception:
        return None
    return None


def _download_caption_file(
    caption_urls: list[str],
    output_dir: Path,
    safe_title: str,
    headers: dict[str, str],
    cookies: dict[str, str],
) -> Path | None:
    for cap_url in caption_urls:
        try:
            resp = requests.get(cap_url, headers=headers, cookies=cookies, timeout=20)
            if resp.status_code >= 400 or not resp.content:
                continue
            ctype = resp.headers.get("content-type", "").lower()
            text_head = resp.text.lstrip()[:50]
            if "json" in ctype or text_head.startswith("{"):
                ext = ".json"
            elif text_head.startswith("WEBVTT") or "vtt" in ctype:
                ext = ".vtt"
            else:
                ext = ".srt"
            cap_path = output_dir / f"{safe_title}.zh{ext}"
            cap_path.write_bytes(resp.content)
            return cap_path
        except Exception:
            continue
    return None


def _format_speed_eta(downloaded: int, total: int, elapsed: float) -> tuple[str, str]:
    if elapsed <= 0.1 or downloaded <= 0:
        return "", ""
    bps = downloaded / elapsed
    if bps >= 1024 * 1024:
        speed_str = f"{bps / (1024 * 1024):.2f} MB/s"
    else:
        speed_str = f"{bps / 1024:.1f} KB/s"
    if total > downloaded and bps > 0:
        rem = int((total - downloaded) / bps)
        mins, secs = divmod(rem, 60)
        eta_str = f"{mins:02d}:{secs:02d}"
    else:
        eta_str = ""
    return speed_str, eta_str


def _download_stream_to_mp4(
    candidate_urls: list[str],
    mp4_path: Path,
    headers: dict[str, str],
    cookies: dict[str, str],
    progress_cb: Callable[[float, str, str], None],
    is_cancelled: Callable[[], bool],
) -> bool:
    for stream_url in candidate_urls:
        if is_cancelled():
            raise TaskCancelledError("用户取消了任务")
        try:
            with requests.get(stream_url, headers=headers, cookies=cookies, stream=True, timeout=30) as resp:
                if resp.status_code >= 400:
                    continue
                ctype = (resp.headers.get("content-type") or "").lower()
                if "text/html" in ctype or "application/json" in ctype:
                    continue

                total = int(resp.headers.get("content-length") or 0)
                downloaded = 0
                start_t = time.monotonic()
                last_emit = 0.0

                with mp4_path.open("wb") as fp:
                    for chunk in resp.iter_content(chunk_size=128 * 1024):
                        if is_cancelled():
                            raise TaskCancelledError("用户取消了任务")
                        if not chunk:
                            continue
                        fp.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_emit >= 0.35:
                            pct = min(98.0, downloaded / total * 100.0) if total > 0 else 50.0
                            speed_str, eta_str = _format_speed_eta(downloaded, total, now - start_t)
                            progress_cb(round(pct, 1), speed_str, eta_str)
                            last_emit = now

                if mp4_path.exists() and mp4_path.stat().st_size > 1024:
                    progress_cb(99.0, "", "")
                    return True
                mp4_path.unlink(missing_ok=True)
        except TaskCancelledError:
            mp4_path.unlink(missing_ok=True)
            raise
        except Exception:
            mp4_path.unlink(missing_ok=True)
            continue
    return False


def _capture_douyin_page(
    url: str,
    headless: bool,
    wait_timeout_sec: float,
    status_cb: Callable[[str], None] | None,
    is_cancelled: Callable[[], bool],
) -> tuple[dict[str, Any] | None, list[str], dict[str, Any], dict[str, str], str, str]:
    profile_dir = DATA_DIR / "browser_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)

    captured_detail: dict[str, Any] | None = None
    captured_stream_urls: list[str] = []
    cookie_dict: dict[str, str] = {}
    user_agent = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    final_page_url = url
    dom_fallback: dict[str, Any] = {}

    if browser_cookie_session.status().get("active"):
        raise RuntimeError("请先点击保存或关闭当前打开的 Cookie 获取浏览器窗口，再开始下载。")

    with BROWSER_PROFILE_LOCK:
        if is_cancelled():
            raise TaskCancelledError("用户取消了任务")

        with sync_playwright() as p:
            context = None
            last_err: Exception | None = None
            for channel in ("msedge", "chrome"):
                try:
                    launch_kwargs: dict[str, Any] = {
                        "user_data_dir": str(profile_dir),
                        "channel": channel,
                        "headless": headless,
                    }
                    if not headless:
                        launch_kwargs["viewport"] = {"width": 1200, "height": 820}
                    context = p.chromium.launch_persistent_context(**launch_kwargs)
                    break
                except Exception as exc:
                    last_err = exc

            if context is None:
                raise RuntimeError(f"无法启动 Edge/Chrome 浏览器窗口: {last_err}")

            try:
                page = context.pages[0] if context.pages else context.new_page()

                def on_response(resp: Any) -> None:
                    nonlocal captured_detail
                    try:
                        rurl = resp.url or ""
                        if "/aweme/v1/web/aweme/detail" in rurl and resp.status == 200:
                            payload = resp.json()
                            if isinstance(payload, dict) and isinstance(payload.get("aweme_detail"), dict):
                                captured_detail = payload["aweme_detail"]
                        elif (
                            ("/aweme/v1/web/aweme/post" in rurl or "/aweme/v1/web/aweme/related" in rurl)
                            and resp.status == 200
                            and captured_detail is None
                        ):
                            target_id = _extract_video_id_from_url(page.url)
                            payload = resp.json()
                            items = payload.get("aweme_list") if isinstance(payload, dict) else None
                            if isinstance(items, list) and target_id:
                                for item in items:
                                    if isinstance(item, dict) and str(item.get("aweme_id") or "") == target_id:
                                        captured_detail = item
                                        break

                        ctype = (resp.headers.get("content-type") or "").lower()
                        if ("video/" in ctype or "douyinvod.com" in rurl) and resp.status in (200, 206):
                            if rurl.startswith(("http://", "https://")) and rurl not in captured_stream_urls:
                                captured_stream_urls.append(rurl)
                    except Exception:
                        pass

                page.on("response", on_response)
                page.goto(url, wait_until="domcontentloaded", timeout=35000)
                if not headless:
                    try:
                        page.bring_to_front()
                    except Exception:
                        pass
                    if status_cb:
                        status_cb("正在浏览器中加载抖音页面（如遇验证或登录请在弹出窗口中手动完成）...")

                deadline = time.monotonic() + wait_timeout_sec
                start_wait = time.monotonic()
                while time.monotonic() < deadline:
                    if is_cancelled():
                        raise TaskCancelledError("用户取消了任务")
                    if not context.pages:
                        raise RuntimeError("浏览器窗口在视频加载完成前被关闭")

                    if captured_detail is not None:
                        parsed_check = extract_aweme_metadata(captured_detail, page.url)
                        if parsed_check["play_urls"] or captured_stream_urls:
                            break

                    if time.monotonic() - start_wait > 3.5 and captured_detail is None:
                        target_id = _extract_video_id_from_url(page.url)
                        ssr_detail = _try_extract_render_data(page, target_id)
                        if ssr_detail is not None:
                            captured_detail = ssr_detail
                            break

                    if not headless and time.monotonic() - start_wait > 8.0 and captured_detail is None:
                        try:
                            dom_info = page.evaluate(
                                """() => {
                                    const vids = Array.from(document.querySelectorAll('video, video source'));
                                    const srcs = vids.map(v => v.currentSrc || v.src || '').filter(s => s.startsWith('http'));
                                    const title = document.title || '';
                                    const h1 = document.querySelector('h1')?.innerText || '';
                                    return { srcs, title, h1 };
                                }"""
                            )
                            if isinstance(dom_info, dict) and (dom_info.get("srcs") or captured_stream_urls):
                                dom_fallback = dom_info
                                break
                        except Exception:
                            pass

                    page.wait_for_timeout(350)

                try:
                    raw_cookies = context.cookies()
                    for c in raw_cookies:
                        if c.get("name") and c.get("value"):
                            cookie_dict[str(c["name"])] = str(c["value"])
                    existing = (
                        COOKIES_FILE.read_text(encoding="utf-8", errors="replace")
                        if COOKIES_FILE.exists()
                        else ""
                    )
                    save_cookies_text(cookies_to_netscape(raw_cookies, existing_text=existing))
                except Exception:
                    pass

                try:
                    user_agent = str(page.evaluate("() => navigator.userAgent") or user_agent)
                    final_page_url = str(page.url or url)
                except Exception:
                    pass
            finally:
                try:
                    context.close()
                except Exception:
                    pass

    return captured_detail, captured_stream_urls, dom_fallback, cookie_dict, user_agent, final_page_url


def inspect_douyin_video(url: str) -> dict[str, Any]:
    """Silently fetch Douyin metadata for preview using persisted browser profile."""
    ensure_dirs()
    detail, _, _, _, _, final_url = _capture_douyin_page(
        url=url,
        headless=True,
        wait_timeout_sec=12.0,
        status_cb=None,
        is_cancelled=lambda: False,
    )
    if detail is None:
        raise RuntimeError(
            "未能静默解析该抖音视频（可能需在浏览器中完成一次加载或验证）。请点击「立即开始下载」，工具会自动弹出窗口供你确认。"
        )
    meta = extract_aweme_metadata(detail, fallback_url=final_url)
    return {
        "url": url,
        "webpage_url": meta["webpage_url"],
        "platform": "douyin",
        "title": meta["title"],
        "uploader": meta["uploader"],
        "duration": meta["duration"],
        "duration_str": format_seconds(meta["duration"]),
        "upload_date": meta["upload_date"],
        "thumbnail": meta["thumbnail"],
        "description": meta["description"],
        "available_subtitles": ["官方章节摘要"] if (meta.get("chapters") or meta.get("chapter_abstract")) else [],
        "is_playlist": False,
        "entry_count": 1,
    }


def download_douyin_video(
    url: str,
    output_dir: Path,
    mode: str,
    include_subtitles: bool,
    progress_cb: Callable[[float, str, str], None],
    status_cb: Callable[[str], None],
    is_cancelled: Callable[[], bool],
) -> dict[str, Any]:
    """Resolve Douyin stream/metadata silently first, falling back to visible window if needed."""
    ensure_dirs()
    status_cb("正在解析抖音视频详情...")
    captured_detail, captured_stream_urls, dom_fallback, cookie_dict, user_agent, final_page_url = (
        _capture_douyin_page(
            url=url,
            headless=True,
            wait_timeout_sec=12.0,
            status_cb=status_cb,
            is_cancelled=is_cancelled,
        )
    )

    if captured_detail is None and not captured_stream_urls and not dom_fallback:
        status_cb("静默解析未获取到视频流，正在打开可见浏览器窗口（如遇登录或验证请手动完成）...")
        captured_detail, captured_stream_urls, dom_fallback, cookie_dict, user_agent, final_page_url = (
            _capture_douyin_page(
                url=url,
                headless=False,
                wait_timeout_sec=180.0,
                status_cb=status_cb,
                is_cancelled=is_cancelled,
            )
        )

    if captured_detail is None and not dom_fallback and not captured_stream_urls:
        raise RuntimeError("等待超时：未能在浏览器中捕获到抖音视频数据，请确认页面是否已完成验证并开始播放。")

    if captured_detail is not None:
        meta = extract_aweme_metadata(captured_detail, fallback_url=final_page_url)
    else:
        raw_title = (dom_fallback.get("h1") or dom_fallback.get("title") or "抖音视频").replace("- 抖音", "").strip()
        meta = {
            "title": raw_title[:80] or "抖音视频",
            "uploader": "未知作者",
            "duration": None,
            "upload_date": "",
            "thumbnail": "",
            "description": raw_title,
            "chapter_abstract": "",
            "chapters": [],
            "play_urls": list(dom_fallback.get("srcs") or []),
            "caption_urls": [],
            "webpage_url": final_page_url,
        }

    candidate_urls: list[str] = []
    for u in [*meta.get("play_urls", []), *captured_stream_urls]:
        if isinstance(u, str) and u.startswith(("http://", "https://")) and u not in candidate_urls:
            candidate_urls.append(u)

    safe_title = sanitize_filename(meta["title"], max_len=60)
    req_headers = {
        "User-Agent": user_agent,
        "Referer": "https://www.douyin.com/",
    }

    if include_subtitles and meta.get("caption_urls"):
        status_cb("正在下载抖音自带字幕...")
        _download_caption_file(meta["caption_urls"], output_dir, safe_title, req_headers, cookie_dict)

    if mode != "subtitle_only":
        if not candidate_urls:
            raise RuntimeError("已加载抖音页面，但未获取到可下载的视频流地址")

        mp4_path = output_dir / f"{safe_title}.mp4"
        status_cb("正在下载视频文件...")
        ok = _download_stream_to_mp4(
            candidate_urls=candidate_urls,
            mp4_path=mp4_path,
            headers=req_headers,
            cookies=cookie_dict,
            progress_cb=progress_cb,
            is_cancelled=is_cancelled,
        )
        if not ok:
            raise RuntimeError("所有候选视频流地址均下载失败（可能被临时鉴权拦截），请重试一次。")

        if mode == "audio":
            status_cb("正在提取音频 MP3...")
            ffmpeg_dir = find_ffmpeg_location()
            ffmpeg_exe = str(Path(ffmpeg_dir) / "ffmpeg.exe") if ffmpeg_dir else "ffmpeg"
            mp3_path = output_dir / f"{safe_title}.mp3"
            subprocess.run(
                [ffmpeg_exe, "-y", "-i", str(mp4_path), "-vn", "-acodec", "libmp3lame", "-b:a", "192k", str(mp3_path)],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            mp4_path.unlink(missing_ok=True)

    return {
        "title": meta["title"],
        "uploader": meta["uploader"],
        "duration": meta["duration"],
        "upload_date": meta["upload_date"],
        "thumbnail": meta["thumbnail"],
        "description": meta["description"],
        "chapter_abstract": meta.get("chapter_abstract", ""),
        "chapters": meta.get("chapters", []),
        "webpage_url": meta["webpage_url"],
    }

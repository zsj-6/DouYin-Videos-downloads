"""yt-dlp wrapper, cookie management, metadata parser, and background task manager."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

import yt_dlp

from services.subtitle_parser import build_ai_markdown, format_seconds, parse_subtitle_file
from services.url_utils import detect_platform, sanitize_filename

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DOWNLOADS_DIR = BASE_DIR / "downloads"
STAGING_DIR = DOWNLOADS_DIR / "_staging"
HISTORY_FILE = DATA_DIR / "history.json"
COOKIES_FILE = DATA_DIR / "cookies.txt"
SETTINGS_FILE = DATA_DIR / "settings.json"

PLATFORM_DIR_NAMES: dict[str, str] = {
    "bilibili": "B站",
    "douyin": "抖音",
    "other": "其他",
}

_SUBTITLE_EXTS = {".srt", ".vtt", ".json3", ".json", ".bcc", ".ass", ".ssa"}
_MEDIA_EXTS = {".mp4", ".mkv", ".webm", ".mp3", ".m4a", ".aac", ".opus", ".wav"}
_LANG_PRIORITY = ("ai-zh", "zh-cn", "zh-hans", "zh-hant", "zh", "en", "en-us")


class TaskCancelledError(Exception):
    """Raised inside yt-dlp progress hook when a task is cancelled by the user."""


def get_settings() -> dict[str, Any]:
    """Load persisted local user settings."""
    if not SETTINGS_FILE.exists():
        return {"downloads_dir": ""}
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {"downloads_dir": str(data.get("downloads_dir") or "").strip()}
    except Exception:
        pass
    return {"downloads_dir": ""}


def get_downloads_dir() -> Path:
    """Return active downloads root directory (custom path if configured, else default)."""
    custom = get_settings().get("downloads_dir", "").strip()
    if custom:
        try:
            target = Path(custom).expanduser().resolve()
            target.mkdir(parents=True, exist_ok=True)
            return target
        except Exception:
            pass
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    return DOWNLOADS_DIR


def update_settings(downloads_dir: str | None = None) -> dict[str, Any]:
    """Validate and save user settings."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    raw = (downloads_dir or "").strip()
    if raw:
        target = Path(raw).expanduser().resolve()
        try:
            target.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            raise ValueError(f"无法创建或访问目录 {target}: {exc}") from exc
        saved_val = str(target)
    else:
        saved_val = ""

    SETTINGS_FILE.write_text(
        json.dumps({"downloads_dir": saved_val}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    active = get_downloads_dir()
    return {
        "downloads_dir": str(active),
        "custom_downloads_dir": saved_val,
        "default_downloads_dir": str(DOWNLOADS_DIR),
    }


def ensure_dirs() -> None:
    """Ensure local data and downloads directories exist."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    get_downloads_dir()


def open_in_explorer(target_dir: Path, select_file: Path | None = None) -> None:
    """Open a local directory in the OS file manager, optionally highlighting a file."""
    resolved_dir = target_dir.resolve()
    if os.name == "nt":
        try:
            if select_file is not None and select_file.is_file():
                subprocess.Popen(["explorer.exe", "/select,", str(select_file.resolve())])
            else:
                subprocess.Popen(["explorer.exe", str(resolved_dir)])
        except Exception:
            os.startfile(str(resolved_dir))
    elif sys.platform == "darwin":
        if select_file is not None and select_file.is_file():
            subprocess.Popen(["open", "-R", str(select_file.resolve())])
        else:
            subprocess.Popen(["open", str(resolved_dir)])
    else:
        subprocess.Popen(["xdg-open", str(resolved_dir)])


def find_ffmpeg_location() -> str | None:
    """Locate ffmpeg executable or bin directory via env, PATH, or local bin/."""
    env_path = os.environ.get("FFMPEG_PATH", "").strip()
    if env_path:
        p = Path(env_path).expanduser()
        if p.is_file():
            return str(p.parent)
        if p.is_dir():
            exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
            if (p / exe_name).exists() or (p / "ffmpeg").exists():
                return str(p)

    exe = shutil.which("ffmpeg")
    if exe:
        return str(Path(exe).parent)

    local_exe = BASE_DIR / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if local_exe.exists():
        return str(local_exe.parent)
    return None


def get_cookie_status() -> dict[str, Any]:
    """Return status of the local cookies.txt file."""
    ensure_dirs()
    exists = COOKIES_FILE.exists()
    line_count = 0
    size_bytes = 0
    updated_at = None
    if exists:
        raw = COOKIES_FILE.read_text(encoding="utf-8", errors="replace")
        line_count = sum(1 for ln in raw.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
        stat = COOKIES_FILE.stat()
        size_bytes = stat.st_size
        updated_at = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "has_cookies_file": exists and line_count > 0,
        "file_exists": exists,
        "cookie_entries": line_count,
        "size_bytes": size_bytes,
        "updated_at": updated_at,
        "path": str(COOKIES_FILE),
    }


def save_cookies_text(content: str) -> dict[str, Any]:
    """Normalize and save Netscape cookies.txt content."""
    ensure_dirs()
    cleaned = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        raise ValueError("Cookie 内容不能为空")
    COOKIES_FILE.write_text(cleaned + "\n", encoding="utf-8")
    return get_cookie_status()


def delete_cookies_file() -> dict[str, Any]:
    """Delete the local cookies.txt file if present."""
    if COOKIES_FILE.exists():
        COOKIES_FILE.unlink()
    return get_cookie_status()


def translate_ytdlp_error(err: Exception, platform: str = "other") -> str:
    """Convert raw yt-dlp exceptions into actionable Chinese error messages."""
    msg = str(err)
    lower = msg.lower()

    if "dpapi" in lower or "could not copy chrome cookie database" in lower or "permission denied" in lower:
        return (
            "直接读取本机浏览器 Cookie 数据库失败（Windows 下浏览器运行或启用加密时会锁定数据库）。"
            "请展开下方「Cookie 登录态设置」，点击「打开浏览器获取抖音 Cookie」或「打开浏览器获取 B站 Cookie」，"
            "或在页面上传 cookies.txt 后再试。"
        )
    if platform == "douyin" and ("cookie" in lower or "fresh cookies" in lower or "login" in lower or "403" in lower):
        return (
            "抖音当前需要有效的浏览器 Cookie 才能解析/下载视频。请展开下方「Cookie 登录态设置」，"
            "点击「打开浏览器获取抖音 Cookie」并在弹出的窗口中完成页面加载或验证后保存即可。"
        )
    if "sign in" in lower or "login" in lower or "412" in lower or "403" in lower:
        return (
            "目标平台拒绝了匿名请求（需要登录态或触发风控）。请配置有效的 cookies.txt 后重试。"
        )
    if "unsupported url" in lower:
        return "暂不支持该链接格式，请检查是否复制了完整的 B 站或抖音视频链接。"
    if "video unavailable" in lower or "not found" in lower or "404" in lower:
        return "视频不存在、已被作者删除或设为仅自己可见。"
    return msg


def _apply_cookie_options(ydl_opts: dict[str, Any], cookie_mode: str, cookie_browser: str) -> None:
    if cookie_mode == "browser" and cookie_browser in {"edge", "chrome", "firefox"}:
        ydl_opts["cookiesfrombrowser"] = (cookie_browser,)
    elif cookie_mode == "file" and COOKIES_FILE.exists():
        ydl_opts["cookiefile"] = str(COOKIES_FILE)


def _extract_subtitle_langs(info: dict[str, Any]) -> list[str]:
    langs: list[str] = []
    for key in ("subtitles", "automatic_captions"):
        mapping = info.get(key) or {}
        if isinstance(mapping, dict):
            for lang in mapping.keys():
                if lang and lang.lower() != "danmaku" and lang not in langs:
                    langs.append(lang)
    return langs


def parse_video_info(url: str, cookie_mode: str = "none", cookie_browser: str = "edge") -> dict[str, Any]:
    """Fetch video metadata without downloading media."""
    platform = detect_platform(url)
    if platform == "douyin":
        from services.douyin_extractor import inspect_douyin_video

        return inspect_douyin_video(url)
    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "extract_flat": "in_playlist",
    }
    _apply_cookie_options(ydl_opts, cookie_mode, cookie_browser)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        raise RuntimeError(translate_ytdlp_error(exc, platform)) from exc

    if not info:
        raise RuntimeError("未能获取到视频信息")

    is_playlist = info.get("_type") == "playlist" or bool(info.get("entries"))
    entries = list(info.get("entries") or []) if is_playlist else []
    first_entry = entries[0] if entries and isinstance(entries[0], dict) else {}

    title = info.get("title") or first_entry.get("title") or "未命名视频"
    uploader = (
        info.get("uploader")
        or info.get("channel")
        or first_entry.get("uploader")
        or "未知"
    )
    duration = info.get("duration") or first_entry.get("duration")
    thumbnail = info.get("thumbnail") or first_entry.get("thumbnail") or ""
    description = info.get("description") or first_entry.get("description") or ""
    available_subtitles = _extract_subtitle_langs(info)

    return {
        "url": url,
        "webpage_url": info.get("webpage_url") or url,
        "platform": platform,
        "title": title,
        "uploader": uploader,
        "duration": duration,
        "duration_str": format_seconds(duration),
        "upload_date": info.get("upload_date") or "",
        "thumbnail": thumbnail,
        "description": description,
        "available_subtitles": available_subtitles,
        "is_playlist": is_playlist,
        "entry_count": len(entries) if is_playlist else 1,
    }


def _build_format_selector(quality: str) -> str:
    height_limit = {
        "1080": "[height<=1080]",
        "720": "[height<=720]",
        "480": "[height<=480]",
    }.get(quality, "")
    return (
        f"bestvideo{height_limit}[ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo{height_limit}+bestaudio/"
        f"best{height_limit}[ext=mp4]/best{height_limit}/best"
    )


def _pick_best_subtitle(sub_files: list[Path]) -> Path | None:
    if not sub_files:
        return None

    def score(path: Path) -> tuple[int, int]:
        name_lower = path.name.lower()
        lang_rank = len(_LANG_PRIORITY)
        for idx, lang in enumerate(_LANG_PRIORITY):
            if f".{lang}." in name_lower or name_lower.endswith(f".{lang}{path.suffix.lower()}"):
                lang_rank = idx
                break
        ext_rank = {".srt": 0, ".vtt": 1, ".json3": 2, ".bcc": 3, ".json": 4, ".ass": 5}.get(
            path.suffix.lower(), 6
        )
        return (lang_rank, ext_rank)

    return min(sub_files, key=score)


def allocate_categorized_dir(platform: str, uploader: str, title: str, downloads_root: Path | None = None) -> Path:
    """Allocate a clean <downloads>/<平台>/<作者>/<视频标题> directory without collisions."""
    root = downloads_root or get_downloads_dir()
    root.mkdir(parents=True, exist_ok=True)
    platform_name = PLATFORM_DIR_NAMES.get(platform, "其他")
    author_name = sanitize_filename(uploader or "未知作者", max_len=40)
    title_name = sanitize_filename(title or "未命名视频", max_len=60)
    parent_dir = root / platform_name / author_name
    parent_dir.mkdir(parents=True, exist_ok=True)

    candidate = parent_dir / title_name
    suffix = 2
    while candidate.exists() and any(candidate.iterdir()):
        candidate = parent_dir / f"{title_name} ({suffix})"
        suffix += 1
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def rebuild_master_index(tasks: list[dict[str, Any]], downloads_root: Path | None = None) -> Path:
    """Write <downloads>/AI素材总目录.md grouped by platform and uploader."""
    root = downloads_root or get_downloads_dir()
    root.mkdir(parents=True, exist_ok=True)
    completed = [t for t in tasks if t.get("status") == "completed"]
    grouped: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for t in completed:
        plat = PLATFORM_DIR_NAMES.get(t.get("platform", "other"), "其他")
        author = t.get("uploader") or "未知作者"
        grouped.setdefault(plat, {}).setdefault(author, []).append(t)

    lines = [
        "# AI 视频素材总目录",
        "",
        f"- 更新时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 已完成素材数：{len(completed)}",
        "",
    ]

    if not completed:
        lines.append("暂无已完成素材。")
    else:
        for plat_label in ("抖音", "B站", "其他"):
            authors = grouped.get(plat_label)
            if not authors:
                continue
            lines.extend([f"## {plat_label}", ""])
            for author in sorted(authors.keys()):
                lines.extend([f"### {author}", ""])
                for item in authors[author]:
                    title = item.get("title") or "未命名视频"
                    dur = item.get("duration_str") or "未知"
                    sub_flag = "有字幕" if item.get("has_subtitle") else "无自带字幕"
                    folder = item.get("folder_name") or ""
                    md_file = item.get("ai_markdown_file") or ""
                    rel_md = f"{folder}/{md_file}".strip("/")
                    url = item.get("webpage_url") or item.get("url") or ""
                    lines.append(
                        f"- **{title}**（时长 {dur} · {sub_flag}） | 文稿：`{rel_md}` | 原链接：{url}"
                    )
                lines.append("")

    index_path = root / "AI素材总目录.md"
    index_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return index_path


class TaskManager:
    """Thread-safe download & subtitle extraction task queue backed by history.json."""

    def __init__(self) -> None:
        ensure_dirs()
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=2)
        self._cancelled_ids: set[str] = set()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._load_history()

    def _load_history(self) -> None:
        if not HISTORY_FILE.exists():
            return
        try:
            raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, list):
            return

        changed = False
        for item in raw:
            if not isinstance(item, dict) or "id" not in item:
                continue
            if item.get("status") in {"queued", "downloading", "postprocessing"}:
                item["status"] = "failed"
                item["status_text"] = "服务已重启，任务中断"
                item["error"] = "服务已重启，任务中断，可重新提交下载"
                changed = True
            self._tasks[item["id"]] = item
        if changed:
            self._save_history_locked()

    def _save_history_locked(self) -> None:
        ordered = sorted(self._tasks.values(), key=lambda t: t.get("created_at", ""), reverse=True)
        HISTORY_FILE.write_text(json.dumps(ordered, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_tasks(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted(
                (dict(t) for t in self._tasks.values()),
                key=lambda t: t.get("created_at", ""),
                reverse=True,
            )

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            task = self._tasks.get(task_id)
            return dict(task) if task else None

    def create_task(
        self,
        url: str,
        mode: str = "video",
        quality: str = "best",
        include_subtitles: bool = True,
        download_playlist: bool = False,
        cookie_mode: str = "none",
        cookie_browser: str = "edge",
        auto_open_folder: bool = False,
    ) -> dict[str, Any]:
        task_id = uuid.uuid4().hex[:8]
        dl_root = get_downloads_dir()
        folder_name = f"_staging/{task_id}"
        output_dir = dl_root / "_staging" / task_id
        output_dir.mkdir(parents=True, exist_ok=True)

        task = {
            "id": task_id,
            "url": url,
            "webpage_url": url,
            "platform": detect_platform(url),
            "mode": mode,
            "quality": quality,
            "include_subtitles": include_subtitles or mode == "subtitle_only",
            "download_playlist": download_playlist,
            "cookie_mode": cookie_mode,
            "cookie_browser": cookie_browser,
            "auto_open_folder": auto_open_folder,
            "downloads_root": str(dl_root),
            "title": url,
            "uploader": "",
            "duration": None,
            "duration_str": "未知",
            "thumbnail": "",
            "status": "queued",
            "status_text": "排队等待中...",
            "progress": 0.0,
            "speed": "",
            "eta": "",
            "folder_name": folder_name,
            "folder_display": "",
            "files": [],
            "ai_markdown_file": None,
            "has_subtitle": False,
            "subtitle_source": None,
            "transcript_preview": "",
            "ai_markdown_length": 0,
            "error": None,
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": None,
        }

        with self._lock:
            self._tasks[task_id] = task
            self._save_history_locked()

        self._executor.submit(self._run_task, task_id)
        return dict(task)

    def cancel_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return None
            if task["status"] in {"completed", "failed", "cancelled"}:
                return dict(task)
            self._cancelled_ids.add(task_id)
            task["status"] = "cancelled"
            task["status_text"] = "正在取消任务..."
            self._save_history_locked()
            return dict(task)

    def delete_task(self, task_id: str, delete_files: bool = False) -> bool:
        folder_name: str | None = None
        task_root_str: str | None = None
        with self._lock:
            task = self._tasks.pop(task_id, None)
            if not task:
                return False
            self._cancelled_ids.add(task_id)
            folder_name = task.get("folder_name")
            task_root_str = task.get("downloads_root")
            self._save_history_locked()

        downloads_root = (Path(task_root_str) if task_root_str else get_downloads_dir()).resolve()
        if delete_files and folder_name:
            target = (downloads_root / folder_name).resolve()
            if target != downloads_root and target.is_relative_to(downloads_root) and target.exists():
                shutil.rmtree(target, ignore_errors=True)
                parent = target.parent
                while parent != downloads_root and parent.is_relative_to(downloads_root):
                    try:
                        if parent.exists() and not any(parent.iterdir()):
                            parent.rmdir()
                            parent = parent.parent
                        else:
                            break
                    except Exception:
                        break
        rebuild_master_index(self.list_tasks(), downloads_root=get_downloads_dir())
        return True

    def _update_task(self, task_id: str, **fields: Any) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            task.update(fields)
            self._save_history_locked()

    def _is_cancelled(self, task_id: str) -> bool:
        with self._lock:
            return task_id in self._cancelled_ids

    def _run_task(self, task_id: str) -> None:
        task = self.get_task(task_id)
        if not task or self._is_cancelled(task_id):
            self._update_task(task_id, status="cancelled", status_text="已取消")
            return

        url = task["url"]
        platform = task["platform"]
        mode = task["mode"]
        quality = task["quality"]
        include_subtitles = task["include_subtitles"]
        download_playlist = task["download_playlist"]
        cookie_mode = task["cookie_mode"]
        cookie_browser = task["cookie_browser"]
        dl_root = Path(task.get("downloads_root") or get_downloads_dir())
        staging_root = dl_root / "_staging"
        output_dir = dl_root / task["folder_name"]
        output_dir.mkdir(parents=True, exist_ok=True)

        self._update_task(task_id, status="downloading", status_text="正在解析视频信息...")

        def progress_hook(d: dict[str, Any]) -> None:
            if self._is_cancelled(task_id):
                raise TaskCancelledError("用户取消了任务")
            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes") or 0
                pct = (downloaded / total * 100.0) if total else 0.0
                speed_raw = d.get("_speed_str") or ""
                eta_raw = d.get("_eta_str") or ""
                self._update_task(
                    task_id,
                    status="downloading",
                    progress=round(min(99.0, pct), 1),
                    speed=speed_raw.strip(),
                    eta=eta_raw.strip(),
                    status_text=f"正在下载... {pct:.1f}%",
                )
            elif status == "finished":
                self._update_task(
                    task_id,
                    status="postprocessing",
                    progress=99.0,
                    speed="",
                    eta="",
                    status_text="下载完成，正在处理音视频与字幕...",
                )

        if platform == "douyin":
            from services.douyin_extractor import download_douyin_video

            def _douyin_progress(pct: float, speed_str: str, eta_str: str) -> None:
                self._update_task(
                    task_id,
                    status="downloading",
                    progress=pct,
                    speed=speed_str,
                    eta=eta_str,
                    status_text=f"正在下载抖音视频... {pct:.1f}%",
                )

            def _douyin_status(msg: str) -> None:
                self._update_task(task_id, status="downloading", status_text=msg)

            try:
                info = download_douyin_video(
                    url=url,
                    output_dir=output_dir,
                    mode=mode,
                    include_subtitles=include_subtitles,
                    progress_cb=_douyin_progress,
                    status_cb=_douyin_status,
                    is_cancelled=lambda: self._is_cancelled(task_id),
                )
            except TaskCancelledError:
                self._update_task(
                    task_id,
                    status="cancelled",
                    status_text="已取消",
                    finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                )
                return
            except Exception as exc:
                self._update_task(
                    task_id,
                    status="failed",
                    status_text="下载失败",
                    error=str(exc),
                    finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                )
                return
        else:
            ydl_opts: dict[str, Any] = {
                "quiet": True,
                "no_warnings": True,
                "windowsfilenames": True,
                "outtmpl": str(output_dir / "%(title).80s.%(ext)s"),
                "noplaylist": not download_playlist,
                "progress_hooks": [progress_hook],
                "ignoreerrors": download_playlist,
            }

            ffmpeg_loc = find_ffmpeg_location()
            if ffmpeg_loc:
                ydl_opts["ffmpeg_location"] = ffmpeg_loc

            _apply_cookie_options(ydl_opts, cookie_mode, cookie_browser)

            if include_subtitles:
                ydl_opts["writesubtitles"] = True
                ydl_opts["writeautomaticsub"] = True
                ydl_opts["subtitleslangs"] = [
                    "ai-zh",
                    "zh-CN",
                    "zh-Hans",
                    "zh-Hant",
                    "zh",
                    "en",
                    "en-US",
                    "-danmaku",
                ]
                ydl_opts["subtitlesformat"] = "srt/vtt/best"

            if mode == "subtitle_only":
                ydl_opts["skip_download"] = True
            elif mode == "audio":
                ydl_opts["format"] = "bestaudio/best"
                ydl_opts["postprocessors"] = [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    }
                ]
            else:
                ydl_opts["format"] = _build_format_selector(quality)
                ydl_opts["merge_output_format"] = "mp4"

            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=True)
            except TaskCancelledError:
                self._update_task(
                    task_id,
                    status="cancelled",
                    status_text="已取消",
                    finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                )
                return
            except Exception as exc:
                self._update_task(
                    task_id,
                    status="failed",
                    status_text="下载失败",
                    error=translate_ytdlp_error(exc, platform),
                    finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                )
                return

        if self._is_cancelled(task_id):
            self._update_task(
                task_id,
                status="cancelled",
                status_text="已取消",
                finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )
            return

        meta_source = info or {}
        if meta_source.get("_type") == "playlist" and meta_source.get("entries"):
            valid_entries = [e for e in meta_source["entries"] if isinstance(e, dict)]
            first = valid_entries[0] if valid_entries else {}
            title = meta_source.get("title") or first.get("title") or "合集视频"
            uploader = meta_source.get("uploader") or first.get("uploader") or "未知"
            duration = first.get("duration")
            thumbnail = meta_source.get("thumbnail") or first.get("thumbnail") or ""
            description = meta_source.get("description") or first.get("description") or ""
            upload_date = first.get("upload_date") or ""
            webpage_url = meta_source.get("webpage_url") or url
        else:
            title = meta_source.get("title") or "未命名视频"
            uploader = meta_source.get("uploader") or meta_source.get("channel") or "未知"
            duration = meta_source.get("duration")
            thumbnail = meta_source.get("thumbnail") or ""
            description = meta_source.get("description") or ""
            upload_date = meta_source.get("upload_date") or ""
            webpage_url = meta_source.get("webpage_url") or url

        all_files = [p for p in sorted(output_dir.iterdir()) if p.is_file()]
        sub_files = [
            p
            for p in all_files
            if p.suffix.lower() in _SUBTITLE_EXTS and "danmaku" not in p.name.lower()
        ]

        best_sub = _pick_best_subtitle(sub_files)
        clean_text = ""
        timestamped_text = ""
        subtitle_source = None
        if best_sub is not None:
            try:
                clean_text, timestamped_text = parse_subtitle_file(best_sub)
                subtitle_source = best_sub.name
            except Exception:
                clean_text, timestamped_text = "", ""

        chapter_abstract = str(meta_source.get("chapter_abstract") or "").strip()
        chapters = meta_source.get("chapters") if isinstance(meta_source.get("chapters"), list) else []

        ai_md_content = build_ai_markdown(
            meta={
                "title": title,
                "platform": platform,
                "uploader": uploader,
                "webpage_url": webpage_url,
                "url": url,
                "duration": duration,
                "upload_date": upload_date,
                "description": description,
                "chapter_abstract": chapter_abstract,
                "chapters": chapters,
            },
            clean_text=clean_text,
            timestamped_text=timestamped_text,
            subtitle_source=subtitle_source,
        )

        safe_stem = sanitize_filename(title, max_len=60)
        ai_md_name = f"{safe_stem}.ai.md"
        ai_md_path = output_dir / ai_md_name
        ai_md_path.write_text(ai_md_content, encoding="utf-8")

        final_dir = allocate_categorized_dir(platform, uploader, title, downloads_root=dl_root)
        for src in sorted(output_dir.iterdir()):
            if src.is_file():
                if src.suffix.lower() == ".xml" and "danmaku" in src.name.lower():
                    src.unlink(missing_ok=True)
                    continue
                shutil.move(str(src), str(final_dir / src.name))
        try:
            if output_dir.exists() and not any(output_dir.iterdir()):
                output_dir.rmdir()
            if staging_root.exists() and not any(staging_root.iterdir()):
                staging_root.rmdir()
        except Exception:
            pass

        rel_folder = final_dir.relative_to(dl_root).as_posix()
        folder_display = f"{dl_root.name}/{rel_folder}"

        all_files = [p for p in sorted(final_dir.iterdir()) if p.is_file()]
        file_records: list[dict[str, Any]] = []
        for p in all_files:
            ext = p.suffix.lower()
            kind = "markdown" if p.name.endswith(".ai.md") else (
                "subtitle" if ext in _SUBTITLE_EXTS else (
                    "media" if ext in _MEDIA_EXTS else "other"
                )
            )
            file_records.append(
                {
                    "name": p.name,
                    "size": p.stat().st_size,
                    "kind": kind,
                }
            )

        has_subtitle = bool(clean_text.strip())
        has_chapters = bool(chapter_abstract or chapters)
        if has_subtitle:
            final_status_text = "已完成"
            preview_text = clean_text[:500]
        elif has_chapters:
            final_status_text = "已完成（已提取官方摘要与章节）"
            preview_text = (chapter_abstract or "\n".join(c.get("desc", "") for c in chapters))[:500]
        else:
            final_status_text = "已完成（无自带字幕）"
            preview_text = ""

        self._update_task(
            task_id,
            title=title,
            uploader=uploader,
            duration=duration,
            duration_str=format_seconds(duration),
            thumbnail=thumbnail,
            webpage_url=webpage_url,
            status="completed",
            status_text=final_status_text,
            progress=100.0,
            speed="",
            eta="",
            folder_name=rel_folder,
            folder_display=folder_display,
            files=file_records,
            ai_markdown_file=ai_md_name,
            has_subtitle=has_subtitle,
            has_chapters=has_chapters,
            subtitle_source=subtitle_source,
            transcript_preview=preview_text,
            ai_markdown_length=len(ai_md_content),
            finished_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        rebuild_master_index(self.list_tasks(), downloads_root=dl_root)

        if task.get("auto_open_folder"):
            try:
                open_in_explorer(final_dir)
            except Exception:
                pass

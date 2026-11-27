"""FastAPI server for the Bilibili / Douyin video & AI Markdown extractor."""

from __future__ import annotations

import argparse
import os
import threading
import webbrowser
from pathlib import Path
from typing import Literal

import uvicorn
import yt_dlp
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from services.clipboard_watcher import ClipboardWatcher, write_clipboard_text
from services.cookie_browser import browser_cookie_session
from services.downloader import (
    BASE_DIR,
    DOWNLOADS_DIR,
    TaskManager,
    delete_cookies_file,
    ensure_dirs,
    find_ffmpeg_location,
    get_cookie_status,
    get_downloads_dir,
    get_settings,
    open_in_explorer,
    save_cookies_text,
    parse_video_info,
    update_settings,
)
from services.url_utils import extract_urls

STATIC_DIR = BASE_DIR / "static"
_DEFAULT_DOWNLOADS_DIR = DOWNLOADS_DIR

ensure_dirs()
task_manager = TaskManager()
clipboard_watcher = ClipboardWatcher(task_manager)

app = FastAPI(title="视频素材提取助手", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ParseRequest(BaseModel):
    text: str
    cookie_mode: Literal["none", "browser", "file"] = "none"
    cookie_browser: Literal["edge", "chrome", "firefox"] = "edge"


class CreateTasksRequest(BaseModel):
    text: str
    mode: Literal["video", "audio", "subtitle_only"] = "video"
    quality: Literal["best", "1080", "720", "480"] = "best"
    include_subtitles: bool = True
    download_playlist: bool = False
    cookie_mode: Literal["none", "browser", "file"] = "none"
    cookie_browser: Literal["edge", "chrome", "firefox"] = "edge"
    auto_open_folder: bool = False


class BrowserCookieStartRequest(BaseModel):
    site: Literal["douyin", "bilibili"] = "douyin"


class ClipboardToggleRequest(BaseModel):
    enabled: bool
    mode: Literal["video", "audio", "subtitle_only"] = "video"
    quality: Literal["best", "1080", "720", "480"] = "best"
    include_subtitles: bool = True
    download_playlist: bool = False
    cookie_mode: Literal["auto", "none", "browser", "file"] = "auto"
    cookie_browser: Literal["edge", "chrome", "firefox"] = "edge"
    auto_open_folder: bool = False


class ClipboardCopyRequest(BaseModel):
    text: str


class SettingsUpdateRequest(BaseModel):
    downloads_dir: str = ""


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    index_path = STATIC_DIR / "index.html"
    return HTMLResponse(content=index_path.read_text(encoding="utf-8"))


@app.get("/favicon.ico")
def favicon() -> FileResponse:
    icon_path = STATIC_DIR / "app.ico"
    if not icon_path.is_file():
        raise HTTPException(status_code=404, detail="Icon not found")
    return FileResponse(path=str(icon_path), media_type="image/x-icon")


@app.get("/api/status")
def api_status() -> dict:
    ffmpeg_loc = find_ffmpeg_location()
    return {
        "yt_dlp_version": yt_dlp.version.__version__,
        "ffmpeg_available": ffmpeg_loc is not None,
        "ffmpeg_location": ffmpeg_loc,
        "downloads_dir": str(get_downloads_dir()),
        "default_downloads_dir": str(DOWNLOADS_DIR),
        "cookies": get_cookie_status(),
    }


@app.get("/api/settings")
def api_get_settings() -> dict:
    cfg = get_settings()
    return {
        "downloads_dir": str(get_downloads_dir()),
        "custom_downloads_dir": cfg.get("downloads_dir", ""),
        "default_downloads_dir": str(DOWNLOADS_DIR),
    }


@app.post("/api/settings")
def api_update_settings(req: SettingsUpdateRequest) -> dict:
    try:
        return update_settings(downloads_dir=req.downloads_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/parse")
def api_parse(req: ParseRequest) -> dict:
    urls = extract_urls(req.text)
    if not urls:
        raise HTTPException(status_code=400, detail="未在输入文本中检测到有效的 http/https 视频链接")

    try:
        info = parse_video_info(urls[0], cookie_mode=req.cookie_mode, cookie_browser=req.cookie_browser)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    info["extracted_urls"] = urls
    return info


@app.post("/api/tasks")
def api_create_tasks(req: CreateTasksRequest) -> dict:
    urls = extract_urls(req.text)
    if not urls:
        raise HTTPException(status_code=400, detail="未检测到有效的视频链接，请粘贴 B 站或抖音链接/分享文本")

    created = [
        task_manager.create_task(
            url=url,
            mode=req.mode,
            quality=req.quality,
            include_subtitles=req.include_subtitles,
            download_playlist=req.download_playlist,
            cookie_mode=req.cookie_mode,
            cookie_browser=req.cookie_browser,
            auto_open_folder=req.auto_open_folder,
        )
        for url in urls
    ]
    return {"tasks": created, "count": len(created)}


@app.get("/api/tasks")
def api_list_tasks() -> dict:
    return {"tasks": task_manager.list_tasks()}


@app.post("/api/tasks/{task_id}/cancel")
def api_cancel_task(task_id: str) -> dict:
    task = task_manager.cancel_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@app.delete("/api/tasks/{task_id}")
def api_delete_task(task_id: str, delete_files: bool = Query(default=False)) -> dict:
    ok = task_manager.delete_task(task_id, delete_files=delete_files)
    if not ok:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"ok": True}


def _resolve_task_folder(task_id: str) -> tuple[dict, Path]:
    task = task_manager.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    folder_name = task.get("folder_name") or ""
    if task.get("downloads_root"):
        downloads_root = Path(str(task["downloads_root"])).resolve()
    elif DOWNLOADS_DIR != _DEFAULT_DOWNLOADS_DIR:
        downloads_root = DOWNLOADS_DIR.resolve()
    else:
        downloads_root = get_downloads_dir().resolve()
    folder_path = (downloads_root / folder_name).resolve()
    if folder_path == downloads_root or not folder_path.is_relative_to(downloads_root):
        raise HTTPException(status_code=403, detail="非法目录访问")
    return task, folder_path


@app.get("/api/tasks/{task_id}/markdown")
def api_get_task_markdown(task_id: str) -> dict:
    task, folder_path = _resolve_task_folder(task_id)
    md_name = task.get("ai_markdown_file")
    if not md_name:
        raise HTTPException(status_code=404, detail="该任务尚未生成 AI Markdown 文稿")

    md_path = (folder_path / md_name).resolve()
    if not md_path.is_relative_to(folder_path) or not md_path.exists():
        raise HTTPException(status_code=404, detail="Markdown 文件不存在")

    return {
        "title": task.get("title") or "未命名视频",
        "filename": md_name,
        "has_subtitle": bool(task.get("has_subtitle")),
        "markdown": md_path.read_text(encoding="utf-8", errors="replace"),
    }


@app.get("/api/files/{task_id}/{filename:path}")
def api_download_file(task_id: str, filename: str) -> FileResponse:
    _, folder_path = _resolve_task_folder(task_id)
    target = (folder_path / filename).resolve()
    if target == folder_path or not target.is_relative_to(folder_path):
        raise HTTPException(status_code=403, detail="非法文件路径")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(path=str(target), filename=target.name)


@app.post("/api/tasks/{task_id}/open-folder")
def api_open_folder(task_id: str) -> dict:
    _, folder_path = _resolve_task_folder(task_id)
    if not folder_path.exists():
        raise HTTPException(status_code=404, detail="本地文件夹不存在")
    select_file = None
    for ext_group in ((".mp4", ".mp3", ".m4a", ".mkv", ".webm"), (".md",)):
        match = next((p for p in sorted(folder_path.iterdir()) if p.is_file() and p.suffix.lower() in ext_group), None)
        if match is not None:
            select_file = match
            break
    open_in_explorer(folder_path, select_file=select_file)
    return {"ok": True, "path": str(folder_path)}


@app.get("/api/cookies/status")
def api_cookies_status() -> dict:
    return get_cookie_status()


@app.post("/api/cookies")
async def api_save_cookies(request: Request, file: UploadFile | None = File(default=None)) -> dict:
    content = ""
    if file is not None:
        raw_bytes = await file.read()
        content = raw_bytes.decode("utf-8", errors="replace")
    else:
        try:
            body = await request.json()
            content = str(body.get("content", ""))
        except Exception as exc:
            raise HTTPException(status_code=400, detail="请提供 Cookie 文本或上传 cookies.txt 文件") from exc

    try:
        return save_cookies_text(content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/cookies")
def api_delete_cookies() -> dict:
    return delete_cookies_file()


@app.get("/api/cookies/browser/status")
def api_browser_cookie_status() -> dict:
    return {
        "browser": browser_cookie_session.status(),
        "cookies": get_cookie_status(),
    }


@app.post("/api/cookies/browser/start")
def api_browser_cookie_start(req: BrowserCookieStartRequest) -> dict:
    try:
        return browser_cookie_session.start(req.site)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/cookies/browser/save")
def api_browser_cookie_save() -> dict:
    return browser_cookie_session.save_and_close()


@app.post("/api/cookies/browser/cancel")
def api_browser_cookie_cancel() -> dict:
    return browser_cookie_session.cancel()


@app.post("/api/downloads/open-root")
def api_open_downloads_root() -> dict:
    active_dir = get_downloads_dir()
    open_in_explorer(active_dir)
    return {"ok": True, "path": str(active_dir)}


@app.get("/api/clipboard/status")
def api_clipboard_status() -> dict:
    return clipboard_watcher.status()


@app.post("/api/clipboard/toggle")
def api_clipboard_toggle(req: ClipboardToggleRequest) -> dict:
    return clipboard_watcher.toggle(
        enabled=req.enabled,
        config={
            "mode": req.mode,
            "quality": req.quality,
            "include_subtitles": req.include_subtitles,
            "download_playlist": req.download_playlist,
            "cookie_mode": req.cookie_mode,
            "cookie_browser": req.cookie_browser,
            "auto_open_folder": req.auto_open_folder,
        },
    )


@app.post("/api/clipboard/copy")
def api_clipboard_copy(req: ClipboardCopyRequest) -> dict:
    if not write_clipboard_text(req.text):
        raise HTTPException(status_code=500, detail="写入系统剪贴板失败")
    return {"ok": True}


def main() -> None:
    parser = argparse.ArgumentParser(description="B站 / 抖音视频提取与 AI 文稿工作台")
    parser.add_argument("--port", type=int, default=8765, help="监听端口 (默认 8765)")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    parser.add_argument("--open-url", type=str, default=None, help="启动后打开的指定 URL")
    args = parser.parse_args()

    url = args.open_url or f"http://127.0.0.1:{args.port}"
    if not args.no_browser:
        threading.Timer(1.2, webbrowser.open, args=[url]).start()

    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()

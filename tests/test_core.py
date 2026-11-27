"""Automated unit and API tests for URL parsing, subtitle extraction, and FastAPI endpoints."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app as app_module
import desktop_app
from services import downloader
from services.clipboard_watcher import ClipboardWatcher
from services.cookie_browser import cookies_to_netscape
from services.douyin_extractor import extract_aweme_metadata
from services.subtitle_parser import build_ai_markdown, parse_subtitle_file
from services.url_utils import detect_platform, extract_urls, normalize_url, sanitize_filename


class UrlUtilsTests(unittest.TestCase):
    def test_extract_urls_from_douyin_and_bilibili_share_texts(self) -> None:
        raw = (
            "7.48 复制打开抖音，看看【某某博主】的作品！ https://v.douyin.com/iRNB2X1/ ，\n"
            "【超详细的长视频复盘】 https://www.bilibili.com/video/BV1xx411c7mD?p=2&spm_id_from=333.999）\n"
            "重复链接 https://b23.tv/abc123 和 https://v.douyin.com/iRNB2X1/"
        )
        urls = extract_urls(raw)
        self.assertEqual(
            urls,
            [
                "https://v.douyin.com/iRNB2X1/",
                "https://www.bilibili.com/video/BV1xx411c7mD?p=2",
                "https://b23.tv/abc123",
            ],
        )

    def test_normalize_douyin_modal_id(self) -> None:
        url = "https://www.douyin.com/jingxuan?modal_id=7312345678901234567&foo=bar"
        self.assertEqual(normalize_url(url), "https://www.douyin.com/video/7312345678901234567")

    def test_detect_platform_and_sanitize_filename(self) -> None:
        self.assertEqual(detect_platform("https://www.bilibili.com/video/BV1xx411c7mD"), "bilibili")
        self.assertEqual(detect_platform("https://b23.tv/xyz"), "bilibili")
        self.assertEqual(detect_platform("https://www.douyin.com/video/123"), "douyin")
        self.assertEqual(detect_platform("https://example.com/v"), "other")

        sanitized = sanitize_filename('测试:视频<标题>?*|"\\/.  ', max_len=20)
        self.assertNotRegex(sanitized, r'[<>:"/\\|?*]')
        self.assertLessEqual(len(sanitized), 20)


class SubtitleParserTests(unittest.TestCase):
    def test_parse_srt_dedupe_and_clean_tags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            srt_path = Path(tmp) / "sample.zh-CN.srt"
            srt_path.write_text(
                "1\n00:00:01,000 --> 00:00:03,000\n<i>第一句话</i>\n\n"
                "2\n00:00:03,500 --> 00:00:05,000\n第一句话\n\n"
                "3\n00:01:05,000 --> 00:01:08,000\n第二句话\n",
                encoding="utf-8",
            )
            clean_text, ts_text = parse_subtitle_file(srt_path)
            self.assertEqual(clean_text, "第一句话\n第二句话")
            self.assertEqual(ts_text, "[00:01] 第一句话\n[01:05] 第二句话")

    def test_parse_vtt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vtt_path = Path(tmp) / "sample.vtt"
            vtt_path.write_text(
                "WEBVTT\n\n00:00:02.000 --> 00:00:04.000 align:start\n你好世界\n",
                encoding="utf-8",
            )
            clean_text, ts_text = parse_subtitle_file(vtt_path)
            self.assertEqual(clean_text, "你好世界")
            self.assertEqual(ts_text, "[00:02] 你好世界")

    def test_parse_bilibili_bcc_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bcc_path = Path(tmp) / "sample.bcc"
            bcc_path.write_text(
                '{"body": [{"from": 12.5, "to": 15.0, "content": "B站字幕第一句"}, '
                '{"from": 65.0, "to": 68.0, "content": "B站字幕第二句"}]}',
                encoding="utf-8",
            )
            clean_text, ts_text = parse_subtitle_file(bcc_path)
            self.assertEqual(clean_text, "B站字幕第一句\nB站字幕第二句")
            self.assertEqual(ts_text, "[00:12] B站字幕第一句\n[01:05] B站字幕第二句")

    def test_build_ai_markdown_with_and_without_subtitle(self) -> None:
        meta = {
            "title": "长视频深度复盘",
            "platform": "bilibili",
            "uploader": "测试UP",
            "webpage_url": "https://www.bilibili.com/video/BV1test",
            "duration": 125,
            "upload_date": "20261126",
            "description": "这是视频简介。",
        }
        md_with = build_ai_markdown(meta, "正文内容", "[00:01] 正文内容", "test.srt")
        self.assertIn("# 长视频深度复盘", md_with)
        self.assertIn("02:05", md_with)
        self.assertIn("正文内容", md_with)
        self.assertIn("带时间戳字幕", md_with)

        md_without = build_ai_markdown(meta, "", "", None)
        self.assertIn("未检测到该视频自带的平台字幕", md_without)
        self.assertNotIn("带时间戳字幕", md_without)

        meta_with_chapters = {
            **meta,
            "chapter_abstract": "这是官方内容摘要。",
            "chapters": [{"timestamp_sec": 65, "desc": "核心观点", "detail": "详细展开"}],
        }
        md_ch = build_ai_markdown(meta_with_chapters, "", "", None)
        self.assertIn("## 官方内容摘要", md_ch)
        self.assertIn("这是官方内容摘要。", md_ch)
        self.assertIn("[01:05] **核心观点**：详细展开", md_ch)


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app_module.app)

    def test_index_status_and_tasks(self) -> None:
        resp_home = self.client.get("/")
        self.assertEqual(resp_home.status_code, 200)
        self.assertIn("视频素材提取助手", resp_home.text)

        resp_status = self.client.get("/api/status")
        self.assertEqual(resp_status.status_code, 200)
        data = resp_status.json()
        self.assertIn("yt_dlp_version", data)
        self.assertTrue(data["ffmpeg_available"])

        resp_tasks = self.client.get("/api/tasks")
        self.assertEqual(resp_tasks.status_code, 200)
        self.assertIn("tasks", resp_tasks.json())

    def test_parse_invalid_input_returns_400(self) -> None:
        resp = self.client.post("/api/parse", json={"text": "没有链接的普通文本"})
        self.assertEqual(resp.status_code, 400)

    def test_cookie_lifecycle_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            tmp_cookies = tmp_dir / "cookies.txt"
            with (
                patch.object(downloader, "DATA_DIR", tmp_dir),
                patch.object(downloader, "COOKIES_FILE", tmp_cookies),
            ):
                resp_save = self.client.post(
                    "/api/cookies",
                    json={"content": "# Netscape HTTP Cookie File\n.bilibili.com\tTRUE\t/\tFALSE\t0\tSESSDATA\tabc\n"},
                )
                self.assertEqual(resp_save.status_code, 200)
                self.assertTrue(resp_save.json()["has_cookies_file"])
                self.assertEqual(resp_save.json()["cookie_entries"], 1)

                resp_get = self.client.get("/api/cookies/status")
                self.assertEqual(resp_get.status_code, 200)
                self.assertTrue(resp_get.json()["has_cookies_file"])

                resp_del = self.client.delete("/api/cookies")
                self.assertEqual(resp_del.status_code, 200)
                self.assertFalse(resp_del.json()["has_cookies_file"])

    def test_path_traversal_rejected(self) -> None:
        with patch.object(app_module.task_manager, "get_task", return_value={"id": "t1", "folder_name": "safe_dir"}):
            resp = self.client.get("/api/files/t1/../../app.py")
            self.assertIn(resp.status_code, (403, 404))

    def test_browser_cookie_status_endpoint(self) -> None:
        resp = self.client.get("/api/cookies/browser/status")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("browser", data)
        self.assertIn("active", data["browser"])
        self.assertIn("cookies", data)

    def test_clipboard_status_and_nested_folder_access(self) -> None:
        resp = self.client.get("/api/clipboard/status")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("enabled", resp.json())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_downloads = Path(tmp)
            nested = tmp_downloads / "抖音" / "作者A" / "视频标题"
            nested.mkdir(parents=True)
            sample_md = nested / "视频标题.ai.md"
            sample_md.write_text("# 标题\n", encoding="utf-8")

            with (
                patch.object(app_module, "DOWNLOADS_DIR", tmp_downloads),
                patch.object(
                    app_module.task_manager,
                    "get_task",
                    return_value={
                        "id": "t_nested",
                        "title": "视频标题",
                        "folder_name": "抖音/作者A/视频标题",
                        "ai_markdown_file": "视频标题.ai.md",
                        "has_subtitle": True,
                    },
                ),
            ):
                ok_resp = self.client.get("/api/tasks/t_nested/markdown")
                self.assertEqual(ok_resp.status_code, 200)
                self.assertIn("# 标题", ok_resp.json()["markdown"])

                bad_resp = self.client.get("/api/files/t_nested/../../../etc/passwd")
                self.assertIn(bad_resp.status_code, (403, 404))

    def test_favicon_and_clipboard_copy_and_desktop_module(self) -> None:
        fav_resp = self.client.get("/favicon.ico")
        self.assertEqual(fav_resp.status_code, 200)

        with patch.object(app_module, "write_clipboard_text", return_value=True) as mock_write:
            copy_resp = self.client.post("/api/clipboard/copy", json={"text": "测试复制"})
            self.assertEqual(copy_resp.status_code, 200)
            self.assertTrue(copy_resp.json()["ok"])
            mock_write.assert_called_once_with("测试复制")

        self.assertTrue(desktop_app.ICON_PATH.exists())
        orig_out, orig_err = sys.stdout, sys.stderr
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with patch.object(desktop_app, "DATA_DIR", Path(tmp)):
                    sys.stdout = None  # type: ignore[assignment]
                    sys.stderr = None  # type: ignore[assignment]
                    desktop_app._ensure_stdio()
                    self.assertIsNotNone(sys.stdout)
                    self.assertIsNotNone(sys.stderr)
                    self.assertFalse(sys.stdout.isatty())
                    sys.stdout._fp.close()
        finally:
            sys.stdout = orig_out
            sys.stderr = orig_err

    def test_open_in_explorer_and_open_root_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            sample_file = tmp_dir / "video.mp4"
            sample_file.write_text("x", encoding="utf-8")

            with patch("services.downloader.os.name", "nt"), patch("services.downloader.subprocess.Popen") as mock_popen:
                downloader.open_in_explorer(tmp_dir)
                mock_popen.assert_called_with(["explorer.exe", str(tmp_dir.resolve())])

                downloader.open_in_explorer(tmp_dir, select_file=sample_file)
                mock_popen.assert_called_with(["explorer.exe", "/select,", str(sample_file.resolve())])

        with patch.object(app_module, "open_in_explorer") as mock_open_root:
            resp = self.client.post("/api/downloads/open-root")
            self.assertEqual(resp.status_code, 200)
            self.assertIn("path", resp.json())
            mock_open_root.assert_called_once()

    def test_settings_endpoint_and_ffmpeg_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            tmp_data = tmp_dir / "data"
            tmp_settings = tmp_data / "settings.json"
            custom_dl = tmp_dir / "my_obsidian_videos"
            fake_ffmpeg = tmp_dir / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
            fake_ffmpeg.parent.mkdir(parents=True, exist_ok=True)
            fake_ffmpeg.write_text("stub", encoding="utf-8")

            with (
                patch.object(downloader, "DATA_DIR", tmp_data),
                patch.object(downloader, "SETTINGS_FILE", tmp_settings),
                patch.dict(os.environ, {"FFMPEG_PATH": str(fake_ffmpeg)}),
            ):
                self.assertEqual(downloader.find_ffmpeg_location(), str(fake_ffmpeg.parent))

                r_set = self.client.post("/api/settings", json={"downloads_dir": str(custom_dl)})
                self.assertEqual(r_set.status_code, 200)
                self.assertEqual(Path(r_set.json()["downloads_dir"]), custom_dl.resolve())
                self.assertTrue(custom_dl.exists())

                r_get = self.client.get("/api/settings")
                self.assertEqual(r_get.status_code, 200)
                self.assertEqual(Path(r_get.json()["downloads_dir"]), custom_dl.resolve())

                r_reset = self.client.post("/api/settings", json={"downloads_dir": ""})
                self.assertEqual(r_reset.status_code, 200)
                self.assertEqual(r_reset.json()["custom_downloads_dir"], "")


class CategorizationAndClipboardTests(unittest.TestCase):
    def test_allocate_categorized_dir_and_master_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_downloads = Path(tmp)
            with patch.object(downloader, "DOWNLOADS_DIR", tmp_downloads):
                dir1 = downloader.allocate_categorized_dir("douyin", "测试/作者", "走出低谷:思考")
                self.assertTrue(dir1.exists())
                self.assertEqual(dir1.parent.parent.name, "抖音")
                (dir1 / "video.mp4").write_text("dummy", encoding="utf-8")

                dir2 = downloader.allocate_categorized_dir("douyin", "测试/作者", "走出低谷:思考")
                self.assertTrue(dir2.name.endswith("(2)"))

                index_path = downloader.rebuild_master_index(
                    [
                        {
                            "status": "completed",
                            "platform": "douyin",
                            "uploader": "测试作者",
                            "title": "走出低谷",
                            "duration_str": "05:10",
                            "has_subtitle": True,
                            "folder_name": "抖音/测试作者/走出低谷",
                            "ai_markdown_file": "走出低谷.ai.md",
                            "webpage_url": "https://v.douyin.com/PHiUtz7jaYw/",
                        }
                    ]
                )
                content = index_path.read_text(encoding="utf-8")
                self.assertIn("# AI 视频素材总目录", content)
                self.assertIn("## 抖音", content)
                self.assertIn("### 测试作者", content)
                self.assertIn("走出低谷.ai.md", content)

    def test_clipboard_watcher_ignores_initial_and_dedupes(self) -> None:
        created_urls: list[str] = []

        class FakeTaskManager:
            def create_task(self, **kwargs: object) -> dict:
                created_urls.append(str(kwargs["url"]))
                return {"id": "fake"}

        clip_state = {"text": "初始剪贴板 https://v.douyin.com/initial/"}
        watcher = ClipboardWatcher(FakeTaskManager(), reader=lambda: clip_state["text"])
        watcher.toggle(True, start_thread=False)

        self.assertEqual(watcher.poll_once(), [])

        clip_state["text"] = "https://example.com/not-supported"
        self.assertEqual(watcher.poll_once(), [])

        clip_state["text"] = "分享视频 https://v.douyin.com/PHiUtz7jaYw/ 复制打开"
        self.assertEqual(watcher.poll_once(), ["https://v.douyin.com/PHiUtz7jaYw/"])
        self.assertEqual(watcher.poll_once(), [])
        self.assertEqual(created_urls, ["https://v.douyin.com/PHiUtz7jaYw/"])


class DouyinExtractorTests(unittest.TestCase):
    def test_extract_aweme_metadata_full_and_priority(self) -> None:
        detail = {
            "aweme_id": "7697926023714737408",
            "item_title": "关于爱情，我终于想明白了几件事",
            "desc": "关于爱情，我终于想明白了几件事\n第二行详细文案 #爱情观",
            "chapter_abstract": "一段关于爱情体验与边界的总结。",
            "chapter_list": [{"timestamp": 56500, "desc": "爱情无法被完全解释", "detail": "核心内容"}],
            "create_time": 1764200000,
            "author": {"nickname": "测试播客主"},
            "video": {
                "duration": 185400,
                "cover": {"url_list": ["https://img.example.com/cover.jpg"]},
                "bit_rate": [
                    {
                        "bit_rate": 2000000,
                        "is_h265": 1,
                        "gear_name": "normal_1080_0_bytevc1",
                        "play_addr": {"url_list": ["https://v.example.com/h265.mp4"]},
                    },
                    {
                        "bit_rate": 1200000,
                        "is_h265": 0,
                        "gear_name": "normal_720_0",
                        "play_addr": {"url_list": ["https://v.example.com/h264_720.mp4"]},
                    },
                ],
                "play_addr": {"url_list": ["https://v.example.com/default.mp4"]},
                "cla_info": {
                    "caption_infos": [
                        {"lang": "en", "url": "https://sub.example.com/en.srt"},
                        {"lang": "zh-Hans", "url": "https://sub.example.com/zh.srt"},
                    ]
                },
            },
        }
        meta = extract_aweme_metadata(detail)
        self.assertEqual(meta["title"], "关于爱情，我终于想明白了几件事")
        self.assertEqual(meta["uploader"], "测试播客主")
        self.assertAlmostEqual(meta["duration"], 185.4)
        self.assertEqual(meta["chapter_abstract"], "一段关于爱情体验与边界的总结。")
        self.assertEqual(len(meta["chapters"]), 1)
        self.assertEqual(meta["chapters"][0]["timestamp_sec"], 56)
        self.assertEqual(len(meta["upload_date"]), 8)
        self.assertEqual(meta["thumbnail"], "https://img.example.com/cover.jpg")
        self.assertEqual(meta["play_urls"][0], "https://v.example.com/h264_720.mp4")
        self.assertEqual(meta["caption_urls"][0], "https://sub.example.com/zh.srt")
        self.assertEqual(meta["webpage_url"], "https://www.douyin.com/video/7697926023714737408")

    def test_extract_aweme_metadata_defaults(self) -> None:
        meta = extract_aweme_metadata({}, fallback_url="https://v.douyin.com/abc/")
        self.assertEqual(meta["title"], "抖音视频")
        self.assertEqual(meta["uploader"], "未知作者")
        self.assertIsNone(meta["duration"])
        self.assertEqual(meta["play_urls"], [])
        self.assertEqual(meta["webpage_url"], "https://v.douyin.com/abc/")


class CookieBrowserTests(unittest.TestCase):
    def test_cookies_to_netscape_merges_and_formats(self) -> None:
        existing = "# Netscape HTTP Cookie File\n.bilibili.com\tTRUE\t/\tFALSE\t0\tSESSDATA\tbili_val\n"
        pw_cookies = [
            {
                "domain": ".douyin.com",
                "path": "/",
                "secure": True,
                "expires": 1800000000.9,
                "name": "s_v_web_id",
                "value": "verify_123",
            },
            {
                "domain": "www.douyin.com",
                "path": "/",
                "secure": False,
                "expires": -1,
                "name": "session_only",
                "value": "abc",
            },
        ]
        result = cookies_to_netscape(pw_cookies, existing_text=existing)
        self.assertIn(".bilibili.com\tTRUE\t/\tFALSE\t0\tSESSDATA\tbili_val", result)
        self.assertIn(".douyin.com\tTRUE\t/\tTRUE\t1800000000\ts_v_web_id\tverify_123", result)
        self.assertIn("www.douyin.com\tFALSE\t/\tFALSE\t0\tsession_only\tabc", result)


if __name__ == "__main__":
    unittest.main()

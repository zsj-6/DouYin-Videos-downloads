"""Subtitle parsers (SRT/VTT/JSON3/BCC/ASS) and AI Markdown builder."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SSA_TAG_RE = re.compile(r"\{\\[^}]*\}")
_SRT_TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[,.](\d{1,3})"
)


def format_seconds(seconds: float | int | None) -> str:
    """Format seconds as MM:SS or HH:MM:SS."""
    if seconds is None:
        return "未知"
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _clean_cue_text(text: str) -> str:
    """Strip subtitle formatting tags and collapse whitespace."""
    cleaned = _SSA_TAG_RE.sub("", text)
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    cleaned = cleaned.replace("\\N", " ").replace("\\n", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _dedupe_entries(entries: list[tuple[float, str]]) -> tuple[str, str]:
    """Build clean paragraph text and timestamped text while removing consecutive duplicates."""
    clean_lines: list[str] = []
    timestamped_lines: list[str] = []
    prev_text = ""

    for start_sec, raw_text in entries:
        text = _clean_cue_text(raw_text)
        if not text or text == prev_text:
            continue
        prev_text = text
        clean_lines.append(text)
        timestamped_lines.append(f"[{format_seconds(start_sec)}] {text}")

    clean_text = "\n".join(clean_lines)
    timestamped_text = "\n".join(timestamped_lines)
    return clean_text, timestamped_text


def _parse_srt_or_vtt(content: str) -> list[tuple[float, str]]:
    """Parse SRT or WebVTT cue blocks into (start_seconds, text) tuples."""
    entries: list[tuple[float, str]] = []
    blocks = re.split(r"\r?\n\s*\r?\n", content.strip())

    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        if lines[0].upper().startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue

        time_idx = -1
        start_sec = 0.0
        for idx, line in enumerate(lines):
            match = _SRT_TIME_RE.search(line)
            if match:
                hours = int(match.group(1) or 0)
                minutes = int(match.group(2))
                seconds = int(match.group(3))
                start_sec = hours * 3600 + minutes * 60 + seconds
                time_idx = idx
                break

        if time_idx == -1:
            continue

        text_lines = lines[time_idx + 1 :]
        if text_lines:
            entries.append((start_sec, " ".join(text_lines)))
    return entries


def _parse_json_subtitle(content: str) -> list[tuple[float, str]]:
    """Parse YouTube json3 or Bilibili BCC/JSON subtitle payloads."""
    data = json.loads(content)
    entries: list[tuple[float, str]] = []

    if isinstance(data, dict) and isinstance(data.get("body"), list):
        for item in data["body"]:
            if not isinstance(item, dict):
                continue
            text = str(item.get("content", "")).strip()
            start = float(item.get("from", 0) or 0)
            if text:
                entries.append((start, text))
        return entries

    if isinstance(data, dict) and isinstance(data.get("events"), list):
        for event in data["events"]:
            if not isinstance(event, dict):
                continue
            segs = event.get("segs")
            if not isinstance(segs, list):
                continue
            text = "".join(str(seg.get("utf8", "")) for seg in segs if isinstance(seg, dict)).strip()
            start_ms = float(event.get("tStartMs", 0) or 0)
            if text:
                entries.append((start_ms / 1000.0, text))
        return entries

    return entries


def _parse_ass_subtitle(content: str) -> list[tuple[float, str]]:
    """Parse ASS/SSA Dialogue lines."""
    entries: list[tuple[float, str]] = []
    for line in content.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if len(parts) < 10:
            continue
        start_raw = parts[1].strip()
        text = parts[9].strip()
        m = re.match(r"(\d+):(\d{2}):(\d{2})", start_raw)
        start_sec = 0.0
        if m:
            start_sec = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        if text:
            entries.append((start_sec, text))
    return entries


def parse_subtitle_file(path: Path) -> tuple[str, str]:
    """Parse a subtitle file and return (clean_text, timestamped_text)."""
    content = path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    suffix = path.suffix.lower()

    entries: list[tuple[float, str]]
    if suffix in {".json", ".json3", ".bcc"}:
        entries = _parse_json_subtitle(content)
    elif suffix in {".ass", ".ssa"}:
        entries = _parse_ass_subtitle(content)
    else:
        entries = _parse_srt_or_vtt(content)

    return _dedupe_entries(entries)


def _format_upload_date(raw_date: str | None) -> str:
    if not raw_date:
        return "未知"
    s = str(raw_date).strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s


def build_ai_markdown(
    meta: dict,
    clean_text: str,
    timestamped_text: str,
    subtitle_source: str | None,
) -> str:
    """Build an AI-ready Markdown document with metadata, description, and transcript."""
    platform_names = {
        "bilibili": "B站 (Bilibili)",
        "douyin": "抖音 (Douyin)",
        "other": "其他平台",
    }
    title = meta.get("title") or "未命名视频"
    platform = platform_names.get(meta.get("platform", "other"), "其他平台")
    uploader = meta.get("uploader") or "未知"
    webpage_url = meta.get("webpage_url") or meta.get("url") or ""
    duration_str = format_seconds(meta.get("duration"))
    upload_date = _format_upload_date(meta.get("upload_date"))
    extracted_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    description = (meta.get("description") or "").strip()

    lines = [
        f"# {title}",
        "",
        "## 视频信息",
        f"- **来源平台**: {platform}",
        f"- **UP主 / 作者**: {uploader}",
        f"- **原始链接**: {webpage_url}",
        f"- **视频时长**: {duration_str}",
        f"- **发布日期**: {upload_date}",
        f"- **提取时间**: {extracted_at}",
    ]

    if subtitle_source:
        lines.append(f"- **字幕来源**: {subtitle_source}")

    if description:
        lines.extend(["", "## 视频简介", "", description])

    chapter_abstract = str(meta.get("chapter_abstract") or "").strip()
    chapters = meta.get("chapters") if isinstance(meta.get("chapters"), list) else []

    if chapter_abstract:
        lines.extend(["", "## 官方内容摘要", "", chapter_abstract])

    if chapters:
        lines.extend(["", "## 视频章节大纲（带时间戳）", ""])
        for ch in chapters:
            if not isinstance(ch, dict):
                continue
            ts_label = format_seconds(ch.get("timestamp_sec", 0))
            ch_desc = str(ch.get("desc") or "").strip()
            ch_detail = str(ch.get("detail") or "").strip()
            if ch_desc and ch_detail:
                lines.append(f"- [{ts_label}] **{ch_desc}**：{ch_detail}")
            elif ch_desc or ch_detail:
                lines.append(f"- [{ts_label}] {ch_desc or ch_detail}")

    lines.extend(["", "## 字幕文稿（精简版，适合直接喂给 AI）", ""])
    if clean_text.strip():
        lines.append(clean_text.strip())
    elif chapter_abstract or chapters:
        lines.append(
            "> 该视频未提供逐字外挂字幕轨道，已为你提取上方的 **官方内容摘要** 与 **带时间戳章节大纲**（可直接用于 AI 总结与提问）。\n"
            "> 如需完整逐字稿，可将本目录内同步保存的视频/音频文件传给支持音频理解的 AI 工具。"
        )
    else:
        lines.append(
            "> 未检测到该视频自带的平台字幕（部分视频仅将文字压制在画面中，或需登录 Cookie 才能抓取 B 站 AI 字幕）。\n"
            "> 如需让 AI 总结该视频，可将本工具同时下载的 `.mp3` / `.m4a` 音频文件直接上传至支持音频理解的 AI 工具。"
        )

    if timestamped_text.strip():
        lines.extend(
            [
                "",
                "## 带时间戳字幕",
                "",
                "<details>",
                "<summary>点击展开完整带时间戳文本</summary>",
                "",
                "```text",
                timestamped_text.strip(),
                "```",
                "",
                "</details>",
            ]
        )

    return "\n".join(lines).rstrip() + "\n"

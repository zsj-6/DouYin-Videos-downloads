"""URL extraction, normalization, platform detection, and filename helpers."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

_URL_REGEX = re.compile(r"https?://[^\s<>\"'\]\)]+", re.IGNORECASE)
_TRAILING_PUNCT = "，。！？；：、）】》」』”’.,!?;:)]}>\"'"
_INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def normalize_url(url: str) -> str:
    """Normalize pasted URLs from Bilibili and Douyin share texts."""
    cleaned = url.strip().rstrip(_TRAILING_PUNCT)
    if not cleaned:
        return ""

    parsed = urlparse(cleaned)
    host = parsed.netloc.lower()

    if "douyin.com" in host:
        qs = parse_qs(parsed.query)
        modal_ids = qs.get("modal_id")
        if modal_ids and modal_ids[0].isdigit():
            return f"https://www.douyin.com/video/{modal_ids[0]}"

    if "bilibili.com" in host and parsed.path.startswith("/video/"):
        qs = parse_qs(parsed.query)
        kept_params: dict[str, str] = {}
        if "p" in qs and qs["p"]:
            kept_params["p"] = qs["p"][0]
        new_query = urlencode(kept_params) if kept_params else ""
        return urlunparse((parsed.scheme or "https", parsed.netloc, parsed.path, "", new_query, ""))

    return cleaned


def extract_urls(raw_text: str) -> list[str]:
    """Extract and deduplicate HTTP(S) URLs from share text or multi-line input."""
    if not raw_text:
        return []

    urls: list[str] = []
    seen: set[str] = set()
    for match in _URL_REGEX.finditer(raw_text):
        normalized = normalize_url(match.group(0))
        if not normalized:
            continue
        parsed = urlparse(normalized)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            continue
        if normalized not in seen:
            seen.add(normalized)
            urls.append(normalized)
    return urls


def detect_platform(url: str) -> str:
    """Detect source platform from URL host."""
    host = urlparse(url).netloc.lower()
    if "bilibili.com" in host or "b23.tv" in host:
        return "bilibili"
    if "douyin.com" in host or "iesdouyin.com" in host:
        return "douyin"
    return "other"


def sanitize_filename(name: str, max_len: int = 60) -> str:
    """Sanitize a string into a safe Windows filename stem."""
    cleaned = _INVALID_WIN_CHARS.sub("_", name or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip().rstrip(". ")
    if not cleaned:
        return "video"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(". ")
    return cleaned or "video"

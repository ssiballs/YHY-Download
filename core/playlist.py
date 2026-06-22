"""YouTube playlist parsing and enqueue helpers."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable
from urllib.parse import parse_qs, urljoin, urlparse

from core.resume_policy import ResumePolicy
from utils.file_ops import sanitize_filename


YOUTUBE_HOST_PARTS = ("youtube.com", "youtube-nocookie.com", "youtu.be")
DYNAMIC_PLAYLIST_PREFIXES = ("RD", "RDEM", "RDCLAK", "RDMM")


@dataclass(frozen=True)
class PlaylistEntry:
    index: int
    title: str
    url: str
    video_id: str = ""
    thumbnail: str = ""
    available: bool = True
    skip_reason: str = ""
    warning: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PlaylistPreview:
    title: str
    source_url: str
    entries: list[PlaylistEntry]
    total_count: int
    is_dynamic: bool
    limit_applied: bool
    max_items: int | None = None
    playlist_id: str = ""
    thumbnail: str = ""

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["entries"] = [entry.as_dict() for entry in self.entries]
        return data


def _query_params(url: str) -> dict[str, list[str]]:
    try:
        return parse_qs(urlparse(url).query)
    except Exception:
        return {}


def _host(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""


def is_youtube_url(url: str) -> bool:
    host = _host(url)
    return any(part in host for part in YOUTUBE_HOST_PARTS)


def playlist_id_from_url(url: str) -> str:
    values = _query_params(url).get("list") or []
    return str(values[0] if values else "").strip()


def is_youtube_playlist_url(url: str) -> bool:
    if not is_youtube_url(url):
        return False
    parsed = urlparse(url)
    if parsed.path.rstrip("/").endswith("/playlist"):
        return bool(playlist_id_from_url(url))
    return bool(playlist_id_from_url(url))


def is_dynamic_playlist_id(playlist_id: str) -> bool:
    cleaned = str(playlist_id or "").strip().upper()
    return cleaned.startswith(DYNAMIC_PLAYLIST_PREFIXES)


def is_dynamic_playlist_url(url: str) -> bool:
    params = _query_params(url)
    if str((params.get("start_radio") or [""])[0]).strip() in {"1", "true", "True"}:
        return True
    return is_dynamic_playlist_id(playlist_id_from_url(url))


def _first_thumbnail(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and item.get("url"):
                return str(item["url"])
    return ""


def _entry_url(entry: dict[str, Any]) -> str:
    webpage_url = str(entry.get("webpage_url") or "").strip()
    if webpage_url:
        return webpage_url

    raw_url = str(entry.get("url") or "").strip()
    if raw_url.startswith("http://") or raw_url.startswith("https://"):
        return raw_url
    if raw_url.startswith("/"):
        return urljoin("https://www.youtube.com", raw_url)

    video_id = str(entry.get("id") or raw_url or "").strip()
    if video_id:
        return f"https://www.youtube.com/watch?v={video_id}"
    return ""


def _entry_id(entry: dict[str, Any], url: str) -> str:
    raw_id = str(entry.get("id") or "").strip()
    if raw_id:
        return raw_id
    values = _query_params(url).get("v") or []
    return str(values[0] if values else "").strip()


def _entry_title(entry: dict[str, Any], fallback_index: int) -> str:
    return str(entry.get("title") or entry.get("id") or f"Video {fallback_index}").strip()


def _unavailable_reason(entry: dict[str, Any], *, title: str, url: str) -> tuple[bool, str, str]:
    availability = str(entry.get("availability") or "").strip().lower()
    title_lower = title.lower()

    unavailable_by_availability = {
        "deleted": "삭제된 영상",
        "removed": "삭제된 영상",
        "blocked": "차단된 영상",
        "unavailable": "사용할 수 없는 영상",
    }
    auth_needed = {
        "private": "비공개 영상",
        "needs_auth": "로그인 필요",
        "premium_only": "Premium 전용 영상",
        "subscriber_only": "구독자 전용 영상",
    }

    if availability in unavailable_by_availability:
        return False, unavailable_by_availability[availability], ""

    if not url:
        if availability in auth_needed:
            return False, auth_needed[availability], ""
        if "private" in title_lower or "비공개" in title:
            return False, "비공개 영상", ""
        if "deleted" in title_lower or "removed" in title_lower or "삭제" in title:
            return False, "삭제된 영상", ""
        return False, "URL 없음", ""

    if availability in auth_needed:
        return True, "", f"{auth_needed[availability]} - 브라우저 쿠키가 필요할 수 있음"

    return True, "", ""


def _playlist_thumbnail(info: dict[str, Any], entries: list[PlaylistEntry]) -> str:
    own = _first_thumbnail(info.get("thumbnail") or info.get("thumbnails"))
    if own:
        return own
    for entry in entries:
        if entry.thumbnail:
            return entry.thumbnail
    return ""


def parse_flat_playlist_info(
    info: dict[str, Any],
    *,
    source_url: str,
    max_dynamic_items: int | None = None,
) -> PlaylistPreview:
    raw_entries = info.get("entries")
    if isinstance(raw_entries, list):
        raw_entry_items = raw_entries
    elif isinstance(raw_entries, Iterable):
        raw_entry_items = list(raw_entries)
    else:
        raw_entry_items = []
    raw_entry_count = len(raw_entry_items)

    playlist_id = str(info.get("playlist_id") or info.get("id") or playlist_id_from_url(source_url)).strip()
    is_dynamic = (
        is_dynamic_playlist_url(source_url)
        or is_dynamic_playlist_id(playlist_id)
        or bool(info.get("is_live"))
    )

    max_items = max(1, int(max_dynamic_items)) if max_dynamic_items else None
    entries: list[PlaylistEntry] = []
    seen_urls: set[str] = set()

    for raw in raw_entry_items:
        if is_dynamic and max_items is not None and len(entries) >= max_items:
            break
        if not isinstance(raw, dict):
            entries.append(
                PlaylistEntry(
                    index=len(entries) + 1,
                    title="읽을 수 없는 항목",
                    url="",
                    available=False,
                    skip_reason="항목 정보 없음",
                )
            )
            continue

        url = _entry_url(raw)
        title = _entry_title(raw, len(entries) + 1)
        available, skip_reason, warning = _unavailable_reason(raw, title=title, url=url)
        if url in seen_urls:
            available = False
            skip_reason = "중복 항목"
            warning = ""
        elif url:
            seen_urls.add(url)

        entries.append(
            PlaylistEntry(
                index=len(entries) + 1,
                title=title,
                url=url,
                video_id=_entry_id(raw, url),
                thumbnail=_first_thumbnail(raw.get("thumbnail") or raw.get("thumbnails")),
                available=available,
                skip_reason=skip_reason,
                warning=warning,
            )
        )

    raw_count = info.get("playlist_count") or info.get("n_entries") or info.get("entries_count") or raw_entry_count
    try:
        total_count = int(raw_count)
    except Exception:
        total_count = len(entries)

    if total_count < len(entries):
        total_count = len(entries)

    limit_applied = bool(is_dynamic and max_items is not None and total_count > len(entries))
    title = str(info.get("title") or info.get("playlist_title") or "YouTube Playlist").strip()
    return PlaylistPreview(
        title=title,
        source_url=source_url,
        entries=entries,
        total_count=total_count,
        is_dynamic=is_dynamic,
        limit_applied=limit_applied,
        max_items=max_items if is_dynamic else None,
        playlist_id=playlist_id,
        thumbnail=_playlist_thumbnail(info, entries),
    )


def playlist_folder_name(title: str, fallback: str = "playlist") -> str:
    return sanitize_filename(str(title or "").strip() or fallback)


def build_download_key(
    *,
    url: str,
    format_mode: str,
    extract_audio: bool,
    audio_format: str,
) -> str:
    mode = "audio" if extract_audio else "video"
    return "||".join(
        [
            url.strip(),
            mode,
            str(audio_format or "").strip().lower(),
            str(format_mode or "").strip().lower(),
        ]
    )


def split_duplicate_entries(
    entries: Iterable[PlaylistEntry],
    *,
    resume_policy: ResumePolicy | None,
    format_mode: str,
    extract_audio: bool,
    audio_format: str,
) -> tuple[list[PlaylistEntry], list[PlaylistEntry]]:
    pending: list[PlaylistEntry] = []
    skipped: list[PlaylistEntry] = []

    for entry in entries:
        if not entry.available or not entry.url:
            skipped.append(entry)
            continue

        key = build_download_key(
            url=entry.url,
            format_mode=format_mode,
            extract_audio=extract_audio,
            audio_format=audio_format,
        )
        if resume_policy is not None and resume_policy.is_downloaded(key):
            skipped.append(entry)
        else:
            pending.append(entry)

    return pending, skipped

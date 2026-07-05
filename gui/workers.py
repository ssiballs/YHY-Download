from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Dict, Iterable

from PySide6.QtCore import QObject, QThread, Signal, Slot

from core.config import DEFAULT_VIDEO_FORMAT
from core.playlist import is_dynamic_playlist_url, parse_flat_playlist_info
from core.ytdlp_client import (
    DownloadResult,
    YtdlpClient,
    YtdlpClientError,
    YtdlpDownloadCanceled,
    auto_instagram_cookie_file,
    create_temp_instagram_cookie_file,
    delete_temp_instagram_cookie_file,
    is_instagram_access_error,
)

try:
    import yt_dlp
except Exception as exc:  # pragma: no cover
    yt_dlp = None
    _YT_DLP_IMPORT_ERROR = exc


def _normalize_int(value: Any) -> int | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, str):
            cleaned = value.strip().replace(",", "").replace("px", "")
            if not cleaned:
                return None
            return int(float(cleaned))
        return int(value)
    except Exception:
        return None


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _height_from_note(note: str | None) -> int | None:
    if not note:
        return None
    match = re.search(r"(\d{3,4})p", note)
    if not match:
        return None
    return _normalize_int(match.group(1))


def _video_format_key(fmt: Dict[str, Any]) -> tuple[int, int]:
    height = _normalize_int(fmt.get("height"))
    if height is None:
        height = _height_from_note(_clean_text(fmt.get("format_note") or fmt.get("format")))
    fps = _normalize_int(fmt.get("fps"))
    return int(height or 0), int(fps or 0)


def _audio_bitrate(fmt: Dict[str, Any]) -> int:
    return int(_normalize_int(fmt.get("abr")) or _normalize_int(fmt.get("tbr")) or 0)


def _join_selector_parts(parts: Iterable[str]) -> str:
    unique_parts: list[str] = []
    seen: set[str] = set()

    for part in parts:
        cleaned = str(part or "").strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        unique_parts.append(cleaned)

    return "/".join(unique_parts)


def _build_video_expression(fmt: Dict[str, Any]) -> str:
    height, _ = _video_format_key(fmt)
    ext = _clean_text(fmt.get("ext"))
    format_id = _clean_text(fmt.get("format_id"))
    selector_parts: list[str] = []
    video_selectors: list[str] = []
    progressive_selectors: list[str] = []

    if height > 0:
        selector_parts.append(
            f"bestvideo[height<={height}][ext=mp4][vcodec^=avc1][protocol!=m3u8_native]+"
            "bestaudio[ext=m4a][acodec^=mp4a]"
        )
        selector_parts.append(
            f"bestvideo[height<={height}][vcodec^=avc1][protocol!=m3u8_native]+"
            "bestaudio[acodec^=mp4a]"
        )
        selector_parts.append(
            f"best[height<={height}][ext=mp4][vcodec^=avc1][acodec^=mp4a][protocol!=m3u8_native]"
        )

    if format_id:
        selector_parts.append(f"{format_id}+bestaudio[ext=m4a][acodec^=mp4a]/{format_id}+bestaudio/{format_id}")

    if height > 0 and ext:
        video_selectors.append(f"bestvideo[height<={height}][ext={ext}][protocol!=m3u8_native]")
        progressive_selectors.append(f"best[height<={height}][ext={ext}][protocol!=m3u8_native]")
    if height > 0:
        video_selectors.append(f"bestvideo[height<={height}][protocol!=m3u8_native]")
        progressive_selectors.append(f"best[height<={height}][protocol!=m3u8_native]")
    if ext:
        video_selectors.append(f"bestvideo[ext={ext}][protocol!=m3u8_native]")
        progressive_selectors.append(f"best[ext={ext}][protocol!=m3u8_native]")

    audio_selectors = ["bestaudio"]
    if ext == "mp4":
        audio_selectors.insert(0, "bestaudio[ext=m4a]")
    elif ext == "webm":
        audio_selectors.insert(0, "bestaudio[ext=webm]")

    for video_selector in video_selectors:
        for audio_selector in audio_selectors:
            selector_parts.append(f"{video_selector}+{audio_selector}")
    selector_parts.extend(progressive_selectors)
    selector_parts.append("best")
    return _join_selector_parts(selector_parts)


def _build_audio_expression(fmt: Dict[str, Any]) -> str:
    bitrate = _audio_bitrate(fmt)
    ext = _clean_text(fmt.get("ext"))
    format_id = _clean_text(fmt.get("format_id"))
    selector_parts: list[str] = []

    if format_id:
        selector_parts.append(format_id)
    if bitrate > 0 and ext:
        selector_parts.append(f"bestaudio[abr<={bitrate}][ext={ext}]")
    if bitrate > 0:
        selector_parts.append(f"bestaudio[abr<={bitrate}]")
    if ext:
        selector_parts.append(f"bestaudio[ext={ext}]")
    selector_parts.extend(["bestaudio", "best"])
    return _join_selector_parts(selector_parts)


def _pick_best_video_formats(formats: Iterable[Dict[str, Any]]) -> list[Dict[str, Any]]:
    by_key: Dict[tuple[int, int], Dict[str, Any]] = {}

    for fmt in formats:
        if not isinstance(fmt, dict):
            continue

        format_id = _clean_text(fmt.get("format_id"))
        vcodec = _clean_text(fmt.get("vcodec")).lower()
        protocol = _clean_text(fmt.get("protocol")).lower()
        source_url = _clean_text(fmt.get("url") or fmt.get("manifest_url"))
        if not format_id or vcodec in {"", "none"}:
            continue
        if not source_url or protocol == "m3u8_native":
            continue

        height, fps = _video_format_key(fmt)
        if height <= 0:
            continue

        key = (height, fps)
        width = _normalize_int(fmt.get("width")) or 0
        ext = _clean_text(fmt.get("ext"))
        note = _clean_text(fmt.get("format_note") or fmt.get("format"))
        bitrate = _normalize_int(fmt.get("tbr")) or 0
        filesize = _normalize_int(fmt.get("filesize")) or 0
        quality_score = bitrate + (filesize // (1024 * 1024))

        existing = by_key.get(key)
        existing_score = (existing.get("__score") if isinstance(existing, dict) else 0) or 0
        if existing is not None and quality_score <= existing_score:
            continue

        label_parts = [f"{height}p"]
        if width > 0:
            label_parts.append(f"{width}x{height}")
        if fps > 0:
            label_parts.append(f"{fps}fps")
        if ext:
            label_parts.append(ext)
        if note:
            label_parts.append(note)

        by_key[key] = {
            "label": " / ".join(label_parts),
            "format_expr": _build_video_expression(fmt),
            "sort_height": height,
            "sort_fps": fps,
            "sort_width": width,
            "__score": quality_score,
        }

    items = list(by_key.values())
    items.sort(
        key=lambda item: (
            int(item.get("sort_height", 0)),
            int(item.get("sort_fps", 0)),
            int(item.get("sort_width", 0)),
        ),
        reverse=True,
    )
    return items


def _pick_audio_formats(formats: Iterable[Dict[str, Any]]) -> list[Dict[str, Any]]:
    items: list[Dict[str, Any]] = []
    seen_labels: set[str] = set()

    for fmt in formats:
        if not isinstance(fmt, dict):
            continue

        format_id = _clean_text(fmt.get("format_id"))
        acodec = _clean_text(fmt.get("acodec")).lower()
        vcodec = _clean_text(fmt.get("vcodec")).lower()
        source_url = _clean_text(fmt.get("url") or fmt.get("manifest_url"))
        if not format_id or acodec in {"", "none"}:
            continue
        if vcodec not in {"", "none"}:
            continue
        if not source_url:
            continue

        bitrate = _audio_bitrate(fmt)
        ext = _clean_text(fmt.get("ext"))
        note = _clean_text(fmt.get("format_note") or fmt.get("format"))

        label_parts = []
        if bitrate > 0:
            label_parts.append(f"{bitrate} kbps")
        else:
            label_parts.append("오디오")
        if ext:
            label_parts.append(ext)
        if note:
            label_parts.append(note)
        if acodec and acodec != "none":
            label_parts.append(acodec)

        label = " / ".join(label_parts)
        if label in seen_labels:
            continue

        seen_labels.add(label)
        items.append(
            {
                "label": f"{label} -> MP3",
                "format_expr": _build_audio_expression(fmt),
                "sort_bitrate": bitrate,
                "sort_ext": ext,
            }
        )

    items.sort(
        key=lambda item: (
            int(item.get("sort_bitrate", 0)),
            str(item.get("sort_ext", "")),
            str(item.get("format_expr", "")),
        ),
        reverse=True,
    )
    return items


@dataclass
class FormatProbeConfig:
    url: str
    cookies_from_browser: tuple[str, ...] | list[str] | None = None
    cookies_file: str | None = None
    impersonate: str | None = None


class FormatProbeWorker(QThread):
    formats_ready = Signal(str, dict)
    error_signal = Signal(str, str)

    def __init__(self, config: FormatProbeConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config

    @Slot()
    def run(self) -> None:
        if yt_dlp is None:
            self.error_signal.emit(self._config.url, f"yt-dlp import failed: {_YT_DLP_IMPORT_ERROR}")
            return

        try:
            def build_opts(cookies_file: str | None = None) -> Dict[str, Any]:
                ydl_opts: Dict[str, Any] = {
                    "quiet": True,
                    "noprogress": True,
                    "skip_download": True,
                    "extract_flat": False,
                    "noplaylist": True,
                    "socket_timeout": 10,
                    "extractor_retries": 1,
                }
                if cookies_file or self._config.cookies_file:
                    ydl_opts["cookiefile"] = cookies_file or self._config.cookies_file
                elif self._config.cookies_from_browser:
                    ydl_opts["cookiesfrombrowser"] = list(self._config.cookies_from_browser)
                if self._config.impersonate:
                    ydl_opts["impersonate"] = self._config.impersonate
                return ydl_opts

            def extract_info(cookies_file: str | None = None) -> Any:
                with yt_dlp.YoutubeDL(build_opts(cookies_file)) as ydl:
                    return ydl.extract_info(self._config.url, download=False)

            try:
                info = extract_info()
            except Exception as exc:
                if self._config.cookies_file or self._config.cookies_from_browser or not is_instagram_access_error(exc):
                    raise
                source_cookie_file = auto_instagram_cookie_file()
                if not source_cookie_file:
                    raise
                temp_cookie_file = create_temp_instagram_cookie_file(source_cookie_file)
                try:
                    info = extract_info(temp_cookie_file)
                finally:
                    delete_temp_instagram_cookie_file(temp_cookie_file)

            if self.isInterruptionRequested():
                return

            if not isinstance(info, dict):
                self.error_signal.emit(self._config.url, "메타데이터 조회 결과가 비어 있습니다.")
                return

            raw_formats = info.get("formats")
            if not isinstance(raw_formats, list) or not raw_formats:
                self.error_signal.emit(self._config.url, "사용 가능한 품질을 찾지 못했습니다.")
                return

            video_items = _pick_best_video_formats(raw_formats)[:24]
            audio_items = _pick_audio_formats(raw_formats)[:24]
            if not video_items and not audio_items:
                self.error_signal.emit(self._config.url, "실제로 받을 수 있는 품질 목록이 없습니다.")
                return

            self.formats_ready.emit(
                self._config.url,
                {
                    "video": video_items,
                    "audio": audio_items,
                },
            )
        except Exception as exc:
            self.error_signal.emit(self._config.url, str(exc))


@dataclass
class PlaylistProbeConfig:
    url: str
    cookies_from_browser: tuple[str, ...] | list[str] | None = None
    cookies_file: str | None = None
    max_dynamic_items: int = 50
    impersonate: str | None = None


class PlaylistProbeWorker(QThread):
    playlist_ready = Signal(str, dict)
    error_signal = Signal(str, str)

    def __init__(self, config: PlaylistProbeConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config

    @Slot()
    def run(self) -> None:
        if yt_dlp is None:
            self.error_signal.emit(self._config.url, f"yt-dlp import failed: {_YT_DLP_IMPORT_ERROR}")
            return

        try:
            def build_opts(cookies_file: str | None = None) -> Dict[str, Any]:
                ydl_opts: Dict[str, Any] = {
                    "quiet": True,
                    "noprogress": True,
                    "skip_download": True,
                    "extract_flat": True,
                    "ignoreerrors": True,
                    "socket_timeout": 10,
                    "extractor_retries": 1,
                }
                if is_dynamic_playlist_url(self._config.url):
                    ydl_opts["playlistend"] = max(1, int(self._config.max_dynamic_items))
                if cookies_file or self._config.cookies_file:
                    ydl_opts["cookiefile"] = cookies_file or self._config.cookies_file
                elif self._config.cookies_from_browser:
                    ydl_opts["cookiesfrombrowser"] = list(self._config.cookies_from_browser)
                if self._config.impersonate:
                    ydl_opts["impersonate"] = self._config.impersonate
                return ydl_opts

            def extract_info(cookies_file: str | None = None) -> Any:
                with yt_dlp.YoutubeDL(build_opts(cookies_file)) as ydl:
                    return ydl.extract_info(self._config.url, download=False)

            try:
                info = extract_info()
            except Exception as exc:
                if self._config.cookies_file or self._config.cookies_from_browser or not is_instagram_access_error(exc):
                    raise
                source_cookie_file = auto_instagram_cookie_file()
                if not source_cookie_file:
                    raise
                temp_cookie_file = create_temp_instagram_cookie_file(source_cookie_file)
                try:
                    info = extract_info(temp_cookie_file)
                finally:
                    delete_temp_instagram_cookie_file(temp_cookie_file)

            if self.isInterruptionRequested():
                return
            if not isinstance(info, dict):
                self.error_signal.emit(self._config.url, "재생목록 조회 결과가 비어 있습니다.")
                return

            preview = parse_flat_playlist_info(
                info,
                source_url=self._config.url,
                max_dynamic_items=max(1, int(self._config.max_dynamic_items)),
            )
            if not preview.entries:
                self.error_signal.emit(self._config.url, "추가할 수 있는 영상이 없습니다.")
                return

            self.playlist_ready.emit(self._config.url, preview.as_dict())
        except Exception as exc:
            self.error_signal.emit(self._config.url, str(exc))


class WorkerState:
    QUEUED = "Queued"
    RUNNING = "Running"
    PAUSED = "Paused"
    COMPLETED = "Completed"
    FAILED = "Failed"
    CANCELED = "Canceled"


@dataclass
class WorkerConfig:
    task_id: str
    url: str
    output_dir: str
    format_mode: str = DEFAULT_VIDEO_FORMAT
    extract_audio: bool = False
    audio_format: str = "mp3"
    archive_path: str | None = None
    ffmpeg_path: str | None = None
    retries: int = 8
    continue_download: bool = True
    use_ffmpeg_copy_merge: bool = True
    cookies_from_browser: tuple[str, ...] | list[str] | None = None
    impersonate: str | None = None
    extra_ydl_opts: Dict[str, Any] = field(default_factory=dict)


@dataclass
class WorkerResult:
    task_id: str
    success: bool
    status: str
    info: Dict[str, Any]


class DownloadWorker(QThread):
    progress_signal = Signal(str, dict)
    state_signal = Signal(str, str)
    completed_signal = Signal(str, dict)
    error_signal = Signal(str, str)

    def __init__(self, config: WorkerConfig, workspace: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._workspace = workspace
        self._cancel_requested = False
        self._pause_requested = False
        self._client: YtdlpClient | None = None

    @Slot()
    def run(self) -> None:
        self.state_signal.emit(self._config.task_id, WorkerState.RUNNING)

        if self._cancel_requested or self.isInterruptionRequested():
            if self._pause_requested:
                self._emit_final(self._config.task_id, WorkerState.PAUSED, False, "paused_by_user")
            else:
                self._emit_final(self._config.task_id, WorkerState.CANCELED, False, "preemptive_cancel")
            return

        try:
            self._client = YtdlpClient(
                workspace=self._workspace,
                ffmpeg_path=self._config.ffmpeg_path,
                archive_path=self._config.archive_path,
                retries=self._config.retries,
                continue_download=self._config.continue_download,
                use_ffmpeg_copy_merge=self._config.use_ffmpeg_copy_merge,
                cookies_from_browser=self._config.cookies_from_browser,
                impersonate=self._config.impersonate,
                progress_callback=self._on_progress,
            )

            if self._cancel_requested or self.isInterruptionRequested():
                if self._pause_requested:
                    self._emit_final(self._config.task_id, WorkerState.PAUSED, False, "paused_by_user")
                else:
                    self._emit_final(self._config.task_id, WorkerState.CANCELED, False, "canceled_by_user")
                return

            result: DownloadResult = self._client.download(
                self._config.url,
                output_dir=self._config.output_dir,
                format_mode=self._config.format_mode,
                extract_audio=self._config.extract_audio,
                audio_format=self._config.audio_format,
                extra=self._config.extra_ydl_opts,
            )

            if result.status == "canceled":
                if self._pause_requested:
                    self._emit_final(self._config.task_id, WorkerState.PAUSED, False, "paused_by_user")
                else:
                    self._emit_final(self._config.task_id, WorkerState.CANCELED, False, "canceled_by_user")
                return

            if result.success:
                self._emit_final(
                    self._config.task_id,
                    WorkerState.COMPLETED,
                    True,
                    "completed",
                    result.info,
                )
            else:
                self._emit_final(
                    self._config.task_id,
                    WorkerState.FAILED,
                    False,
                    str(result.info.get("reason") or "unknown"),
                    result.info,
                )
        except YtdlpDownloadCanceled:
            if self._pause_requested:
                self._emit_final(self._config.task_id, WorkerState.PAUSED, False, "paused_by_user")
            else:
                self._emit_final(self._config.task_id, WorkerState.CANCELED, False, "canceled_by_user")
        except YtdlpClientError as exc:
            self._emit_final(self._config.task_id, WorkerState.FAILED, False, str(exc))
        except Exception as exc:  # pragma: no cover
            self._emit_final(self._config.task_id, WorkerState.FAILED, False, str(exc))

    def _emit_final(
        self,
        task_id: str,
        state: str,
        success: bool,
        reason: str,
        info: Dict[str, Any] | None = None,
    ) -> None:
        payload_info = dict(info or {})
        payload_info.update({"task_id": task_id, "reason": reason, "url": self._config.url})
        self.state_signal.emit(task_id, state)
        self.completed_signal.emit(
            task_id,
            {
                "success": success,
                "status": state.lower(),
                "info": payload_info,
            },
        )

    @Slot()
    def request_pause(self) -> None:
        self._pause_requested = True
        self._cancel_requested = True
        self.requestInterruption()
        if self._client is not None:
            self._client.request_cancel()

    @Slot()
    def request_cancel(self) -> None:
        self._pause_requested = False
        self._cancel_requested = True
        self.requestInterruption()
        if self._client is not None:
            self._client.request_cancel()

    def _on_progress(self, data: Dict[str, Any]) -> None:
        if self._cancel_requested or self.isInterruptionRequested():
            return
        self.progress_signal.emit(self._config.task_id, data)

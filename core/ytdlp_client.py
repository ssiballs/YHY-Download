"""yt-dlp client and option builder."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict

from core.config import DEFAULT_VIDEO_FORMAT

try:
    import yt_dlp
except Exception as exc:  # pragma: no cover
    yt_dlp = None
    _YT_DLP_IMPORT_ERROR = exc

try:
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
except Exception:  # pragma: no cover
    FFmpegPostProcessor = None

try:
    from yt_dlp.networking.impersonate import ImpersonateTarget
except Exception:  # pragma: no cover
    ImpersonateTarget = None

logger = logging.getLogger(__name__)


def _resolve_ffmpeg_path(value: str | None) -> str | None:
    """Resolve ffmpeg from explicit path, directory, or PATH."""
    candidates: list[Path] = []

    if value:
        raw = str(value).strip()
        if raw:
            path = Path(raw).expanduser()
            if path.is_dir():
                candidates.extend([path / "ffmpeg.exe", path / "ffmpeg"])
            else:
                candidates.append(path)

            for probe in (raw, path.name):
                found = shutil.which(probe)
                if found:
                    candidates.append(Path(found))
    else:
        found = shutil.which("ffmpeg")
        if found:
            candidates.append(Path(found))

    for candidate in candidates:
        try:
            if candidate.exists():
                return str(candidate.resolve())
        except OSError:
            continue
    return None


def _impersonate_target_available(target: str | None) -> bool:
    """Return whether the local yt-dlp install can impersonate the given target."""
    if yt_dlp is None or not target:
        return False

    try:
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            return bool(ydl._impersonate_target_available(_normalize_impersonate_target(target)))
    except Exception:
        return False


def _normalize_impersonate_target(target: Any) -> Any:
    """Convert CLI-style impersonate values for yt-dlp's Python API."""
    if not target or ImpersonateTarget is None:
        return target
    if isinstance(target, str):
        return ImpersonateTarget.from_str(target.lower())
    if target is True:
        return ImpersonateTarget()
    return target


class YtdlpClientError(RuntimeError):
    """yt-dlp error."""


class YtdlpDownloadCanceled(YtdlpClientError):
    """Download canceled."""


@dataclass
class DownloadResult:
    """Result DTO."""

    success: bool
    status: str
    info: Dict[str, Any]


POWERPOINT_FALLBACK_VIDEO_FORMAT = (
    "best[ext=mp4][vcodec^=avc1][acodec^=mp4a]/"
    "best[ext=mp4]/"
    "best"
)
POWERPOINT_FFMPEG_ARGS = [
    "-c:v",
    "libx264",
    "-pix_fmt",
    "yuv420p",
    "-c:a",
    "aac",
    "-b:a",
    "192k",
    "-movflags",
    "+faststart",
]
INSTAGRAM_COOKIE_NAMES = {"sessionid", "csrftoken", "ds_user_id", "ig_did"}
AUTO_COOKIE_FILE_ENV = ("YHY_INSTAGRAM_COOKIES_FILE", "YHY_COOKIES_FILE")
AUTO_COOKIE_SEARCH_DIRS = ("Downloads", "Desktop", "Documents", "Videos")


def is_instagram_url(url: str) -> bool:
    """Return whether the URL points at Instagram."""
    lowered = str(url or "").lower()
    return "instagram.com/" in lowered or lowered.endswith("instagram.com")


def is_instagram_access_error(exc: Exception | str) -> bool:
    """Detect Instagram failures that can require a logged-in session."""
    text = str(exc or "").lower()
    return any(
        marker in text
        for marker in (
            "this content isn't available to everyone",
            "can't be seen by certain audiences",
            "login required",
            "login to view",
            "instagram sent an empty media response",
            "instagram api is not granting access",
            "please wait a few minutes before you try again",
            "checkpoint_required",
        )
    )


def instagram_cookie_names_from_file(path: Path) -> set[str]:
    """Read Netscape cookies.txt cookie names without exposing values."""
    names: set[str] = set()
    try:
        with path.open("r", encoding="utf-8-sig", errors="ignore") as source:
            for raw_line in source:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 7:
                    names.add(parts[5].strip())
    except OSError:
        return set()
    return {name for name in names if name}


def is_valid_instagram_cookie_file(path: Path) -> bool:
    """Return whether a cookies.txt file contains a usable Instagram session."""
    return path.is_file() and "sessionid" in instagram_cookie_names_from_file(path)


def _iter_auto_cookie_candidates() -> list[Path]:
    home = Path.home()
    candidates: list[Path] = []

    for env_name in AUTO_COOKIE_FILE_ENV:
        raw = str(os.environ.get(env_name) or "").strip()
        if raw:
            candidates.append(Path(raw).expanduser())

    search_roots = [home / name for name in AUTO_COOKIE_SEARCH_DIRS]
    candidates.extend(root / "cookies.txt" for root in search_roots)

    for root in search_roots:
        if not root.is_dir():
            continue
        try:
            for candidate in root.rglob("cookies.txt"):
                candidates.append(candidate)
                if len(candidates) >= 128:
                    break
        except OSError:
            continue

    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            normalized = str(candidate.expanduser().resolve())
        except OSError:
            normalized = str(candidate.expanduser())
        if normalized in seen:
            continue
        seen.add(normalized)
        unique.append(Path(normalized))
    return unique


def auto_instagram_cookie_file() -> str | None:
    """Find the newest usable Instagram cookies.txt from common user folders."""
    usable: list[tuple[float, str]] = []
    for candidate in _iter_auto_cookie_candidates():
        try:
            if not is_valid_instagram_cookie_file(candidate):
                continue
            usable.append((candidate.stat().st_mtime, str(candidate.resolve())))
        except OSError:
            continue
    if not usable:
        return None
    usable.sort(reverse=True)
    return usable[0][1]


def create_temp_instagram_cookie_file(source: str | Path, temp_root: str | Path | None = None) -> str:
    """Copy a source cookies.txt to an app-owned temporary file."""
    source_path = Path(source).expanduser()
    if not is_valid_instagram_cookie_file(source_path):
        raise YtdlpClientError("No usable Instagram sessionid was found in cookies.txt.")

    root = Path(temp_root).expanduser() if temp_root else Path(tempfile.gettempdir()) / "yhy-download-cookies"
    root.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="instagram-cookies-", suffix=".txt", dir=str(root))
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        shutil.copyfile(source_path, temp_path)
    except Exception:
        delete_temp_instagram_cookie_file(temp_path)
        raise
    return str(temp_path.resolve())


def delete_temp_instagram_cookie_file(path: str | Path | None) -> None:
    """Delete an app-created temporary cookies.txt copy."""
    if not path:
        return
    try:
        Path(path).expanduser().unlink(missing_ok=True)
    except OSError:
        logger.warning("Failed to delete temporary cookies file: %s", path)


class PowerPointRecodePostProcessor(FFmpegPostProcessor if FFmpegPostProcessor is not None else object):
    """Ensure the final video can be inserted into PowerPoint without extra codecs."""

    def _is_powerpoint_compatible(self, filepath: str) -> bool:
        if Path(filepath).suffix.lower() != ".mp4":
            return False

        try:
            metadata = self.get_metadata_object(filepath)
        except Exception:
            return False

        streams = metadata.get("streams")
        if not isinstance(streams, list):
            return False

        video_stream = next(
            (stream for stream in streams if isinstance(stream, dict) and stream.get("codec_type") == "video"),
            None,
        )
        if not isinstance(video_stream, dict):
            return False

        video_codec = str(video_stream.get("codec_name") or "").lower()
        pixel_format = str(video_stream.get("pix_fmt") or "").lower()
        if video_codec != "h264" or pixel_format != "yuv420p":
            return False

        audio_stream = next(
            (stream for stream in streams if isinstance(stream, dict) and stream.get("codec_type") == "audio"),
            None,
        )
        if audio_stream is None:
            return True
        if not isinstance(audio_stream, dict):
            return False
        return str(audio_stream.get("codec_name") or "").lower() == "aac"

    def run(self, info: Dict[str, Any]) -> tuple[list[str], Dict[str, Any]]:
        filepath = str(info.get("filepath") or "")
        if not filepath or not Path(filepath).exists():
            return [], info

        if self._is_powerpoint_compatible(filepath):
            self.to_screen(f'Already PowerPoint-compatible: "{filepath}"')
            info["ext"] = "mp4"
            return [], info

        source = Path(filepath)
        final_path = source.with_suffix(".mp4")
        temp_path = final_path.with_name(f"{final_path.stem}.ppt-temp{final_path.suffix}")
        if temp_path.exists():
            temp_path.unlink()

        self.to_screen(f'Converting to PowerPoint-compatible H.264/AAC MP4: "{final_path}"')
        self.run_ffmpeg(str(source), str(temp_path), POWERPOINT_FFMPEG_ARGS)
        os.replace(temp_path, final_path)

        info["filepath"] = str(final_path)
        info["format"] = info["ext"] = "mp4"
        return ([] if source == final_path else [str(source)]), info


def _to_float(value: Any, default: float | None = 0.0) -> float | None:
    """Convert value to float safely."""
    try:
        if value is None:
            return default
        val = str(value).lower()
        if val in {"inf", "infinity", "-inf", "-infinity", "nan"}:
            return default
        return float(value)
    except Exception:
        return default


class YtdlpClient:
    """Download executor for a single task."""

    def __init__(
        self,
        *,
        workspace: str,
        ffmpeg_path: str | None = None,
        archive_path: str | None = None,
        retries: int = 8,
        continue_download: bool = True,
        use_ffmpeg_copy_merge: bool = True,
        cookies_from_browser: tuple[str, ...] | list[str] | None = None,
        impersonate: str | None = None,
        base_opts: Dict[str, Any] | None = None,
        progress_callback: Callable[[Dict[str, Any]], None] | None = None,
    ) -> None:
        if yt_dlp is None:
            raise YtdlpClientError(f"yt-dlp import failed: {_YT_DLP_IMPORT_ERROR}")

        self.workspace = Path(workspace).expanduser()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.temp_dir = self.workspace / "temp"
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.ffmpeg_path = ffmpeg_path
        self.archive_path = str(Path(archive_path).expanduser()) if archive_path else None
        self.retries = max(0, int(retries))
        self.continue_download = continue_download
        self.use_ffmpeg_copy_merge = use_ffmpeg_copy_merge
        self.cookies_from_browser = cookies_from_browser
        self.impersonate = impersonate
        self.base_opts = dict(base_opts or {})
        self._progress_callback = progress_callback
        self._cancel_requested = False
        self._lock = threading.RLock()
        self._progress_files: Dict[str, float] = {}
        self._progress_file_order: list[str] = []
        self._expected_progress_units = 1
        self._last_progress_emit_at = -1_000_000_000.0
        self._completed_files: set[str] = set()

        resolved_ffmpeg = _resolve_ffmpeg_path(self.ffmpeg_path)
        if self.ffmpeg_path and not resolved_ffmpeg:
            logger.warning("Configured ffmpeg path is missing: %s", self.ffmpeg_path)
        self.ffmpeg_path = resolved_ffmpeg

    def _remember_completed_file(self, filepath: str | None) -> None:
        raw = str(filepath or "").strip()
        if not raw:
            return
        try:
            path = Path(raw).expanduser().resolve()
        except OSError:
            path = Path(raw).expanduser()
        self._completed_files.add(str(path))

    def _completed_existing_files(self) -> list[str]:
        files: list[str] = []
        seen: set[str] = set()
        for value in self._completed_files:
            path = Path(value).expanduser()
            if not path.exists():
                continue
            try:
                normalized = str(path.resolve())
            except OSError:
                normalized = str(path)
            if normalized in seen:
                continue
            seen.add(normalized)
            files.append(normalized)
        files.sort()
        return files

    def _post_hook(self, filepath: str) -> None:
        self._remember_completed_file(filepath)

    def _emit_postprocessor_progress(self, status: str, info: Dict[str, Any]) -> None:
        if self._progress_callback is None:
            return

        self._remember_completed_file(str(info.get("filepath") or info.get("filename") or ""))

        self._progress_callback(
            {
                "status": status,
                "percent": 100.0,
                "speed": None,
                "eta": None,
                "downloaded_bytes": 0,
                "total_bytes": 0,
                "elapsed": 0.0,
                "filename": str(info.get("filepath") or info.get("filename") or ""),
                "progress_updated_at": time.time(),
            }
        )

    def _postprocessor_hook(self, payload: Dict[str, Any]) -> None:
        status = str(payload.get("status") or "")
        info = payload.get("info_dict")
        if not isinstance(info, dict):
            info = {}
        if status == "started":
            self._emit_postprocessor_progress("postprocessing", info)
        elif status == "finished":
            self._emit_postprocessor_progress("postprocessed", info)

    def _is_audio_only_format(self, format_mode: str) -> bool:
        fm = (format_mode or "").lower()
        if "+" in fm or "bestvideo" in fm or ("video" in fm and "novideo" not in fm):
            return False
        return (
            "bestaudio" in fm
            or "audio" in fm
            and "novideo" in fm
        ) or fm.startswith("ba")

    def _audio_only_format(self, format_mode: str) -> str:
        if self._is_audio_only_format(format_mode):
            return format_mode
        return "bestaudio/best"

    def _append_postprocessor(self, options: Dict[str, Any], postprocessor: Dict[str, Any]) -> None:
        current = options.get("postprocessors")
        if isinstance(current, list):
            postprocessors = list(current)
        else:
            postprocessors = []
        postprocessors.append(postprocessor)
        options["postprocessors"] = postprocessors

    def _append_postprocessor_args(
        self,
        options: Dict[str, Any],
        keys: tuple[str, ...],
        args: list[str],
    ) -> None:
        current = options.get("postprocessor_args")
        if isinstance(current, dict):
            postprocessor_args: Dict[str, list[str]] = {
                str(key).lower(): list(value) if isinstance(value, (list, tuple)) else [str(value)]
                for key, value in current.items()
            }
        elif isinstance(current, (list, tuple)):
            postprocessor_args = {"default": list(str(value) for value in current)}
        else:
            postprocessor_args = {}

        for key in keys:
            normalized_key = key.lower()
            postprocessor_args[normalized_key] = [
                *postprocessor_args.get(normalized_key, []),
                *args,
            ]

        options["postprocessor_args"] = postprocessor_args

    def _apply_powerpoint_video_postprocessing(self, options: Dict[str, Any]) -> None:
        self._append_postprocessor(
            options,
            {
                "key": "FFmpegVideoConvertor",
                "preferedformat": "mp4",
            },
        )
        self._append_postprocessor_args(
            options,
            ("videoconvertor+ffmpeg_o", "merger+ffmpeg_o"),
            POWERPOINT_FFMPEG_ARGS,
        )

    def _download_archive_path(
        self,
        archive: Path,
        *,
        format_mode: str,
        extract_audio: bool,
        audio_format: str,
    ) -> Path:
        if not extract_audio:
            return archive

        suffix = archive.suffix or ".txt"
        audio_ext = "".join(ch for ch in str(audio_format or "audio").lower() if ch.isalnum()) or "audio"
        scope = f"audio|{audio_ext}|{format_mode or ''}".lower()
        digest = hashlib.sha1(scope.encode("utf-8", errors="ignore")).hexdigest()[:12]
        return archive.with_name(f"{archive.stem}.audio-{audio_ext}-{digest}{suffix}")

    def request_cancel(self) -> None:
        """Cancel current download."""
        self._cancel_requested = True

    def _initial_progress_units(self, *, format_mode: str, extract_audio: bool) -> int:
        if not extract_audio and "+" in str(format_mode or ""):
            return 2
        return 1

    def _requested_format_count(self, payload: Dict[str, Any]) -> int | None:
        info = payload.get("info_dict")
        if not isinstance(info, dict):
            return None
        requested_formats = info.get("requested_formats")
        if isinstance(requested_formats, list) and requested_formats:
            return len(requested_formats)
        return None

    def _overall_percent(self, payload: Dict[str, Any], file_percent: float) -> float:
        requested_count = self._requested_format_count(payload)
        if requested_count is not None:
            self._expected_progress_units = max(1, requested_count)

        filename = str(payload.get("filename") or payload.get("tmpfilename") or "__download__")
        if filename not in self._progress_files:
            self._progress_file_order.append(filename)

        current_percent = 100.0 if str(payload.get("status") or "") == "finished" else file_percent
        previous_percent = self._progress_files.get(filename, 0.0)
        self._progress_files[filename] = max(previous_percent, current_percent)

        total_units = max(self._expected_progress_units, len(self._progress_file_order), 1)
        known_total = sum(max(0.0, min(100.0, value)) for value in self._progress_files.values())
        return max(0.0, min(100.0, known_total / total_units))

    def _normalize_progress(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize yt-dlp hook payload to UI shape."""
        downloaded = int(_to_float(payload.get("downloaded_bytes"), 0) or 0)
        total = int(_to_float(payload.get("total_bytes") or payload.get("total_bytes_estimate"), 0) or 0)
        percent = 0.0
        if total > 0:
            percent = (downloaded / total) * 100.0

        status = str(payload.get("status") or "")
        percent = self._overall_percent(payload, max(0.0, min(100.0, percent)))
        eta = payload.get("eta")
        if eta in (None, float("inf"), float("-inf")):
            eta = None

        filename = str(payload.get("filename") or "")
        if status == "finished":
            self._remember_completed_file(filename)

        return {
            "status": status,
            "percent": round(percent, 2),
            "speed": _to_float(payload.get("speed"), None),
            "eta": None if eta is None else int(_to_float(eta, -1) or -1),
            "downloaded_bytes": downloaded,
            "total_bytes": total,
            "elapsed": _to_float(payload.get("elapsed"), 0.0) or 0.0,
            "filename": filename,
            "progress_updated_at": time.time(),
        }

    def _progress_hook(self, payload: Dict[str, Any]) -> None:
        """yt-dlp progress hook callback."""
        if self._cancel_requested:
            raise YtdlpDownloadCanceled("User canceled")
        if self._progress_callback is None:
            return

        with self._lock:
            progress = self._normalize_progress(payload)
            now = time.monotonic()
            if str(progress.get("status") or "") != "finished" and now - self._last_progress_emit_at < 0.5:
                return
            self._last_progress_emit_at = now
            self._progress_callback(progress)

    def _build_options(
        self,
        *,
        output_dir: str,
        format_mode: str,
        extract_audio: bool,
        audio_format: str,
        extra: Dict[str, Any] | None,
    ) -> Dict[str, Any]:
        """Build yt-dlp options with resilience and legal session reuse."""
        out_dir = Path(output_dir).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        options: Dict[str, Any] = {
            "paths": {
                "home": str(out_dir),
                "temp": str(self.temp_dir),
            },
            "outtmpl": "%(title).200B.%(ext)s",
            "format": format_mode,
            "progress_hooks": [self._progress_hook],
            "restrictfilenames": False,
            "windowsfilenames": True,
            "continuedl": bool(self.continue_download),
            "retries": self.retries,
            "fragment_retries": self.retries,
            "file_access_retries": self.retries,
            "retry_sleep": 2,
            "sleep_interval": 1,
            "max_sleep_interval": 8,
            "ignoreerrors": False,
            "noprogress": True,
            "quiet": True,
            "noplaylist": True,
        }

        if self.ffmpeg_path:
            options["ffmpeg_location"] = self.ffmpeg_path
        elif not extract_audio and "+" in str(format_mode):
            logger.warning("ffmpeg missing: fallback to single-file PowerPoint-compatible video format")
            options["format"] = POWERPOINT_FALLBACK_VIDEO_FORMAT
        if self.cookies_from_browser:
            options["cookiesfrombrowser"] = list(self.cookies_from_browser)
        if self.impersonate:
            options["impersonate"] = self.impersonate

        if extract_audio:
            options["format"] = self._audio_only_format(format_mode)
            if not self.ffmpeg_path:
                # ffmpeg 없이 MP3 직접 추출은 불가능하므로 원본 오디오 스트림을 그대로 저장한다.
                logger.warning("ffmpeg missing: fallback to raw audio download")
            else:
                options["postprocessors"] = [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": audio_format,
                        "preferredquality": "0",
                    }
                ]
        else:
            if self.use_ffmpeg_copy_merge:
                options["merge_output_format"] = "mp4"

        if extra:
            extra_options = dict(extra)
            if extra_options.get("cookiefile"):
                options.pop("cookiesfrombrowser", None)
            options.update(extra_options)

        post_hooks = options.get("post_hooks")
        options["post_hooks"] = [
            *(post_hooks if isinstance(post_hooks, (list, tuple)) else []),
            self._post_hook,
        ]

        if self.archive_path:
            archive = self._download_archive_path(
                Path(self.archive_path).expanduser(),
                format_mode=str(options.get("format") or format_mode),
                extract_audio=extract_audio,
                audio_format=audio_format,
            )
            archive.parent.mkdir(parents=True, exist_ok=True)
            options["download_archive"] = str(archive)

        if not extract_audio and self.ffmpeg_path:
            self._apply_powerpoint_video_postprocessing(options)
            hooks = options.get("postprocessor_hooks")
            options["postprocessor_hooks"] = [
                *(hooks if isinstance(hooks, (list, tuple)) else []),
                self._postprocessor_hook,
            ]
            options["__yhy_powerpoint_recode"] = True

        merged = dict(self.base_opts)
        merged.update(options)
        return self._sanitize_download_options(merged)

    def _sanitize_download_options(self, options: Dict[str, Any]) -> Dict[str, Any]:
        """Keep probe-only flags out of actual downloads."""
        sanitized = dict(options)
        sanitized["skip_download"] = False
        sanitized["simulate"] = False
        sanitized["extract_flat"] = False
        sanitized["ignoreerrors"] = False
        if sanitized.get("impersonate"):
            sanitized["impersonate"] = _normalize_impersonate_target(sanitized["impersonate"])
        return sanitized

    def _download_with_options(self, url: str, ydl_opts: Dict[str, Any]) -> None:
        """Execute a single yt-dlp download attempt."""
        force_powerpoint_recode = bool(ydl_opts.pop("__yhy_powerpoint_recode", False))
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            if force_powerpoint_recode and FFmpegPostProcessor is not None:
                ydl.add_post_processor(PowerPointRecodePostProcessor(ydl), when="post_process")
            ydl.download([url])

    def _should_retry_with_fresh_request(self, exc: Exception) -> bool:
        """Detect failures that are commonly fixed by restarting without resume state."""
        text = str(exc).lower()
        return (
            "403" in text
            or "forbidden" in text
            or "unable to download video data" in text
        )

    def _should_retry_with_safe_selector(self, exc: Exception) -> bool:
        """Detect failures caused by overly specific format selectors."""
        text = str(exc).lower()
        return (
            "requested format is not available" in text
            or "the downloaded file is empty" in text
        )

    def _has_cookie_options(self, extra: Dict[str, Any] | None) -> bool:
        extra_opts = dict(extra or {})
        return bool(
            self.cookies_from_browser
            or extra_opts.get("cookiefile")
            or extra_opts.get("cookiesfrombrowser")
        )

    def _should_retry_with_auto_instagram_cookies(
        self,
        url: str,
        exc: Exception,
        extra: Dict[str, Any] | None,
    ) -> bool:
        if self._cancel_requested or not is_instagram_url(url):
            return False
        if self._has_cookie_options(extra):
            return False
        return is_instagram_access_error(exc)

    def _build_auto_instagram_cookie_retry_extra(
        self,
        extra: Dict[str, Any] | None,
    ) -> tuple[Dict[str, Any] | None, str | None, str | None]:
        source_file = auto_instagram_cookie_file()
        if not source_file:
            return None, None, None
        temp_file = create_temp_instagram_cookie_file(source_file, self.temp_dir / "cookies")
        retry_extra = dict(extra or {})
        retry_extra["cookiefile"] = temp_file
        retry_extra.setdefault("sleep_interval_requests", 2)
        return retry_extra, source_file, temp_file

    def _safe_selector(self, *, extract_audio: bool) -> str:
        if extract_audio:
            return "bestaudio/best"
        return POWERPOINT_FALLBACK_VIDEO_FORMAT

    def _build_fresh_retry_extra(self, extra: Dict[str, Any] | None) -> Dict[str, Any]:
        """Disable resume state and broaden the client profile for a second attempt."""
        retry_extra = dict(extra or {})
        retry_extra["continuedl"] = False
        retry_extra["nopart"] = True
        if "impersonate" not in retry_extra and _impersonate_target_available("chrome"):
            retry_extra["impersonate"] = "chrome"

        extractor_args = dict(retry_extra.get("extractor_args") or {})
        youtube_args = dict(extractor_args.get("youtube") or {})
        youtube_args.setdefault("player_client", ["android", "web"])
        extractor_args["youtube"] = youtube_args
        retry_extra["extractor_args"] = extractor_args
        return retry_extra

    def download(
        self,
        url: str,
        *,
        output_dir: str,
        format_mode: str = DEFAULT_VIDEO_FORMAT,
        extract_audio: bool = False,
        audio_format: str = "mp3",
        extra: Dict[str, Any] | None = None,
    ) -> DownloadResult:
        """Run download and return result."""
        if not url:
            raise YtdlpClientError("URL is required.")

        self._cancel_requested = False
        self._lock = threading.RLock()
        self._progress_files = {}
        self._progress_file_order = []
        self._completed_files = set()
        self._expected_progress_units = self._initial_progress_units(
            format_mode=format_mode,
            extract_audio=extract_audio,
        )
        self._last_progress_emit_at = -1_000_000_000.0
        active_extra = dict(extra or {})
        ydl_opts = self._build_options(
            output_dir=output_dir,
            format_mode=format_mode,
            extract_audio=extract_audio,
            audio_format=audio_format,
            extra=active_extra,
        )

        try:
            self._download_with_options(url, ydl_opts)
            completed_files = self._completed_existing_files()
            if not completed_files:
                return DownloadResult(
                    success=False,
                    status="failed",
                    info={
                        "url": url,
                        "output_dir": output_dir,
                        "format_mode": format_mode,
                        "extract_audio": extract_audio,
                        "audio_format": audio_format,
                        "reason": "download_finished_without_output_file",
                    },
                )
            return DownloadResult(
                success=True,
                status="completed",
                info={
                    "url": url,
                    "output_dir": output_dir,
                    "format_mode": format_mode,
                    "extract_audio": extract_audio,
                    "audio_format": audio_format,
                    "files": completed_files,
                },
            )
        except YtdlpDownloadCanceled:
            logger.info("Download canceled by user: %s", url)
            return DownloadResult(
                success=False,
                status="canceled",
                info={"url": url, "output_dir": output_dir, "reason": "canceled_by_user"},
            )
        except Exception as exc:  # pragma: no cover
            auto_cookie_source: str | None = None
            auto_cookie_temp: str | None = None

            def finish_with_cookie_cleanup(result: DownloadResult) -> DownloadResult:
                delete_temp_instagram_cookie_file(auto_cookie_temp)
                return result

            if self._should_retry_with_auto_instagram_cookies(url, exc, active_extra):
                cookie_retry_extra, auto_cookie_source, auto_cookie_temp = self._build_auto_instagram_cookie_retry_extra(active_extra)
                if cookie_retry_extra:
                    logger.warning("Auto Instagram cookie retry after access failure for %s: %s", url, exc)
                    active_extra = cookie_retry_extra
                    cookie_retry_opts = self._build_options(
                        output_dir=output_dir,
                        format_mode=format_mode,
                        extract_audio=extract_audio,
                        audio_format=audio_format,
                        extra=active_extra,
                    )
                    try:
                        self._download_with_options(url, cookie_retry_opts)
                        completed_files = self._completed_existing_files()
                        if not completed_files:
                            return finish_with_cookie_cleanup(
                                DownloadResult(
                                    success=False,
                                    status="failed",
                                    info={
                                        "url": url,
                                        "output_dir": output_dir,
                                        "format_mode": format_mode,
                                        "extract_audio": extract_audio,
                                        "audio_format": audio_format,
                                        "fallback_retry": True,
                                        "auto_cookie_retry": True,
                                        "auto_cookie_source": auto_cookie_source,
                                        "auto_cookie_temp_deleted": bool(auto_cookie_temp),
                                        "reason": "download_finished_without_output_file",
                                    },
                                )
                            )
                        return finish_with_cookie_cleanup(
                            DownloadResult(
                                success=True,
                                status="completed",
                                info={
                                    "url": url,
                                    "output_dir": output_dir,
                                    "format_mode": format_mode,
                                    "extract_audio": extract_audio,
                                    "audio_format": audio_format,
                                    "fallback_retry": True,
                                    "auto_cookie_retry": True,
                                    "auto_cookie_source": auto_cookie_source,
                                    "auto_cookie_temp_deleted": bool(auto_cookie_temp),
                                    "files": completed_files,
                                },
                            )
                        )
                    except Exception as cookie_retry_exc:
                        exc = cookie_retry_exc

            if not self._cancel_requested and self._should_retry_with_fresh_request(exc):
                logger.warning("Fresh retry after download failure for %s: %s", url, exc)
                active_extra = self._build_fresh_retry_extra(active_extra)
                retry_opts = self._build_options(
                    output_dir=output_dir,
                    format_mode=format_mode,
                    extract_audio=extract_audio,
                    audio_format=audio_format,
                    extra=active_extra,
                )
                try:
                    self._download_with_options(url, retry_opts)
                    completed_files = self._completed_existing_files()
                    if not completed_files:
                        return finish_with_cookie_cleanup(
                            DownloadResult(
                                success=False,
                                status="failed",
                                info={
                                    "url": url,
                                    "output_dir": output_dir,
                                    "format_mode": format_mode,
                                    "extract_audio": extract_audio,
                                    "audio_format": audio_format,
                                    "fallback_retry": True,
                                    "auto_cookie_retry": bool(auto_cookie_source),
                                    "auto_cookie_source": auto_cookie_source,
                                    "auto_cookie_temp_deleted": bool(auto_cookie_temp),
                                    "reason": "download_finished_without_output_file",
                                },
                            )
                        )
                    return finish_with_cookie_cleanup(
                        DownloadResult(
                            success=True,
                            status="completed",
                            info={
                                "url": url,
                                "output_dir": output_dir,
                                "format_mode": format_mode,
                                "extract_audio": extract_audio,
                                "audio_format": audio_format,
                                "fallback_retry": True,
                                "auto_cookie_retry": bool(auto_cookie_source),
                                "auto_cookie_source": auto_cookie_source,
                                "auto_cookie_temp_deleted": bool(auto_cookie_temp),
                                "files": completed_files,
                            },
                        )
                    )
                except Exception as retry_exc:
                    exc = retry_exc

            if not self._cancel_requested and self._should_retry_with_safe_selector(exc):
                safe_format_mode = self._safe_selector(extract_audio=extract_audio)
                if safe_format_mode != format_mode:
                    logger.warning(
                        "Safe-selector retry after format-specific failure for %s: %s -> %s",
                        url,
                        format_mode,
                        safe_format_mode,
                    )
                    safe_opts = self._build_options(
                        output_dir=output_dir,
                        format_mode=safe_format_mode,
                        extract_audio=extract_audio,
                        audio_format=audio_format,
                        extra=active_extra,
                    )
                    try:
                        self._download_with_options(url, safe_opts)
                        completed_files = self._completed_existing_files()
                        if not completed_files:
                            return finish_with_cookie_cleanup(
                                DownloadResult(
                                    success=False,
                                    status="failed",
                                    info={
                                        "url": url,
                                        "output_dir": output_dir,
                                        "format_mode": safe_format_mode,
                                        "extract_audio": extract_audio,
                                        "audio_format": audio_format,
                                        "fallback_retry": True,
                                        "fallback_from": format_mode,
                                        "auto_cookie_retry": bool(auto_cookie_source),
                                        "auto_cookie_source": auto_cookie_source,
                                        "auto_cookie_temp_deleted": bool(auto_cookie_temp),
                                        "reason": "download_finished_without_output_file",
                                    },
                                )
                            )
                        return finish_with_cookie_cleanup(
                            DownloadResult(
                                success=True,
                                status="completed",
                                info={
                                    "url": url,
                                    "output_dir": output_dir,
                                    "format_mode": safe_format_mode,
                                    "extract_audio": extract_audio,
                                    "audio_format": audio_format,
                                    "fallback_retry": True,
                                    "fallback_from": format_mode,
                                    "auto_cookie_retry": bool(auto_cookie_source),
                                    "auto_cookie_source": auto_cookie_source,
                                    "auto_cookie_temp_deleted": bool(auto_cookie_temp),
                                    "files": completed_files,
                                },
                            )
                        )
                    except Exception as safe_retry_exc:
                        exc = safe_retry_exc
            logger.exception("Download failed: %s", url)
            return finish_with_cookie_cleanup(
                DownloadResult(
                    success=False,
                    status="failed",
                    info={"url": url, "output_dir": output_dir, "reason": str(exc)},
                )
            )

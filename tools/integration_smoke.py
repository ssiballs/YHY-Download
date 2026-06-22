"""Manual integration smoke command for real yt-dlp URLs.

Default mode probes formats only. Pass --download to exercise the real download
path, archive marker write, and duplicate-skip behavior.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.config import AppConfig
from core.resume_policy import ResumePolicy
from core.ytdlp_client import DownloadResult, YtdlpClient
from gui.workers import _pick_audio_formats, _pick_best_video_formats

try:
    import yt_dlp
except Exception as exc:  # pragma: no cover
    yt_dlp = None
    _YT_DLP_IMPORT_ERROR = exc


COOKIE_BROWSERS = {"chrome", "edge", "firefox"}


def cookies_from_browser(value: str | None) -> tuple[str, ...] | None:
    browser = str(value or "none").strip().lower()
    if browser in {"", "none", "off", "false"}:
        return None
    if browser not in COOKIE_BROWSERS:
        raise ValueError(f"Unsupported browser: {value}")
    return (browser,)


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


def build_config(args: argparse.Namespace) -> AppConfig:
    workspace = Path(
        args.workspace
        or Path(tempfile.gettempdir()) / "yhy-download-smoke"
    ).expanduser()
    output_dir = Path(args.output_dir or workspace / "downloads").expanduser()

    config = AppConfig(
        workspace=str(workspace),
        default_output_dir=str(output_dir),
    )
    config.resolve_paths()
    return config


def probe_formats(
    *,
    url: str,
    cookies: tuple[str, ...] | None,
) -> dict[str, Any]:
    if yt_dlp is None:
        raise RuntimeError(f"yt-dlp import failed: {_YT_DLP_IMPORT_ERROR}")

    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "noprogress": True,
        "skip_download": True,
        "extract_flat": False,
        "socket_timeout": 10,
        "extractor_retries": 1,
    }
    if cookies:
        ydl_opts["cookiesfrombrowser"] = list(cookies)

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not isinstance(info, dict):
        raise RuntimeError("yt-dlp returned an empty metadata result")

    raw_formats = info.get("formats")
    if not isinstance(raw_formats, list):
        raw_formats = []

    return {
        "title": str(info.get("title") or ""),
        "id": str(info.get("id") or ""),
        "extractor": str(info.get("extractor") or ""),
        "webpage_url": str(info.get("webpage_url") or url),
        "video": _pick_best_video_formats(raw_formats)[:12],
        "audio": _pick_audio_formats(raw_formats)[:12],
    }


def choose_format(
    *,
    probed: dict[str, Any],
    preset: str,
    explicit_format: str | None,
    default_video_format: str,
) -> str:
    if explicit_format:
        return explicit_format

    key = "audio" if preset == "audio" else "video"
    fallback = "bestaudio/best" if key == "audio" else default_video_format

    items = probed.get(key)
    if isinstance(items, list) and items:
        first = items[0]
        if isinstance(first, dict) and first.get("format_expr"):
            return str(first["format_expr"])
    return fallback


class ProgressPrinter:
    def __init__(self, interval_seconds: float = 2.0) -> None:
        self.interval_seconds = interval_seconds
        self._last_printed_at = 0.0

    def __call__(self, payload: dict[str, Any]) -> None:
        now = time.time()
        status = str(payload.get("status") or "")
        if status != "finished" and now - self._last_printed_at < self.interval_seconds:
            return

        self._last_printed_at = now
        percent = float(payload.get("percent") or 0.0)
        speed = payload.get("speed")
        eta = payload.get("eta")
        speed_text = "-" if speed is None else f"{float(speed) / 1024 / 1024:.2f} MB/s"
        eta_text = "-" if eta is None else f"{int(eta)}s"
        print(f"[download] {status or 'progress'} {percent:.1f}% {speed_text} eta={eta_text}")


def run_download(
    *,
    args: argparse.Namespace,
    config: AppConfig,
    probed: dict[str, Any],
    cookies: tuple[str, ...] | None,
) -> dict[str, Any]:
    extract_audio = args.preset == "audio"
    format_mode = choose_format(
        probed=probed,
        preset=args.preset,
        explicit_format=args.format,
        default_video_format=config.policy.default_format,
    )
    archive_path = config.archive.path(config.workspace)
    resume_policy = ResumePolicy(
        archive_path=archive_path,
        temp_root=str(Path(config.workspace) / "temp"),
    )
    marker_key = build_download_key(
        url=args.url,
        format_mode=format_mode,
        extract_audio=extract_audio,
        audio_format=args.audio_format,
    )

    if not args.force and resume_policy.is_downloaded(marker_key):
        return {
            "status": "skipped",
            "reason": "already_marked_completed",
            "format_mode": format_mode,
            "archive_path": archive_path,
        }

    client = YtdlpClient(
        workspace=config.workspace,
        ffmpeg_path=config.ffmpeg_path,
        archive_path=None,
        retries=args.retries,
        continue_download=True,
        use_ffmpeg_copy_merge=True,
        cookies_from_browser=cookies,
        progress_callback=ProgressPrinter(),
    )
    result: DownloadResult = client.download(
        args.url,
        output_dir=config.default_output_dir,
        format_mode=format_mode,
        extract_audio=extract_audio,
        audio_format=args.audio_format,
    )

    if result.success:
        resume_policy.touch_archive(marker_key)

    return {
        "status": result.status,
        "success": result.success,
        "format_mode": format_mode,
        "archive_path": archive_path,
        "marker_recorded": resume_policy.is_downloaded(marker_key),
        "info": result.info,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Probe and optionally download a real URL.")
    parser.add_argument("url", help="URL to probe or download")
    parser.add_argument("--preset", choices=["video", "audio"], default="video")
    parser.add_argument("--download", action="store_true", help="Run a real download after probing")
    parser.add_argument("--force", action="store_true", help="Ignore smoke marker and bypass yt-dlp archive")
    parser.add_argument("--format", help="Override yt-dlp format selector")
    parser.add_argument("--audio-format", default="mp3")
    parser.add_argument("--workspace", help="Smoke workspace directory")
    parser.add_argument("--output-dir", help="Download output directory")
    parser.add_argument("--cookies-browser", choices=["none", "chrome", "edge", "firefox"], default="none")
    parser.add_argument("--retries", type=int, default=2)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cookies = cookies_from_browser(args.cookies_browser)
    config = build_config(args)

    summary: dict[str, Any] = {
        "url": args.url,
        "workspace": config.workspace,
        "output_dir": config.default_output_dir,
        "ffmpeg_path": config.ffmpeg_path,
        "cookies_from_browser": cookies,
    }

    try:
        probed = probe_formats(url=args.url, cookies=cookies)
        summary["probe"] = {
            "title": probed["title"],
            "id": probed["id"],
            "extractor": probed["extractor"],
            "video_count": len(probed["video"]),
            "audio_count": len(probed["audio"]),
            "first_video": probed["video"][0] if probed["video"] else None,
            "first_audio": probed["audio"][0] if probed["audio"] else None,
        }

        if args.download:
            summary["download"] = run_download(
                args=args,
                config=config,
                probed=probed,
                cookies=cookies,
            )
    except Exception as exc:
        summary["error"] = str(exc)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 1

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

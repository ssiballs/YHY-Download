from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.config import DEFAULT_VIDEO_FORMAT
from core.ytdlp_client import (
    POWERPOINT_FALLBACK_VIDEO_FORMAT,
    POWERPOINT_FFMPEG_ARGS,
    YtdlpClient,
    auto_instagram_cookie_file,
)


class YtdlpOptionTests(unittest.TestCase):
    def test_archive_and_temp_paths_are_used_for_downloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            downloads = root / "downloads"
            archive = workspace / "download_archive.txt"
            ffmpeg = root / "ffmpeg.exe"
            ffmpeg.touch()

            client = YtdlpClient(
                workspace=str(workspace),
                ffmpeg_path=str(ffmpeg),
                archive_path=str(archive),
            )
            opts = client._build_options(
                output_dir=str(downloads),
                format_mode=DEFAULT_VIDEO_FORMAT,
                extract_audio=False,
                audio_format="mp3",
                extra={},
            )

            self.assertEqual(opts["download_archive"], str(archive))
            self.assertEqual(opts["paths"]["home"], str(downloads.resolve()))
            self.assertEqual(opts["paths"]["temp"], str((workspace / "temp")))
            self.assertEqual(opts["outtmpl"], "%(title).200B.%(ext)s")
            self.assertFalse(opts["restrictfilenames"])
            self.assertTrue(opts["windowsfilenames"])
            self.assertTrue(opts["noplaylist"])
            self.assertFalse(opts["skip_download"])
            self.assertFalse(opts["simulate"])

    def test_missing_ffmpeg_falls_back_to_single_file_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("core.ytdlp_client._resolve_ffmpeg_path", return_value=None):
                client = YtdlpClient(workspace=str(root / "workspace"), ffmpeg_path=None)

                opts = client._build_options(
                    output_dir=str(root / "downloads"),
                    format_mode=DEFAULT_VIDEO_FORMAT,
                    extract_audio=False,
                    audio_format="mp3",
                    extra={},
                )

            self.assertEqual(opts["format"], POWERPOINT_FALLBACK_VIDEO_FORMAT)
            self.assertNotIn("postprocessors", opts)

    def test_cookie_file_overrides_browser_cookie_option(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cookies_file = root / "cookies.txt"
            cookies_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
            client = YtdlpClient(
                workspace=str(root / "workspace"),
                cookies_from_browser=("chrome",),
            )

            opts = client._build_options(
                output_dir=str(root / "downloads"),
                format_mode=DEFAULT_VIDEO_FORMAT,
                extract_audio=False,
                audio_format="mp3",
                extra={"cookiefile": str(cookies_file)},
            )

            self.assertEqual(opts["cookiefile"], str(cookies_file))
            self.assertNotIn("cookiesfrombrowser", opts)

    def test_default_video_format_prefers_powerpoint_compatible_codecs(self) -> None:
        self.assertIn("[ext=mp4][vcodec^=avc1]", DEFAULT_VIDEO_FORMAT)
        self.assertIn("bestaudio[ext=m4a][acodec^=mp4a]", DEFAULT_VIDEO_FORMAT)
        self.assertIn("best[ext=mp4][vcodec^=avc1][acodec^=mp4a]", DEFAULT_VIDEO_FORMAT)

    def test_video_download_adds_powerpoint_recode_postprocessors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ffmpeg = root / "ffmpeg.exe"
            ffmpeg.touch()
            client = YtdlpClient(workspace=str(root / "workspace"), ffmpeg_path=str(ffmpeg))

            opts = client._build_options(
                output_dir=str(root / "downloads"),
                format_mode=DEFAULT_VIDEO_FORMAT,
                extract_audio=False,
                audio_format="mp3",
                extra={},
            )

            self.assertIn({"key": "FFmpegVideoConvertor", "preferedformat": "mp4"}, opts["postprocessors"])
            self.assertEqual(opts["postprocessor_args"]["videoconvertor+ffmpeg_o"], POWERPOINT_FFMPEG_ARGS)
            self.assertEqual(opts["postprocessor_args"]["merger+ffmpeg_o"], POWERPOINT_FFMPEG_ARGS)
            self.assertTrue(opts["__yhy_powerpoint_recode"])
            self.assertIn("postprocessor_hooks", opts)

    def test_audio_extract_forces_audio_only_selector(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ffmpeg = root / "ffmpeg.exe"
            ffmpeg.touch()
            client = YtdlpClient(workspace=str(root / "workspace"), ffmpeg_path=str(ffmpeg))

            opts = client._build_options(
                output_dir=str(root / "downloads"),
                format_mode=DEFAULT_VIDEO_FORMAT,
                extract_audio=True,
                audio_format="mp3",
                extra={},
            )

            self.assertEqual(opts["format"], "bestaudio/best")
            self.assertEqual(opts["postprocessors"][0]["key"], "FFmpegExtractAudio")
            self.assertNotIn("merge_output_format", opts)
            self.assertNotIn("__yhy_powerpoint_recode", opts)

    def test_audio_extract_uses_mode_scoped_download_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            downloads = root / "downloads"
            archive = workspace / "download_archive.txt"
            ffmpeg = root / "ffmpeg.exe"
            ffmpeg.touch()

            client = YtdlpClient(
                workspace=str(workspace),
                ffmpeg_path=str(ffmpeg),
                archive_path=str(archive),
            )

            video_opts = client._build_options(
                output_dir=str(downloads),
                format_mode=DEFAULT_VIDEO_FORMAT,
                extract_audio=False,
                audio_format="mp3",
                extra={},
            )
            audio_opts = client._build_options(
                output_dir=str(downloads),
                format_mode="bestaudio/best",
                extract_audio=True,
                audio_format="mp3",
                extra={},
            )

            self.assertEqual(video_opts["download_archive"], str(archive))
            self.assertNotEqual(audio_opts["download_archive"], str(archive))
            self.assertEqual(Path(audio_opts["download_archive"]).parent, archive.parent)
            self.assertTrue(Path(audio_opts["download_archive"]).name.startswith("download_archive.audio-mp3-"))

    def test_progress_hook_throttles_non_final_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events: list[dict] = []
            client = YtdlpClient(
                workspace=str(root / "workspace"),
                progress_callback=events.append,
            )

            payload = {
                "status": "downloading",
                "downloaded_bytes": 10,
                "total_bytes": 100,
                "filename": "a.webm",
            }
            with patch("core.ytdlp_client.time.monotonic", side_effect=[10.0, 10.1, 10.6]):
                client._progress_hook(payload)
                client._progress_hook({**payload, "downloaded_bytes": 20})
                client._progress_hook({**payload, "downloaded_bytes": 30})

            self.assertEqual(len(events), 2)

            with patch("core.ytdlp_client.time.monotonic", return_value=10.7):
                client._progress_hook({**payload, "status": "finished", "downloaded_bytes": 100})

            self.assertEqual(len(events), 3)
            self.assertEqual(events[-1]["status"], "finished")

    def test_download_without_output_file_is_not_reported_completed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = YtdlpClient(workspace=str(root / "workspace"))

            with patch.object(client, "_download_with_options", return_value=None):
                result = client.download(
                    "https://example.invalid/no-output",
                    output_dir=str(root / "downloads"),
                    format_mode=DEFAULT_VIDEO_FORMAT,
                    extract_audio=False,
                    audio_format="mp3",
                )

            self.assertFalse(result.success)
            self.assertEqual(result.status, "failed")
            self.assertEqual(result.info["reason"], "download_finished_without_output_file")

    def test_auto_instagram_cookie_file_picks_newest_valid_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            downloads = root / "Downloads"
            videos = root / "Videos" / "nested"
            downloads.mkdir(parents=True)
            videos.mkdir(parents=True)
            older = downloads / "cookies.txt"
            newer = videos / "cookies.txt"
            invalid = root / "Documents" / "cookies.txt"
            invalid.parent.mkdir(parents=True)

            older.write_text(
                "# Netscape HTTP Cookie File\n"
                ".instagram.com\tTRUE\t/\tTRUE\t2147483647\tsessionid\tolder-session\n",
                encoding="utf-8",
            )
            newer.write_text(
                "# Netscape HTTP Cookie File\n"
                ".instagram.com\tTRUE\t/\tTRUE\t2147483647\tsessionid\tnewer-session\n",
                encoding="utf-8",
            )
            invalid.write_text(
                "# Netscape HTTP Cookie File\n"
                ".instagram.com\tTRUE\t/\tTRUE\t2147483647\tcsrftoken\tcsrf\n",
                encoding="utf-8",
            )
            os.utime(older, (100, 100))
            os.utime(newer, (200, 200))
            os.utime(invalid, (300, 300))

            with patch("core.ytdlp_client.Path.home", return_value=root), patch.dict(
                os.environ,
                {"YHY_INSTAGRAM_COOKIES_FILE": "", "YHY_COOKIES_FILE": ""},
            ):
                self.assertEqual(auto_instagram_cookie_file(), str(newer.resolve()))

    def test_instagram_access_error_retries_with_auto_cookie_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cookies_file = root / "Downloads" / "cookies.txt"
            cookies_file.parent.mkdir(parents=True)
            cookies_file.write_text(
                "# Netscape HTTP Cookie File\n"
                ".instagram.com\tTRUE\t/\tTRUE\t2147483647\tsessionid\tauto-session\n",
                encoding="utf-8",
            )
            client = YtdlpClient(workspace=str(root / "workspace"))
            calls: list[dict] = []
            temp_cookie_paths: list[str] = []

            def fake_download(_url: str, opts: dict) -> None:
                calls.append(dict(opts))
                if len(calls) == 1:
                    raise RuntimeError(
                        "ERROR: [Instagram] abc: This content isn't available to everyone: "
                        "It can't be seen by certain audiences."
                    )
                temp_cookie_paths.append(str(opts["cookiefile"]))
                self.assertNotEqual(opts["cookiefile"], str(cookies_file.resolve()))
                self.assertTrue(Path(opts["cookiefile"]).is_file())
                output = root / "downloads" / "video.mp4"
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(b"ok")
                client._remember_completed_file(str(output))

            with patch("core.ytdlp_client.Path.home", return_value=root), patch.dict(
                os.environ,
                {"YHY_INSTAGRAM_COOKIES_FILE": "", "YHY_COOKIES_FILE": ""},
            ), patch.object(client, "_download_with_options", side_effect=fake_download):
                result = client.download(
                    "https://www.instagram.com/reel/abc/",
                    output_dir=str(root / "downloads"),
                    format_mode=DEFAULT_VIDEO_FORMAT,
                    extract_audio=False,
                    audio_format="mp3",
                )

            self.assertTrue(result.success)
            self.assertEqual(len(calls), 2)
            self.assertNotIn("cookiefile", calls[0])
            self.assertFalse(Path(temp_cookie_paths[0]).exists())
            self.assertTrue(cookies_file.exists())
            self.assertTrue(result.info["auto_cookie_retry"])
            self.assertEqual(result.info["auto_cookie_source"], str(cookies_file.resolve()))
            self.assertTrue(result.info["auto_cookie_temp_deleted"])


if __name__ == "__main__":
    unittest.main()

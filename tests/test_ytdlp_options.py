from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.config import DEFAULT_VIDEO_FORMAT
from core.ytdlp_client import POWERPOINT_FALLBACK_VIDEO_FORMAT, POWERPOINT_FFMPEG_ARGS, YtdlpClient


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


if __name__ == "__main__":
    unittest.main()

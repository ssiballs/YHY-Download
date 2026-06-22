from __future__ import annotations

import argparse
import tempfile
import unittest
from pathlib import Path

from tools.integration_smoke import (
    build_config,
    build_download_key,
    choose_format,
    cookies_from_browser,
)


class IntegrationSmokeToolTests(unittest.TestCase):
    def test_cookie_browser_normalization(self) -> None:
        self.assertIsNone(cookies_from_browser(None))
        self.assertIsNone(cookies_from_browser("none"))
        self.assertEqual(cookies_from_browser("Chrome"), ("chrome",))
        with self.assertRaises(ValueError):
            cookies_from_browser("safari")

    def test_choose_format_prefers_probe_result(self) -> None:
        probed = {
            "video": [{"format_expr": "313+bestaudio/313"}],
            "audio": [{"format_expr": "251/bestaudio"}],
        }

        self.assertEqual(
            choose_format(
                probed=probed,
                preset="video",
                explicit_format=None,
                default_video_format="bestvideo+bestaudio/best",
            ),
            "313+bestaudio/313",
        )
        self.assertEqual(
            choose_format(
                probed=probed,
                preset="audio",
                explicit_format=None,
                default_video_format="bestvideo+bestaudio/best",
            ),
            "251/bestaudio",
        )
        self.assertEqual(
            choose_format(
                probed=probed,
                preset="video",
                explicit_format="best",
                default_video_format="bestvideo+bestaudio/best",
            ),
            "best",
        )

    def test_download_key_matches_queue_marker_shape(self) -> None:
        key = build_download_key(
            url=" https://example.invalid/v ",
            format_mode=" BEST ",
            extract_audio=False,
            audio_format="MP3",
        )

        self.assertEqual(key, "https://example.invalid/v||video||mp3||best")

    def test_build_config_uses_smoke_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(
                workspace=str(Path(tmp) / "work"),
                output_dir=None,
            )

            config = build_config(args)

            self.assertEqual(config.workspace, str((Path(tmp) / "work").resolve()))
            self.assertEqual(config.default_output_dir, str((Path(tmp) / "work" / "downloads").resolve()))
            self.assertTrue(Path(config.workspace).exists())
            self.assertTrue(Path(config.default_output_dir).exists())


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

from gui.workers import _build_audio_expression, _build_video_expression


class FormatSelectorTests(unittest.TestCase):
    def test_video_selector_prefers_powerpoint_compatible_fallbacks_before_exact_format(self) -> None:
        expr = _build_video_expression(
            {
                "format_id": "313",
                "height": 2160,
                "fps": 60,
                "ext": "webm",
                "vcodec": "vp9",
                "protocol": "https",
                "url": "https://example.invalid/video",
            }
        )

        self.assertTrue(expr.startswith("bestvideo[height<=2160][ext=mp4][vcodec^=avc1]"))
        self.assertIn("bestaudio[ext=m4a][acodec^=mp4a]", expr)
        self.assertIn("313+bestaudio[ext=m4a][acodec^=mp4a]/313+bestaudio/313", expr)
        self.assertIn("bestvideo[height<=2160][ext=webm]", expr)
        self.assertIn("+bestaudio[ext=webm]", expr)
        self.assertIn("best[height<=2160][ext=webm]", expr)

    def test_audio_selector_prefers_exact_format(self) -> None:
        expr = _build_audio_expression(
            {
                "format_id": "251",
                "abr": 160,
                "ext": "webm",
                "acodec": "opus",
                "vcodec": "none",
                "url": "https://example.invalid/audio",
            }
        )

        self.assertTrue(expr.startswith("251/"))
        self.assertIn("bestaudio[abr<=160][ext=webm]", expr)


if __name__ == "__main__":
    unittest.main()

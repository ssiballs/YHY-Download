from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.playlist import (
    build_download_key,
    is_dynamic_playlist_url,
    is_youtube_playlist_url,
    parse_flat_playlist_info,
    split_duplicate_entries,
)
from core.resume_policy import ResumePolicy


class PlaylistTests(unittest.TestCase):
    def test_playlist_url_detection(self) -> None:
        self.assertTrue(is_youtube_playlist_url("https://www.youtube.com/playlist?list=PL123"))
        self.assertTrue(is_youtube_playlist_url("https://www.youtube.com/watch?v=abc&list=PL123"))
        self.assertTrue(is_youtube_playlist_url("https://youtu.be/abc?list=PL123"))
        self.assertFalse(is_youtube_playlist_url("https://www.youtube.com/watch?v=abc"))
        self.assertFalse(is_youtube_playlist_url("https://example.com/playlist?list=PL123"))

    def test_dynamic_mix_detection(self) -> None:
        self.assertTrue(is_dynamic_playlist_url("https://www.youtube.com/watch?v=abc&list=RDabc"))
        self.assertTrue(is_dynamic_playlist_url("https://www.youtube.com/watch?v=abc&start_radio=1&list=PL123"))
        self.assertFalse(is_dynamic_playlist_url("https://www.youtube.com/playlist?list=PL123"))

    def test_parse_flat_playlist_info(self) -> None:
        preview = parse_flat_playlist_info(
            {
                "title": "Study Mix",
                "id": "PL123",
                "entries": [
                    {"id": "a1", "title": "First", "url": "a1"},
                    {"id": "b2", "title": "Second", "webpage_url": "https://www.youtube.com/watch?v=b2"},
                    None,
                    {"title": "No URL"},
                ],
            },
            source_url="https://www.youtube.com/playlist?list=PL123",
            max_dynamic_items=50,
        )

        self.assertEqual(preview.title, "Study Mix")
        self.assertFalse(preview.is_dynamic)
        self.assertEqual(len(preview.entries), 4)
        self.assertEqual(preview.entries[0].url, "https://www.youtube.com/watch?v=a1")
        self.assertEqual(preview.entries[1].video_id, "b2")
        self.assertFalse(preview.entries[2].available)
        self.assertEqual(preview.entries[2].skip_reason, "항목 정보 없음")
        self.assertFalse(preview.entries[3].available)
        self.assertEqual(preview.entries[3].skip_reason, "URL 없음")

    def test_parse_flat_playlist_marks_unavailable_and_duplicates(self) -> None:
        preview = parse_flat_playlist_info(
            {
                "title": "Mixed Playlist",
                "id": "PL123",
                "entries": [
                    {"id": "a1", "title": "First", "url": "a1"},
                    {"id": "a1", "title": "First Again", "url": "a1"},
                    {"title": "Private video", "availability": "private"},
                    {"id": "p1", "title": "Members", "url": "p1", "availability": "subscriber_only"},
                ],
            },
            source_url="https://www.youtube.com/playlist?list=PL123",
        )

        self.assertTrue(preview.entries[0].available)
        self.assertFalse(preview.entries[1].available)
        self.assertEqual(preview.entries[1].skip_reason, "중복 항목")
        self.assertFalse(preview.entries[2].available)
        self.assertEqual(preview.entries[2].skip_reason, "비공개 영상")
        self.assertTrue(preview.entries[3].available)
        self.assertIn("쿠키", preview.entries[3].warning)

    def test_mix_playlist_cap(self) -> None:
        preview = parse_flat_playlist_info(
            {
                "title": "Radio",
                "id": "RDabc",
                "entries": [
                    {"id": f"v{i}", "title": f"Video {i}", "url": f"v{i}"}
                    for i in range(10)
                ],
            },
            source_url="https://www.youtube.com/watch?v=x&list=RDabc",
            max_dynamic_items=3,
        )

        self.assertTrue(preview.is_dynamic)
        self.assertTrue(preview.limit_applied)
        self.assertEqual(preview.max_items, 3)
        self.assertEqual(len(preview.entries), 3)
        self.assertEqual(preview.total_count, 10)

    def test_split_duplicate_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            policy = ResumePolicy(
                archive_path=str(Path(tmp) / "archive.txt"),
                temp_root=str(Path(tmp) / "temp"),
            )
            preview = parse_flat_playlist_info(
                {
                    "title": "Playlist",
                    "id": "PL123",
                    "entries": [
                        {"id": "a1", "title": "First", "url": "a1"},
                        {"id": "b2", "title": "Second", "url": "b2"},
                    ],
                },
                source_url="https://www.youtube.com/playlist?list=PL123",
            )
            completed_key = build_download_key(
                url=preview.entries[0].url,
                format_mode="bestvideo+bestaudio/best",
                extract_audio=False,
                audio_format="mp3",
            )
            policy.touch_archive(completed_key)

            pending, skipped = split_duplicate_entries(
                preview.entries,
                resume_policy=policy,
                format_mode="bestvideo+bestaudio/best",
                extract_audio=False,
                audio_format="mp3",
            )

            self.assertEqual([entry.video_id for entry in skipped], ["a1"])
            self.assertEqual([entry.video_id for entry in pending], ["b2"])


if __name__ == "__main__":
    unittest.main()

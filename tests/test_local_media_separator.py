from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.local_media_separator import (
    LocalMediaSeparator,
    LocalSeparatorError,
    LocalSeparatorOptions,
)


class FakeSeparator(LocalMediaSeparator):
    @staticmethod
    def _resolve_ffmpeg_path(value: str | None) -> str:
        return value or "ffmpeg"

    def _run(self, command: list[str]) -> None:
        Path(command[-1]).write_bytes(b"media-bytes")


class FailingSeparator(FakeSeparator):
    def _run(self, command: list[str]) -> None:
        Path(command[-1]).write_bytes(b"partial")
        raise LocalSeparatorError("boom")


class LocalMediaSeparatorTests(unittest.TestCase):
    def test_split_creates_unique_audio_and_video_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "sample.mp4"
            source.write_bytes(b"input")
            output_dir = root / "out"
            output_dir.mkdir()
            (output_dir / "sample_audio.m4a").write_bytes(b"existing")
            (output_dir / "sample_video_only.mp4").write_bytes(b"existing")

            result = FakeSeparator("ffmpeg").split(
                source,
                output_dir,
                LocalSeparatorOptions(extract_audio=True, create_video_only=True, audio_format="m4a"),
            )

            names = {path.name for path in result.output_files}
            self.assertEqual(names, {"sample_audio_1.m4a", "sample_video_only_1.mp4"})
            for output in result.output_files:
                self.assertTrue(output.exists())
                self.assertEqual(output.read_bytes(), b"media-bytes")

    def test_failure_removes_partial_output_and_keeps_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "sample.mp4"
            source.write_bytes(b"input")
            output_dir = root / "out"

            with self.assertRaises(LocalSeparatorError):
                FailingSeparator("ffmpeg").split(
                    source,
                    output_dir,
                    LocalSeparatorOptions(extract_audio=True, create_video_only=False, audio_format="m4a"),
                )

            self.assertTrue(source.exists())
            self.assertFalse((output_dir / "sample_audio.part.m4a").exists())
            self.assertFalse((output_dir / "sample_audio.m4a").exists())


if __name__ == "__main__":
    unittest.main()


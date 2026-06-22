from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.config import DEFAULT_VIDEO_FORMAT
from core.queue_manager import DownloadState, QueueManager
from core.resume_policy import ResumePolicy


class QueueManagerDuplicateTests(unittest.TestCase):
    def _build_queue(self, root: Path) -> tuple[QueueManager, ResumePolicy, Path]:
        downloads = root / "downloads"
        policy = ResumePolicy(
            archive_path=str(root / "workspace" / "download_archive.txt"),
            temp_root=str(root / "workspace" / "temp"),
        )
        queue = QueueManager(
            workspace=str(root / "workspace"),
            default_output_dir=str(downloads),
            resume_policy=policy,
        )
        queue._schedule = lambda: None  # type: ignore[method-assign]
        return queue, policy, downloads

    def _mark_completed(self, queue: QueueManager, policy: ResumePolicy, url: str, files: list[Path]) -> None:
        key = queue._build_download_key(
            url=url,
            format_mode=DEFAULT_VIDEO_FORMAT,
            extract_audio=False,
            audio_format="mp3",
        )
        policy.touch_archive(key)
        policy.record_completed_files(key, files)

    def test_duplicate_with_existing_file_is_marked_completed_without_requeue(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            queue, policy, downloads = self._build_queue(root)
            output_file = downloads / "video.mp4"
            output_file.parent.mkdir(parents=True, exist_ok=True)
            output_file.write_text("done", encoding="utf-8")
            url = "https://example.invalid/video"
            self._mark_completed(queue, policy, url, [output_file])

            task_id = queue.add_task(url, output_dir=str(downloads))
            task = queue.get_task(task_id)

            self.assertIsNotNone(task)
            self.assertEqual(task.state, DownloadState.COMPLETED)
            self.assertEqual(len(queue._queue), 0)
            self.assertEqual(task.progress["reason"], "existing_file")

    def test_duplicate_marker_with_missing_file_is_requeued_and_ignores_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            queue, policy, downloads = self._build_queue(root)
            deleted_file = downloads / "deleted.mp4"
            url = "https://example.invalid/deleted"
            self._mark_completed(queue, policy, url, [deleted_file])

            task_id = queue.add_task(url, output_dir=str(downloads))
            task = queue.get_task(task_id)

            self.assertIsNotNone(task)
            self.assertEqual(task.state, DownloadState.QUEUED)
            self.assertIn(task_id, queue._queue)
            self.assertIsNone(task.archive_path)
            self.assertTrue(task.extra_ydl_opts["overwrites"])
            self.assertFalse(task.extra_ydl_opts["continuedl"])

    def test_new_task_does_not_use_resume_policy_archive_as_ytdlp_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            queue, _policy, downloads = self._build_queue(root)

            task_id = queue.add_task("https://example.invalid/new", output_dir=str(downloads))
            task = queue.get_task(task_id)

            self.assertIsNotNone(task)
            self.assertIsNone(task.archive_path)


if __name__ == "__main__":
    unittest.main()

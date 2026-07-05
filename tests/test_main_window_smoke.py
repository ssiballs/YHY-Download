from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressBar

from core.config import AppConfig
from core.queue_manager import DownloadState, DownloadTask
from core.resume_policy import ResumePolicy
from gui.main_window import MainWindow, PlaylistPreviewDialog


class MainWindowSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_window_exposes_output_and_cookie_controls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                self.assertEqual(window.output_dir_input.text(), config.default_output_dir)
                self.assertGreaterEqual(window.cookie_combo.count(), 4)
                window.cookie_combo.setCurrentIndex(1)
                self.assertEqual(window._selected_cookies_from_browser(), ("chrome",))
                self.assertEqual(window.cookie_file_input.placeholderText(), "cookies.txt")
                self.assertIsNone(window._selected_cookies_file())
                self.assertEqual(window.cookie_file_status_label.text(), "cookies.txt not selected")
            finally:
                window.close()

    def test_cookie_file_is_used_instead_of_browser_cookie_for_new_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                window.queue._schedule = lambda: None  # type: ignore[method-assign]
                cookies_file = root / "cookies.txt"
                cookies_file.write_text(
                    "\n".join(
                        [
                            "# Netscape HTTP Cookie File",
                            ".instagram.com\tTRUE\t/\tTRUE\t2147483647\tsessionid\tfake-session",
                            ".instagram.com\tTRUE\t/\tTRUE\t2147483647\tcsrftoken\tfake-csrf",
                            ".instagram.com\tTRUE\t/\tTRUE\t2147483647\tds_user_id\t123",
                            ".instagram.com\tTRUE\t/\tTRUE\t2147483647\tig_did\tfake-did",
                        ]
                    ),
                    encoding="utf-8",
                )
                window.cookie_combo.setCurrentIndex(1)
                window.cookie_file_input.setText(str(cookies_file))
                window.url_input.setText("https://www.instagram.com/reel/test/")

                window._on_add_task()

                tasks = window.queue.list_tasks()
                self.assertEqual(len(tasks), 1)
                self.assertIsNone(tasks[0].cookies_from_browser)
                self.assertEqual(tasks[0].extra_ydl_opts["cookiefile"], str(cookies_file.resolve()))
                self.assertEqual(tasks[0].extra_ydl_opts["sleep_interval_requests"], 2)
            finally:
                window.close()

    def test_instagram_cookie_file_without_sessionid_is_ignored_for_new_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                window.queue._schedule = lambda: None  # type: ignore[method-assign]
                cookies_file = root / "cookies.txt"
                cookies_file.write_text(
                    "# Netscape HTTP Cookie File\n"
                    ".instagram.com\tTRUE\t/\tTRUE\t2147483647\tcsrftoken\tfake-csrf\n",
                    encoding="utf-8",
                )
                window.cookie_file_input.setText(str(cookies_file))
                window.url_input.setText("https://www.instagram.com/reel/test/")

                with patch("gui.main_window.QMessageBox.warning") as warning:
                    window._on_add_task()

                warning.assert_not_called()
                tasks = window.queue.list_tasks()
                self.assertEqual(len(tasks), 1)
                self.assertIsNone(tasks[0].cookies_from_browser)
                self.assertNotIn("cookiefile", tasks[0].extra_ydl_opts)
                self.assertIn("sessionid is missing", window.cookie_file_status_label.text())
            finally:
                window.close()

    def test_instagram_audience_restriction_error_mentions_cookie_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                message = window._friendly_download_error(
                    "ERROR: [Instagram] DYR0UZ0BAyx: This content isn't available to everyone: "
                    "It can't be seen by certain audiences."
                )

                self.assertIn("쿠키 없는 다운로드가 막혔습니다", message)
                self.assertIn("자동으로 찾아 재시도", message)
            finally:
                window.close()

    def test_selected_task_actions_follow_task_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                task = DownloadTask(
                    task_id="task-1",
                    url="https://example.invalid/video",
                    output_dir=config.default_output_dir,
                    format_mode=config.policy.default_format,
                    state=DownloadState.QUEUED,
                )
                window.queue._tasks[task.task_id] = task
                window.queue._queue.append(task.task_id)
                window._refresh_from_tasks(window.queue.list_tasks())
                window.table.selectRow(0)

                self.assertTrue(window.detail_task_btn.isEnabled())
                self.assertTrue(window.pause_task_btn.isEnabled())
                self.assertFalse(window.resume_task_btn.isEnabled())
                self.assertTrue(window.cancel_task_btn.isEnabled())
                self.assertTrue(window.remove_task_btn.isEnabled())

                window._on_pause_selected_task()

                self.assertEqual(task.state, DownloadState.PAUSED)
                self.assertFalse(window.pause_task_btn.isEnabled())
                self.assertTrue(window.resume_task_btn.isEnabled())
                self.assertTrue(window.cancel_task_btn.isEnabled())
                self.assertTrue(window.remove_task_btn.isEnabled())
            finally:
                window.close()

    def test_running_task_actions_cancel_and_remove_immediately(self) -> None:
        class FakeWorker:
            def __init__(self) -> None:
                self.pause_count = 0
                self.cancel_count = 0

            def request_pause(self) -> None:
                self.pause_count += 1

            def request_cancel(self) -> None:
                self.cancel_count += 1

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                cancel_worker = FakeWorker()
                cancel_task = DownloadTask(
                    task_id="running-cancel",
                    url="https://example.invalid/cancel",
                    output_dir=config.default_output_dir,
                    format_mode=config.policy.default_format,
                    state=DownloadState.RUNNING,
                )
                window.queue._tasks[cancel_task.task_id] = cancel_task
                window.queue._running.add(cancel_task.task_id)
                window.queue._workers[cancel_task.task_id] = cancel_worker  # type: ignore[assignment]
                window._refresh_from_tasks(window.queue.list_tasks())
                window.table.selectRow(window._task_row[cancel_task.task_id])

                self.assertTrue(window.detail_task_btn.isEnabled())
                self.assertTrue(window.pause_task_btn.isEnabled())
                self.assertFalse(window.resume_task_btn.isEnabled())
                self.assertTrue(window.cancel_task_btn.isEnabled())
                self.assertTrue(window.remove_task_btn.isEnabled())

                window._on_cancel_selected_task()

                self.assertEqual(cancel_worker.cancel_count, 1)
                self.assertEqual(cancel_task.state, DownloadState.CANCELED)

                window.queue._on_worker_completed(
                    cancel_task.task_id,
                    {
                        "success": True,
                        "status": "completed",
                        "info": {"url": cancel_task.url},
                    },
                )

                self.assertEqual(cancel_task.state, DownloadState.CANCELED)
                self.assertNotIn(cancel_task.task_id, window.queue._running)

                pause_cancel_worker = FakeWorker()
                pause_cancel_task = DownloadTask(
                    task_id="running-pause-cancel",
                    url="https://example.invalid/pause-cancel",
                    output_dir=config.default_output_dir,
                    format_mode=config.policy.default_format,
                    state=DownloadState.RUNNING,
                )
                window.queue._tasks[pause_cancel_task.task_id] = pause_cancel_task
                window.queue._running.add(pause_cancel_task.task_id)
                window.queue._workers[pause_cancel_task.task_id] = pause_cancel_worker  # type: ignore[assignment]
                window._refresh_from_tasks(window.queue.list_tasks())
                window.table.selectRow(window._task_row[pause_cancel_task.task_id])

                window._on_pause_selected_task()
                window._on_cancel_selected_task()

                self.assertEqual(pause_cancel_worker.pause_count, 1)
                self.assertEqual(pause_cancel_worker.cancel_count, 1)
                self.assertEqual(pause_cancel_task.state, DownloadState.CANCELED)

                remove_worker = FakeWorker()
                remove_task = DownloadTask(
                    task_id="running-remove",
                    url="https://example.invalid/remove",
                    output_dir=config.default_output_dir,
                    format_mode=config.policy.default_format,
                    state=DownloadState.RUNNING,
                )
                window.queue._tasks[remove_task.task_id] = remove_task
                window.queue._running.add(remove_task.task_id)
                window.queue._workers[remove_task.task_id] = remove_worker  # type: ignore[assignment]
                window._refresh_from_tasks(window.queue.list_tasks())
                window.table.selectRow(window._task_row[remove_task.task_id])

                window._on_remove_selected_task()

                self.assertEqual(remove_worker.cancel_count, 1)
                self.assertIsNone(window.queue.get_task(remove_task.task_id))
            finally:
                window.close()

    def test_running_task_is_auto_selected_so_actions_are_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                task = DownloadTask(
                    task_id="running-auto-select",
                    url="https://example.invalid/running",
                    output_dir=config.default_output_dir,
                    format_mode=config.policy.default_format,
                    state=DownloadState.RUNNING,
                    progress={"percent": 12.0, "speed": 1024, "eta": 10},
                )
                window.queue._tasks[task.task_id] = task

                window._refresh_from_tasks(window.queue.list_tasks())

                self.assertEqual(window._selected_task_id(), task.task_id)
                self.assertTrue(window.detail_task_btn.isEnabled())
                self.assertTrue(window.pause_task_btn.isEnabled())
                self.assertFalse(window.resume_task_btn.isEnabled())
                self.assertTrue(window.cancel_task_btn.isEnabled())
                self.assertTrue(window.remove_task_btn.isEnabled())

                task.progress = {"percent": 24.0, "speed": 2048, "eta": 5}
                window._refresh_from_tasks(window.queue.list_tasks())

                self.assertEqual(window._selected_task_id(), task.task_id)
                self.assertTrue(window.pause_task_btn.isEnabled())
                self.assertTrue(window.cancel_task_btn.isEnabled())
                self.assertTrue(window.remove_task_btn.isEnabled())
            finally:
                window.close()

    def test_progress_bar_is_centered_inside_fixed_height_cell(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                task = DownloadTask(
                    task_id="progress-layout",
                    url="https://example.invalid/progress",
                    output_dir=config.default_output_dir,
                    format_mode=config.policy.default_format,
                    state=DownloadState.RUNNING,
                    progress={"percent": 50.0},
                )
                window.queue._tasks[task.task_id] = task
                window._refresh_from_tasks(window.queue.list_tasks())

                row = window._task_row[task.task_id]
                cell_widget = window.table.cellWidget(row, window.COL_PROGRESS)
                self.assertIsNotNone(cell_widget)
                self.assertEqual(cell_widget.objectName(), "progressCell")

                bar = cell_widget.findChild(QProgressBar, "queueProgressBar")
                self.assertIsNotNone(bar)
                self.assertEqual(bar.minimumHeight(), 34)
                self.assertEqual(bar.maximumHeight(), 34)
                self.assertEqual(window.table.verticalHeader().defaultSectionSize(), 50)
            finally:
                window.close()

    def test_postprocessing_progress_displays_conversion_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                task = DownloadTask(
                    task_id="postprocessing-state",
                    url="https://example.invalid/postprocessing",
                    output_dir=config.default_output_dir,
                    format_mode=config.policy.default_format,
                    state=DownloadState.RUNNING,
                    progress={"status": "postprocessing", "percent": 100.0},
                )
                window.queue._tasks[task.task_id] = task
                window._refresh_from_tasks(window.queue.list_tasks())

                row = window._task_row[task.task_id]
                state_item = window.table.item(row, window.COL_STATE)
                self.assertIsNotNone(state_item)
                self.assertEqual(state_item.text(), "변환 중")
            finally:
                window.close()

    def test_running_task_actions_use_runtime_state_even_if_task_state_is_stale(self) -> None:
        class FakeWorker:
            def __init__(self) -> None:
                self.pause_count = 0
                self.cancel_count = 0

            def request_pause(self) -> None:
                self.pause_count += 1

            def request_cancel(self) -> None:
                self.cancel_count += 1

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                worker = FakeWorker()
                task = DownloadTask(
                    task_id="runtime-running",
                    url="https://example.invalid/runtime",
                    output_dir=config.default_output_dir,
                    format_mode=config.policy.default_format,
                    state="Stopping",
                )
                window.queue._tasks[task.task_id] = task
                window.queue._running.add(task.task_id)
                window.queue._workers[task.task_id] = worker  # type: ignore[assignment]
                window._refresh_from_tasks(window.queue.list_tasks())
                window.table.selectRow(window._task_row[task.task_id])

                self.assertTrue(window.pause_task_btn.isEnabled())
                self.assertTrue(window.cancel_task_btn.isEnabled())
                self.assertTrue(window.remove_task_btn.isEnabled())

                window._on_pause_selected_task()

                self.assertEqual(worker.pause_count, 1)
                self.assertEqual(task.state, DownloadState.PAUSED)
                self.assertFalse(window.pause_task_btn.isEnabled())
                self.assertTrue(window.resume_task_btn.isEnabled())
                self.assertTrue(window.cancel_task_btn.isEnabled())
            finally:
                window.close()

    def test_failed_task_detail_text_contains_error_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                task = DownloadTask(
                    task_id="failed-1",
                    url="https://example.invalid/private",
                    output_dir=config.default_output_dir,
                    format_mode="313+bestaudio/313",
                    extract_audio=False,
                    archive_path=config.archive.path(config.workspace),
                    ffmpeg_path=config.ffmpeg_path,
                    retries=2,
                    state=DownloadState.FAILED,
                    progress={
                        "status": "error",
                        "percent": 42.5,
                        "filename": "partial-file.mp4",
                        "downloaded_bytes": 1024,
                        "total_bytes": 2048,
                    },
                )
                window.queue._tasks[task.task_id] = task
                window._task_errors[task.task_id] = "HTTP Error 403: Forbidden"
                window._refresh_from_tasks(window.queue.list_tasks())
                window.table.selectRow(0)

                self.assertTrue(window.detail_task_btn.isEnabled())
                self.assertFalse(window.pause_task_btn.isEnabled())
                self.assertFalse(window.resume_task_btn.isEnabled())
                self.assertFalse(window.cancel_task_btn.isEnabled())
                self.assertTrue(window.remove_task_btn.isEnabled())

                detail = window._build_task_detail_text(task.task_id)

                self.assertIn("https://example.invalid/private", detail)
                self.assertIn("313+bestaudio/313", detail)
                self.assertIn("HTTP Error 403: Forbidden", detail)
                self.assertIn("partial-file.mp4", detail)
            finally:
                window.close()

    def test_playlist_preview_dialog_supports_individual_selection(self) -> None:
        payload = {
            "title": "Playlist",
            "entries": [
                {
                    "index": 1,
                    "title": "First",
                    "url": "https://www.youtube.com/watch?v=first",
                    "video_id": "first",
                },
                {
                    "index": 2,
                    "title": "Second",
                    "url": "https://www.youtube.com/watch?v=second",
                    "video_id": "second",
                },
                {
                    "index": 3,
                    "title": "Private",
                    "url": "",
                    "available": False,
                    "skip_reason": "비공개 영상",
                },
            ],
        }

        dialog = PlaylistPreviewDialog(payload)
        try:
            self.assertEqual(len(dialog.selected_entries()), 2)
            self.assertIn("등록 불가", dialog.entry_table.item(2, 2).text())
            unavailable_check = dialog.entry_table.item(2, 0)
            self.assertEqual(unavailable_check.checkState(), Qt.CheckState.Unchecked)
            self.assertFalse(bool(unavailable_check.flags() & Qt.ItemFlag.ItemIsEnabled))

            first_check = dialog.entry_table.item(0, 0)
            self.assertIsNotNone(first_check)
            first_check.setCheckState(Qt.CheckState.Unchecked)
            dialog.action = "selected"

            selected = dialog.selected_entries()

            self.assertEqual(len(selected), 1)
            self.assertEqual(selected[0]["video_id"], "second")
        finally:
            dialog.close()

    def test_playlist_enqueue_uses_playlist_folder_and_skips_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                window.queue._schedule = lambda: None  # type: ignore[method-assign]
                payload = {
                    "title": "My Playlist: 4K",
                    "entries": [
                        {
                            "index": 1,
                            "title": "Done",
                            "url": "https://www.youtube.com/watch?v=done",
                            "video_id": "done",
                        },
                        {
                            "index": 2,
                            "title": "New",
                            "url": "https://www.youtube.com/watch?v=new",
                            "video_id": "new",
                        },
                        {
                            "index": 3,
                            "title": "Private",
                            "url": "",
                            "available": False,
                            "skip_reason": "비공개 영상",
                        },
                    ],
                }
                completed_key = window.queue._build_download_key(
                    url="https://www.youtube.com/watch?v=done",
                    format_mode=config.policy.default_format,
                    extract_audio=False,
                    audio_format=config.policy.audio_format,
                )
                policy.touch_archive(completed_key)
                done_file = Path(config.default_output_dir) / "My Playlist_ 4K" / "done.mp4"
                done_file.parent.mkdir(parents=True, exist_ok=True)
                done_file.write_text("done", encoding="utf-8")
                policy.record_completed_files(completed_key, [done_file])

                with patch("gui.main_window.QMessageBox.information"):
                    added, skipped = window._enqueue_playlist_entries(payload, start=1, end=3)

                self.assertEqual((added, skipped), (1, 2))
                tasks = window.queue.list_tasks()
                self.assertEqual(len(tasks), 1)
                self.assertEqual(tasks[0].url, "https://www.youtube.com/watch?v=new")
                self.assertEqual(Path(tasks[0].output_dir).name, "My Playlist_ 4K")
                self.assertEqual(tasks[0].format_mode, config.policy.default_format)
                self.assertFalse(window.playlist_group_label.isHidden())
                group_text = window.playlist_group_label.text()
                self.assertIn("My Playlist: 4K", group_text)
                self.assertIn("처리 2/3", group_text)
                self.assertIn("대기 1", group_text)
                self.assertIn("스킵 2", group_text)

                tasks[0].state = DownloadState.COMPLETED
                window._refresh_from_tasks(window.queue.list_tasks())

                group_text = window.playlist_group_label.text()
                self.assertIn("처리 3/3", group_text)
                self.assertIn("완료 1", group_text)
            finally:
                window.close()

    def test_existing_single_download_prompts_before_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                window.queue._schedule = lambda: None  # type: ignore[method-assign]
                url = "https://example.invalid/existing"
                output_file = Path(config.default_output_dir) / "existing.mp4"
                output_file.parent.mkdir(parents=True, exist_ok=True)
                output_file.write_text("done", encoding="utf-8")
                key = window.queue._build_download_key(
                    url=url,
                    format_mode=config.policy.default_format,
                    extract_audio=False,
                    audio_format=config.policy.audio_format,
                )
                policy.touch_archive(key)
                policy.record_completed_files(key, [output_file])
                window.url_input.setText(url)

                with patch(
                    "gui.main_window.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.No,
                ) as question:
                    window._on_add_task()

                question.assert_called_once()
                self.assertEqual(window.queue.list_tasks(), [])

                with patch(
                    "gui.main_window.QMessageBox.question",
                    return_value=QMessageBox.StandardButton.Yes,
                ):
                    window._on_add_task()

                tasks = window.queue.list_tasks()
                self.assertEqual(len(tasks), 1)
                self.assertIsNone(tasks[0].archive_path)
                self.assertTrue(tasks[0].extra_ydl_opts["overwrites"])
            finally:
                window.close()

    def test_new_single_download_does_not_pass_ytdlp_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                window.queue._schedule = lambda: None  # type: ignore[method-assign]
                window.url_input.setText("https://example.invalid/new-video")

                window._on_add_task()

                tasks = window.queue.list_tasks()
                self.assertEqual(len(tasks), 1)
                self.assertIsNone(tasks[0].archive_path)
            finally:
                window.close()

    def test_deleted_single_download_record_requeues_without_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                window.queue._schedule = lambda: None  # type: ignore[method-assign]
                url = "https://example.invalid/deleted"
                deleted_file = Path(config.default_output_dir) / "deleted.mp4"
                key = window.queue._build_download_key(
                    url=url,
                    format_mode=config.policy.default_format,
                    extract_audio=False,
                    audio_format=config.policy.audio_format,
                )
                policy.touch_archive(key)
                policy.record_completed_files(key, [deleted_file])
                window.url_input.setText(url)

                with patch("gui.main_window.QMessageBox.question") as question:
                    window._on_add_task()

                question.assert_not_called()
                tasks = window.queue.list_tasks()
                self.assertEqual(len(tasks), 1)
                self.assertEqual(tasks[0].state, DownloadState.QUEUED)
                self.assertIsNone(tasks[0].archive_path)
            finally:
                window.close()

    def test_playlist_enqueue_uses_selected_audio_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                window.queue._schedule = lambda: None  # type: ignore[method-assign]
                window.preset_combo.setCurrentText(window.PRESET_MP3)
                payload = {
                    "title": "Audio Playlist",
                    "entries": [
                        {
                            "index": 1,
                            "title": "Song",
                            "url": "https://www.youtube.com/watch?v=song",
                            "video_id": "song",
                        },
                    ],
                }

                with patch("gui.main_window.QMessageBox.information"):
                    added, skipped = window._enqueue_playlist_entries(payload, start=1, end=1)

                self.assertEqual((added, skipped), (1, 0))
                task = window.queue.list_tasks()[0]
                self.assertTrue(task.extract_audio)
                self.assertEqual(task.format_mode, "bestaudio/best")
                self.assertEqual(task.audio_format, config.policy.audio_format)
            finally:
                window.close()

    def test_playlist_url_disables_quality_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = AppConfig(
                workspace=str(root / "workspace"),
                default_output_dir=str(root / "downloads"),
            )
            config.resolve_paths()
            policy = ResumePolicy(
                archive_path=config.archive.path(config.workspace),
                temp_root=str(Path(config.workspace) / "temp"),
            )

            window = MainWindow(config=config, logger=None, resume_policy=policy)
            try:
                window.url_input.setText("https://www.youtube.com/playlist?list=PL123")

                self.assertFalse(window.refresh_quality_btn.isEnabled())
                self.assertTrue(window.import_playlist_btn.isEnabled())

                window._on_refresh_quality()

                self.assertIsNone(window._format_probe_worker)
                self.assertFalse(window.refresh_quality_btn.isEnabled())
                self.assertIn("재생목록은 품질 조회를 생략", window.quality_hint_label.text())
            finally:
                window.close()


if __name__ == "__main__":
    unittest.main()

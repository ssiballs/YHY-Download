"""다운로드 작업 큐 관리자."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, Optional, Set
import uuid

from PySide6.QtCore import QObject, Signal, Slot

from core.config import DEFAULT_VIDEO_FORMAT
from core.resume_policy import ResumePolicy
from gui.workers import DownloadWorker, WorkerConfig, WorkerState


class DownloadState:
    """작업 상태 정의."""

    QUEUED = WorkerState.QUEUED
    RUNNING = WorkerState.RUNNING
    PAUSED = WorkerState.PAUSED
    COMPLETED = WorkerState.COMPLETED
    FAILED = WorkerState.FAILED
    CANCELED = WorkerState.CANCELED


@dataclass
class DownloadTask:
    """개별 다운로드 작업 데이터 모델."""

    task_id: str
    url: str
    output_dir: str
    format_mode: str
    extract_audio: bool = False
    audio_format: str = "mp3"
    continue_download: bool = True
    use_ffmpeg_copy_merge: bool = True
    archive_path: str | None = None
    ffmpeg_path: str | None = None
    retries: int = 8
    cookies_from_browser: tuple[str, ...] | list[str] | None = None
    impersonate: str | None = None
    extra_ydl_opts: Dict[str, Any] = field(default_factory=dict)
    task_retry_budget: int = 2
    state: str = DownloadState.QUEUED
    progress: Dict[str, Any] = field(default_factory=dict)


class QueueManager(QObject):
    """다운로드 큐/실행 상태 관리."""

    task_added = Signal(str)
    queue_updated = Signal(dict)
    task_removed = Signal(str)
    task_state_changed = Signal(str, str)
    task_progress = Signal(str, dict)
    task_completed = Signal(str, bool, dict)
    task_error = Signal(str, str)
    queue_idle = Signal()

    def __init__(
        self,
        *,
        workspace: str,
        max_concurrent: int = 2,
        default_output_dir: str | None = None,
        resume_policy: Optional[ResumePolicy] = None,
        skip_duplicate: bool = True,
        default_ydl_opts: Dict[str, Any] | None = None,
        default_task_retry_budget: int = 2,
    ) -> None:
        super().__init__()
        self.workspace = Path(workspace).expanduser()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.default_output_dir = Path(default_output_dir or self.workspace).expanduser()
        self.default_output_dir.mkdir(parents=True, exist_ok=True)
        self.max_concurrent = max(1, int(max_concurrent))
        self._default_task_retry_budget = max(0, int(default_task_retry_budget))
        self.skip_duplicate = skip_duplicate
        self._default_ydl_opts = dict(default_ydl_opts or {})

        self._tasks: Dict[str, DownloadTask] = {}
        self._queue: Deque[str] = deque()
        self._running: Set[str] = set()
        self._workers: Dict[str, DownloadWorker] = {}
        self._threads: Dict[str, DownloadWorker] = {}
        self._paused: Set[str] = set()
        self._resume_after_pause: Set[str] = set()
        self._resume_policy = resume_policy

        if self._resume_policy is not None:
            self._resume_policy.ensure_consistency()

    def _build_download_key(
        self,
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

    def is_downloaded(
        self,
        *,
        url: str,
        format_mode: str,
        extract_audio: bool,
        audio_format: str,
        output_dir: str | Path | None = None,
    ) -> bool:
        """Return whether the request is already marked completed."""
        if not self._resume_policy:
            return False
        key = self._build_download_key(
            url=url,
            format_mode=format_mode,
            extract_audio=extract_audio,
            audio_format=audio_format,
        )
        if not self._resume_policy.is_downloaded(key):
            return False
        if output_dir is None:
            return True
        return bool(self._resume_policy.existing_files(key, output_dir=output_dir))

    def has_download_record(
        self,
        *,
        url: str,
        format_mode: str,
        extract_audio: bool,
        audio_format: str,
    ) -> bool:
        if not self._resume_policy:
            return False
        return self._resume_policy.is_downloaded(
            self._build_download_key(
                url=url,
                format_mode=format_mode,
                extract_audio=extract_audio,
                audio_format=audio_format,
            )
        )

    def existing_download_files(
        self,
        *,
        url: str,
        format_mode: str,
        extract_audio: bool,
        audio_format: str,
        output_dir: str | Path | None = None,
    ) -> list[Path]:
        if not self._resume_policy:
            return []
        return self._resume_policy.existing_files(
            self._build_download_key(
                url=url,
                format_mode=format_mode,
                extract_audio=extract_audio,
                audio_format=audio_format,
            ),
            output_dir=output_dir,
        )

    def add_task(
        self,
        url: str,
        output_dir: str | None = None,
        *,
        format_mode: str = DEFAULT_VIDEO_FORMAT,
        extract_audio: bool = False,
        audio_format: str = "mp3",
        archive_path: str | None = None,
        ffmpeg_path: str | None = None,
        retries: int = 8,
        continue_download: bool = True,
        use_ffmpeg_copy_merge: bool = True,
        cookies_from_browser: tuple[str, ...] | list[str] | None = None,
        impersonate: str | None = None,
        extra_ydl_opts: Dict[str, Any] | None = None,
        task_retry_budget: int | None = None,
        force_download: bool = False,
    ) -> str:
        """작업 등록."""
        task_id = str(uuid.uuid4())
        out_dir = Path(output_dir or self.default_output_dir).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)

        archive = archive_path

        merged_extra = dict(self._default_ydl_opts)
        merged_extra.update(extra_ydl_opts or {})
        if self._resume_policy and self._resume_policy.can_retry_immediately(url):
            merged_extra["continuedl"] = True
            merged_extra.setdefault("nopart", False)

        download_key = self._build_download_key(
            url=url,
            format_mode=format_mode,
            extract_audio=extract_audio,
            audio_format=audio_format,
        )
        has_download_record = bool(
            self._resume_policy and self._resume_policy.is_downloaded(download_key)
        )
        existing_files = (
            self._resume_policy.existing_files(download_key, output_dir=out_dir)
            if self._resume_policy and has_download_record
            else []
        )

        if self._resume_policy and self.skip_duplicate and has_download_record and existing_files and not force_download:
            task = DownloadTask(
                task_id=task_id,
                url=url,
                output_dir=str(out_dir),
                format_mode=format_mode,
                extract_audio=extract_audio,
                audio_format=audio_format,
                archive_path=archive,
                ffmpeg_path=ffmpeg_path,
                retries=retries,
                continue_download=continue_download,
                use_ffmpeg_copy_merge=use_ffmpeg_copy_merge,
                cookies_from_browser=cookies_from_browser,
                impersonate=impersonate,
                extra_ydl_opts=merged_extra,
                state=DownloadState.COMPLETED,
                progress={
                    "status": "skipped",
                    "percent": 100.0,
                    "reason": "existing_file",
                    "files": [str(path) for path in existing_files],
                },
            )
            self._tasks[task_id] = task
            self.task_added.emit(task_id)
            self.task_state_changed.emit(task_id, task.state)
            self.task_completed.emit(
                task_id,
                True,
                {
                    "url": url,
                    "reason": "skipped_duplicate_existing_file",
                    "files": [str(path) for path in existing_files],
                },
            )
            self._emit_queue_updated()
            if not self._running and not self._queue:
                self.queue_idle.emit()
            return task_id

        if force_download or (has_download_record and not existing_files):
            archive = None
            merged_extra["overwrites"] = True
            merged_extra["continuedl"] = False
            merged_extra["nopart"] = True

        task = DownloadTask(
            task_id=task_id,
            url=url,
            output_dir=str(out_dir),
            format_mode=format_mode,
            extract_audio=extract_audio,
            audio_format=audio_format,
            archive_path=archive,
            ffmpeg_path=ffmpeg_path,
            retries=retries,
            continue_download=continue_download,
            use_ffmpeg_copy_merge=use_ffmpeg_copy_merge,
            cookies_from_browser=cookies_from_browser,
            impersonate=impersonate,
            extra_ydl_opts=merged_extra,
            task_retry_budget=(self._default_task_retry_budget if task_retry_budget is None else max(0, int(task_retry_budget))),
        )

        self._tasks[task_id] = task
        self._queue.append(task_id)
        self.task_added.emit(task_id)
        self._emit_queue_updated()

        if self._resume_policy and self._resume_policy.enable_partial_cleanup:
            self._resume_policy.cleanup_old_partials()

        self._schedule()
        return task_id

    def pause_task(self, task_id: str) -> bool:
        """대기 또는 진행 중인 작업을 일시정지."""
        task = self._tasks.get(task_id)
        if not task or task.state in (DownloadState.CANCELED, DownloadState.COMPLETED):
            return False

        if task.state == DownloadState.QUEUED:
            self._queue = deque([t for t in self._queue if t != task_id])
            task.state = DownloadState.PAUSED
            self._paused.add(task_id)
            self._resume_after_pause.discard(task_id)
            self.task_state_changed.emit(task_id, task.state)
            self._emit_queue_updated()
            return True

        if task_id in self._running:
            worker = self._workers.get(task_id)
            if worker:
                worker.request_pause()
            task.state = DownloadState.PAUSED
            self._paused.add(task_id)
            self._resume_after_pause.discard(task_id)
            self.task_state_changed.emit(task_id, task.state)
            self._emit_queue_updated()
            return True

        return False

    def resume_task(self, task_id: str) -> bool:
        """Paused 작업을 재개 큐로 반환."""
        task = self._tasks.get(task_id)
        if not task or task.state != DownloadState.PAUSED:
            return False

        self._paused.discard(task_id)
        if task_id in self._running:
            self._resume_after_pause.add(task_id)
            task.state = DownloadState.QUEUED
            self.task_state_changed.emit(task_id, task.state)
            self._emit_queue_updated()
            return True

        self._resume_after_pause.discard(task_id)
        task.state = DownloadState.QUEUED
        if task_id not in self._queue:
            self._queue.append(task_id)
        self.task_state_changed.emit(task_id, task.state)
        self._emit_queue_updated()
        self._schedule()
        return True

    def cancel_task(self, task_id: str) -> bool:
        """RUNNING/QUEUED/PAUSED 작업을 취소."""
        task = self._tasks.get(task_id)
        if not task or task.state in (DownloadState.CANCELED, DownloadState.COMPLETED):
            return False

        if task_id in self._running:
            worker = self._workers.get(task_id)
            if worker:
                worker.request_cancel()
            self._paused.discard(task_id)
            self._resume_after_pause.discard(task_id)
            task.state = DownloadState.CANCELED
            self.task_state_changed.emit(task_id, task.state)
            self._emit_queue_updated()
            return True

        if task_id in self._queue:
            self._queue.remove(task_id)
        self._paused.discard(task_id)
        self._resume_after_pause.discard(task_id)
        task.state = DownloadState.CANCELED
        self.task_state_changed.emit(task_id, task.state)
        self._emit_queue_updated()
        self._schedule()
        return True

    def shutdown(self) -> None:
        """앱 종료 시 진행 중인 작업을 정리한다."""
        task_ids = list(self._running)
        for task_id in task_ids:
            worker = self._workers.get(task_id)
            if worker:
                worker.request_cancel()

        for task_id in task_ids:
            thread = self._threads.get(task_id)
            if thread is not None and thread.isRunning():
                thread.wait(5000)
                if thread.isRunning():
                    thread.requestInterruption()
                    thread.wait(5000)

        for task_id in list(task_ids):
            thread = self._threads.get(task_id)
            if thread is not None and thread.isRunning():
                continue
            self._finish_task(task_id)

        self._emit_queue_updated()

    def remove_task(self, task_id: str) -> bool:
        """대기/완료/실패 항목 제거."""
        task = self._tasks.get(task_id)
        if not task:
            return False

        if task_id in self._running:
            worker = self._workers.get(task_id)
            if worker:
                worker.request_cancel()

            self._queue = deque([t for t in self._queue if t != task_id])
            self._paused.discard(task_id)
            self._resume_after_pause.discard(task_id)
            del self._tasks[task_id]
            self.task_removed.emit(task_id)
            self._emit_queue_updated()
            self._schedule()
            return True

        self._queue = deque([t for t in self._queue if t != task_id])
        self._paused.discard(task_id)
        self._resume_after_pause.discard(task_id)
        del self._tasks[task_id]
        self.task_removed.emit(task_id)
        self._emit_queue_updated()
        self._schedule()
        return True

    def set_max_concurrent(self, value: int) -> None:
        """동시 처리 개수 조절."""
        self.max_concurrent = max(1, int(value))
        self._emit_queue_updated()
        self._schedule()

    def get_task(self, task_id: str) -> DownloadTask | None:
        """ID 기준 작업 조회."""
        return self._tasks.get(task_id)

    def list_tasks(self) -> list[DownloadTask]:
        return list(self._tasks.values())

    def get_summary(self) -> Dict[str, int]:
        """상태별 작업 개수 집계."""
        counts = {
            DownloadState.QUEUED: 0,
            DownloadState.RUNNING: 0,
            DownloadState.PAUSED: 0,
            DownloadState.COMPLETED: 0,
            DownloadState.FAILED: 0,
            DownloadState.CANCELED: 0,
        }
        for task in self._tasks.values():
            counts[task.state] = counts.get(task.state, 0) + 1
        counts["total"] = len(self._tasks)
        return counts

    @Slot()
    def _schedule(self) -> None:
        """병렬 제한을 고려해 대기 큐에서 실행 큐로 이동."""
        while len(self._running) < self.max_concurrent and self._queue:
            task_id = self._queue.popleft()
            task = self._tasks.get(task_id)
            if not task:
                continue
            if task.state != DownloadState.QUEUED or task_id in self._paused:
                continue
            self._start_task(task_id)

        if not self._running and not self._queue:
            self.queue_idle.emit()

        self._emit_queue_updated()

    def _start_task(self, task_id: str) -> None:
        if task_id in self._running:
            return

        task = self._tasks.get(task_id)
        if not task:
            return

        task.state = DownloadState.RUNNING
        self.task_state_changed.emit(task_id, task.state)

        worker = DownloadWorker(
            WorkerConfig(
                task_id=task.task_id,
                url=task.url,
                output_dir=task.output_dir,
                format_mode=task.format_mode,
                extract_audio=task.extract_audio,
                audio_format=task.audio_format,
                archive_path=task.archive_path,
                ffmpeg_path=task.ffmpeg_path,
                retries=task.retries,
                continue_download=task.continue_download,
                use_ffmpeg_copy_merge=task.use_ffmpeg_copy_merge,
                cookies_from_browser=task.cookies_from_browser,
                impersonate=task.impersonate,
                extra_ydl_opts=task.extra_ydl_opts,
            ),
            workspace=str(self.workspace),
        )

        worker.progress_signal.connect(self._on_worker_progress)
        worker.state_signal.connect(self._on_worker_state)
        worker.completed_signal.connect(self._on_worker_completed)
        worker.finished.connect(worker.deleteLater)

        self._workers[task_id] = worker
        self._threads[task_id] = worker
        self._running.add(task_id)
        self._emit_queue_updated()
        worker.start()

    def _finish_task(self, task_id: str) -> None:
        thread = self._threads.pop(task_id, None)
        self._workers.pop(task_id, None)
        self._running.discard(task_id)

        if thread is not None and thread.isRunning():
            thread.wait(2000)

        self._emit_queue_updated()

    @Slot(str, dict)
    def _on_worker_progress(self, task_id: str, data: Dict[str, Any]) -> None:
        task = self._tasks.get(task_id)
        if not task:
            return
        progress = dict(data)
        try:
            previous_percent = float(task.progress.get("percent", 0.0))
            current_percent = float(progress.get("percent", 0.0))
            if current_percent < previous_percent and str(progress.get("status") or "") != "finished":
                progress["percent"] = previous_percent
        except Exception:
            pass

        task.progress = progress
        self.task_progress.emit(task_id, progress)

    @Slot(str, str)
    def _on_worker_state(self, task_id: str, state: str) -> None:
        task = self._tasks.get(task_id)
        if not task:
            return
        if task.state in (DownloadState.COMPLETED, DownloadState.FAILED, DownloadState.CANCELED):
            return
        if task.state == DownloadState.PAUSED and state == DownloadState.RUNNING:
            return
        task.state = state
        self.task_state_changed.emit(task_id, state)
        self._emit_queue_updated()

    def _record_completed_task(self, task: DownloadTask, info: Dict[str, Any]) -> None:
        if not self._resume_policy:
            return

        key = self._build_download_key(
            url=task.url,
            format_mode=task.format_mode,
            extract_audio=task.extract_audio,
            audio_format=task.audio_format,
        )
        self._resume_policy.touch_archive(key)

        files: list[str] = []
        raw_files = info.get("files")
        if isinstance(raw_files, (list, tuple, set)):
            files.extend(str(file) for file in raw_files if str(file or "").strip())
        for value in (
            info.get("filepath"),
            info.get("filename"),
            task.progress.get("filename") if isinstance(task.progress, dict) else None,
        ):
            if str(value or "").strip():
                files.append(str(value))
        self._resume_policy.record_completed_files(key, files)

    @Slot(str, dict)
    def _on_worker_completed(self, task_id: str, payload: Dict[str, Any]) -> None:
        task = self._tasks.get(task_id)
        if not task:
            self._finish_task(task_id)
            return

        status = str(payload.get("status", ""))
        success = bool(payload.get("success"))
        raw_info = payload.get("info", {})
        info = raw_info if isinstance(raw_info, dict) else {}

        if task.state == DownloadState.CANCELED:
            self._paused.discard(task_id)
            self._resume_after_pause.discard(task_id)
            task.progress = {
                **task.progress,
                "status": "canceled",
                "eta": 0,
            }
            self._finish_task(task_id)
            self.task_state_changed.emit(task_id, task.state)
            self.task_completed.emit(task_id, False, info)
            self._emit_queue_updated()
            self._schedule()
            return

        if status == "paused" and task_id in self._resume_after_pause:
            self._resume_after_pause.discard(task_id)
            self._paused.discard(task_id)
            task.state = DownloadState.QUEUED
            if task_id not in self._queue:
                self._queue.append(task_id)
            self._finish_task(task_id)
            self.task_state_changed.emit(task_id, task.state)
            self._emit_queue_updated()
            self._schedule()
            return

        if status == "paused":
            task.state = DownloadState.PAUSED
            self._paused.add(task_id)
            self._resume_after_pause.discard(task_id)
        elif status == "completed":
            task.state = DownloadState.COMPLETED
            self._paused.discard(task_id)
            self._resume_after_pause.discard(task_id)
            task.progress = {
                **task.progress,
                "status": "finished",
                "percent": 100.0,
                "eta": 0,
            }
            self._record_completed_task(task, info)
        elif status == "canceled":
            task.state = DownloadState.CANCELED
            self._paused.discard(task_id)
            self._resume_after_pause.discard(task_id)
        elif success:
            task.state = DownloadState.COMPLETED
            self._paused.discard(task_id)
            self._resume_after_pause.discard(task_id)
            task.progress = {
                **task.progress,
                "status": "finished",
                "percent": 100.0,
                "eta": 0,
            }
            self._record_completed_task(task, info)
        else:
            if task.task_retry_budget > 0:
                task.task_retry_budget -= 1
                task.state = DownloadState.QUEUED
                self._paused.discard(task_id)
                self._resume_after_pause.discard(task_id)
                self._queue.append(task_id)
                self.task_state_changed.emit(task_id, task.state)
                self._emit_queue_updated()
                self._finish_task(task_id)
                self._schedule()
                return

            task.state = DownloadState.FAILED
            self._paused.discard(task_id)
            self._resume_after_pause.discard(task_id)

        self._finish_task(task_id)
        self.task_state_changed.emit(task_id, task.state)
        if task.state == DownloadState.FAILED:
            self.task_error.emit(task_id, str(info.get("reason") or "unknown"))
        self.task_completed.emit(task_id, success and task.state == DownloadState.COMPLETED, info)
        self._emit_queue_updated()
        self._schedule()

    def _emit_queue_updated(self) -> None:
        """UI 동기화를 위한 전체 큐 스냅샷 이벤트."""
        self.queue_updated.emit(
            {
                "tasks": [
                    {
                        "task_id": t.task_id,
                        "url": t.url,
                        "state": t.state,
                        "progress": t.progress,
                        "output_dir": t.output_dir,
                        "extract_audio": t.extract_audio,
                        "audio_format": t.audio_format,
                    }
                    for t in self._tasks.values()
                ],
                "summary": self.get_summary(),
            }
        )

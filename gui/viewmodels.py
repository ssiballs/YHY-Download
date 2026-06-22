"""UI와 도메인 상태 중간 연결 모델.\n\n- QueueManager의 signal을 받아서 UI가 바로 바인딩 가능한 형태로 노출\n- 메인 스레드에서만 UI 데이터 모델 변경을 수행\n"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict
from PySide6.QtCore import QObject, Signal, Slot


@dataclass
class TaskViewModel:
    task_id: str
    url: str
    output_dir: str
    state: str = "Queued"
    progress: Dict[str, Any] = field(default_factory=dict)
    title: str | None = None
    format_mode: str | None = None
    extract_audio: bool = False


class QueueViewModel(QObject):
    """QueueManager의 이벤트를 UI 렌더링용 상태로 동기화한다."""

    task_added = Signal(str)
    task_removed = Signal(str)
    task_state = Signal(str, str)
    task_progress = Signal(str, dict)
    task_completed = Signal(str, bool, dict)
    task_error = Signal(str, str)
    queue_idle = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._items: dict[str, TaskViewModel] = {}

    def add_or_update(self, item: TaskViewModel) -> None:
        self._items[item.task_id] = item
        self.task_added.emit(item.task_id)

    @Slot(str, str)
    def on_task_state(self, task_id: str, state: str) -> None:
        vm = self._items.get(task_id)
        if not vm:
            return
        vm.state = state
        self.task_state.emit(task_id, state)

    @Slot(str, dict)
    def on_task_progress(self, task_id: str, data: Dict[str, Any]) -> None:
        vm = self._items.get(task_id)
        if not vm:
            return
        vm.progress = data
        self.task_progress.emit(task_id, data)

    @Slot(str, bool, dict)
    def on_task_completed(self, task_id: str, success: bool, info: Dict[str, Any]) -> None:
        if task_id in self._items:
            self.task_completed.emit(task_id, success, info)

    @Slot(str, str)
    def on_task_error(self, task_id: str, message: str) -> None:
        self.task_error.emit(task_id, message)

    @Slot()
    def on_queue_idle(self) -> None:
        self.queue_idle.emit()

    def remove(self, task_id: str) -> bool:
        if task_id in self._items:
            del self._items[task_id]
            self.task_removed.emit(task_id)
            return True
        return False

    def get(self, task_id: str) -> TaskViewModel | None:
        return self._items.get(task_id)

    def list_items(self) -> list[TaskViewModel]:
        return list(self._items.values())

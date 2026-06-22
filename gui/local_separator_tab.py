"""Independent local file separation tab."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QUrl, Slot
from PySide6.QtGui import QDesktopServices, QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.config import AppConfig
from gui.local_separator_worker import LocalSeparatorWorker, LocalSeparatorWorkerConfig


class LocalSeparatorTab(QWidget):
    """Local-only ffmpeg separation UI."""

    def __init__(self, config: AppConfig, logger=None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.logger = logger
        self.worker: LocalSeparatorWorker | None = None
        self._busy = False

        self.setAcceptDrops(True)

        self._build_ui()
        self._set_busy(False)

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(14)

        input_card = QFrame()
        input_card.setObjectName("panelCard")
        input_card.setAcceptDrops(True)
        input_card.installEventFilter(self)
        input_layout = QVBoxLayout(input_card)
        input_layout.setContentsMargins(18, 18, 18, 18)
        input_layout.setSpacing(12)

        title = QLabel("로컬 파일 분리")
        title.setObjectName("sectionTitle")
        hint = QLabel("PC에 이미 있는 영상 파일에서 오디오 파일과 무음 영상을 생성합니다.")
        hint.setObjectName("hintLabel")

        file_row = QHBoxLayout()
        file_row.setSpacing(10)
        self.input_file_edit = QLineEdit()
        self.input_file_edit.setAcceptDrops(True)
        self.input_file_edit.installEventFilter(self)
        self.input_file_edit.setReadOnly(True)
        self.input_file_edit.setPlaceholderText("분리할 영상 파일을 선택하세요")
        self.input_file_edit.setMinimumHeight(46)
        self.choose_file_btn = QPushButton("파일 선택")
        self.choose_file_btn.setObjectName("ghostButton")
        self.choose_file_btn.setMinimumHeight(46)
        self.choose_file_btn.clicked.connect(self._choose_file)
        file_row.addWidget(self.input_file_edit, 1)
        file_row.addWidget(self.choose_file_btn, 0)

        output_row = QHBoxLayout()
        output_row.setSpacing(10)
        self.output_dir_edit = QLineEdit(str(Path(self.config.default_output_dir).expanduser()))
        self.output_dir_edit.setReadOnly(True)
        self.output_dir_edit.setMinimumHeight(46)
        self.choose_output_btn = QPushButton("저장 위치")
        self.choose_output_btn.setObjectName("ghostButton")
        self.choose_output_btn.setMinimumHeight(46)
        self.choose_output_btn.clicked.connect(self._choose_output_dir)
        output_row.addWidget(self.output_dir_edit, 1)
        output_row.addWidget(self.choose_output_btn, 0)

        option_row = QHBoxLayout()
        option_row.setSpacing(12)
        self.extract_audio_check = QCheckBox("오디오 추출")
        self.extract_audio_check.setChecked(True)
        self.video_only_check = QCheckBox("무음 영상 생성")
        self.video_only_check.setChecked(True)
        self.audio_format_combo = QComboBox()
        self.audio_format_combo.addItems(["m4a", "mp3", "wav", "flac"])
        self.audio_format_combo.setMinimumHeight(46)
        self.audio_format_combo.setMinimumWidth(120)
        option_row.addWidget(self.extract_audio_check, 0)
        option_row.addWidget(self.video_only_check, 0)
        option_row.addWidget(QLabel("오디오 형식"), 0)
        option_row.addWidget(self.audio_format_combo, 0)
        option_row.addStretch(1)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self.start_btn = QPushButton("분리 시작")
        self.start_btn.setObjectName("primaryButton")
        self.start_btn.setMinimumHeight(46)
        self.start_btn.clicked.connect(self._start)
        self.cancel_btn = QPushButton("중지")
        self.cancel_btn.setObjectName("secondaryButton")
        self.cancel_btn.setMinimumHeight(46)
        self.cancel_btn.clicked.connect(self._cancel)
        self.open_output_btn = QPushButton("폴더 열기")
        self.open_output_btn.setObjectName("ghostButton")
        self.open_output_btn.setMinimumHeight(46)
        self.open_output_btn.clicked.connect(self._open_output_dir)
        action_row.addStretch(1)
        action_row.addWidget(self.start_btn, 0)
        action_row.addWidget(self.cancel_btn, 0)
        action_row.addWidget(self.open_output_btn, 0)

        input_layout.addWidget(title)
        input_layout.addWidget(hint)
        input_layout.addLayout(file_row)
        input_layout.addLayout(output_row)
        input_layout.addLayout(option_row)
        input_layout.addLayout(action_row)

        log_card = QFrame()
        log_card.setObjectName("panelCard")
        log_card.setAcceptDrops(True)
        log_card.installEventFilter(self)
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(18, 18, 18, 18)
        log_layout.setSpacing(10)

        log_title_row = QHBoxLayout()
        log_title = QLabel("작업 로그")
        log_title.setObjectName("sectionTitle")
        self.status_label = QLabel("대기 중")
        self.status_label.setObjectName("hintLabel")
        log_title_row.addWidget(log_title)
        log_title_row.addStretch(1)
        log_title_row.addWidget(self.status_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)

        self.log_edit = QTextEdit()
        self.log_edit.setAcceptDrops(True)
        self.log_edit.installEventFilter(self)
        self.log_edit.setReadOnly(True)
        self.log_edit.setMinimumHeight(260)

        log_layout.addLayout(log_title_row)
        log_layout.addWidget(self.progress_bar)
        log_layout.addWidget(self.log_edit, 1)

        root_layout.addWidget(input_card, 0)
        root_layout.addWidget(log_card, 1)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._busy:
            event.ignore()
            return
        if self._first_dropped_local_file(event.mimeData()) is None:
            event.ignore()
            return
        event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        self.dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if self._busy:
            event.ignore()
            return
        path = self._first_dropped_local_file(event.mimeData())
        if path is None:
            event.ignore()
            return
        self._set_input_file(path)
        event.acceptProposedAction()

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove):
            if self._busy or self._first_dropped_local_file(event.mimeData()) is None:
                event.ignore()
                return False
            event.acceptProposedAction()
            return True
        if event.type() == QEvent.Type.Drop:
            if self._busy:
                event.ignore()
                return False
            path = self._first_dropped_local_file(event.mimeData())
            if path is None:
                event.ignore()
                return False
            self._set_input_file(path)
            event.acceptProposedAction()
            return True
        return super().eventFilter(watched, event)

    def _first_dropped_local_file(self, mime_data) -> str | None:
        if mime_data is None or not mime_data.hasUrls():
            return None
        for url in mime_data.urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.is_file():
                return str(path)
        return None

    def _set_input_file(self, path: str) -> None:
        self.input_file_edit.setText(path)
        if not self.output_dir_edit.text().strip():
            self.output_dir_edit.setText(str(Path(path).parent))
        self.status_label.setText("파일 선택됨")

    @Slot()
    def _choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "분리할 영상 파일 선택",
            str(Path.home()),
            "Media files (*.mp4 *.mov *.mkv *.webm *.avi *.m4v);;All files (*.*)",
        )
        if path:
            self._set_input_file(path)

    @Slot()
    def _choose_output_dir(self) -> None:
        initial = self.output_dir_edit.text().strip() or str(Path(self.config.default_output_dir).expanduser())
        path = QFileDialog.getExistingDirectory(self, "저장 위치 선택", initial)
        if path:
            self.output_dir_edit.setText(path)

    @Slot()
    def _start(self) -> None:
        input_file = self.input_file_edit.text().strip()
        output_dir = self.output_dir_edit.text().strip()
        if not input_file:
            QMessageBox.warning(self, "입력 필요", "분리할 영상 파일을 선택하세요.")
            return
        if not output_dir:
            QMessageBox.warning(self, "저장 위치 필요", "저장 위치를 선택하세요.")
            return
        if not self.extract_audio_check.isChecked() and not self.video_only_check.isChecked():
            QMessageBox.warning(self, "작업 선택 필요", "오디오 추출 또는 무음 영상 생성 중 하나 이상 선택하세요.")
            return

        self.log_edit.clear()
        self._append_log("로컬 파일 분리 시작")
        self._append_log(f"입력 파일: {input_file}")
        self._append_log(f"저장 위치: {output_dir}")
        self._set_busy(True)

        self.worker = LocalSeparatorWorker(
            LocalSeparatorWorkerConfig(
                input_file=input_file,
                output_dir=output_dir,
                ffmpeg_path=self.config.ffmpeg_path,
                extract_audio=self.extract_audio_check.isChecked(),
                create_video_only=self.video_only_check.isChecked(),
                audio_format=self.audio_format_combo.currentText(),
            ),
            self,
        )
        self.worker.log_signal.connect(self._append_log)
        self.worker.completed_signal.connect(self._on_completed)
        self.worker.error_signal.connect(self._on_error)
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.start()

    @Slot()
    def _cancel(self) -> None:
        if self.worker is not None:
            self.worker.request_cancel()

    @Slot(str)
    def _append_log(self, message: str) -> None:
        self.log_edit.append(message)
        if self.logger is not None:
            try:
                self.logger.info("[local-separator] %s", message)
            except Exception:
                pass

    @Slot(dict)
    def _on_completed(self, payload: dict[str, Any]) -> None:
        self._append_log("완료")
        for output in payload.get("output_files", []):
            self._append_log(f"생성됨: {output}")
        self.status_label.setText("완료")
        self._set_busy(False)
        QMessageBox.information(self, "완료", "로컬 파일 분리가 완료되었습니다.")

    @Slot(str)
    def _on_error(self, message: str) -> None:
        self._append_log(message)
        self.status_label.setText("실패")
        self._set_busy(False)
        QMessageBox.warning(self, "실패", message)

    @Slot()
    def _on_worker_finished(self) -> None:
        self.worker = None
        if self.start_btn.isEnabled():
            return
        self._set_busy(False)

    @Slot()
    def _open_output_dir(self) -> None:
        path = Path(self.output_dir_edit.text().strip()).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in (
            self.choose_file_btn,
            self.choose_output_btn,
            self.extract_audio_check,
            self.video_only_check,
            self.audio_format_combo,
            self.start_btn,
            self.open_output_btn,
        ):
            widget.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)
        self.progress_bar.setVisible(busy)
        self.status_label.setText("작업 중" if busy else self.status_label.text())

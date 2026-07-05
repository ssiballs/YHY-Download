"""YHY-Download main window."""
from __future__ import annotations

from pathlib import Path
import time
from typing import Any, Dict, Iterable

from PySide6.QtCore import Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.config import AppConfig
from core.playlist import is_youtube_playlist_url, playlist_folder_name
from core.queue_manager import QueueManager
from core.resume_policy import ResumePolicy
from gui.local_separator_tab import LocalSeparatorTab
from gui.workers import FormatProbeConfig, FormatProbeWorker, PlaylistProbeConfig, PlaylistProbeWorker

COOKIE_EXPORT_GUIDE_URL = (
    "https://chromewebstore.google.com/detail/get-cookiestxt-locally/"
    "cclelndahbckbenkjhflpdbgdldlbecc"
)
INSTAGRAM_COOKIE_NAMES = {"sessionid", "csrftoken", "ds_user_id", "ig_did"}


class PlaylistPreviewDialog(QDialog):
    """재생목록 추가 범위와 개별 영상을 선택하는 미리보기 창."""

    def __init__(self, payload: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.payload = payload
        self.action = ""
        raw_entries = payload.get("entries") if isinstance(payload.get("entries"), list) else []
        self.entries = [entry for entry in raw_entries if isinstance(entry, dict)]
        self.setWindowTitle("재생목록 가져오기")
        self.resize(680, 520)

        count = len(self.entries)
        total_count = int(payload.get("total_count") or count)
        title = str(payload.get("title") or "YouTube Playlist")
        is_dynamic = bool(payload.get("is_dynamic"))
        limit_applied = bool(payload.get("limit_applied"))
        max_items = payload.get("max_items")
        available_count = len([entry for entry in self.entries if self._entry_is_available(entry)])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        title_label = QLabel(title)
        title_label.setObjectName("sectionTitle")
        layout.addWidget(title_label)

        count_text = f"가져온 항목 {count}개 · 등록 가능 {available_count}개"
        if total_count != count:
            count_text += f" / 전체 {total_count}개"
        if is_dynamic:
            count_text += " · Mix/동적 재생목록"
        if limit_applied and max_items:
            count_text += f" · 최대 {max_items}개 제한 적용"
        layout.addWidget(QLabel(count_text))

        self.selection_label = QLabel(self)
        layout.addWidget(self.selection_label)

        self.entry_table = QTableWidget(count, 5, self)
        self.entry_table.setHorizontalHeaderLabels(["선택", "번호", "상태", "제목", "URL"])
        self.entry_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.entry_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.entry_table.setAlternatingRowColors(True)
        self.entry_table.verticalHeader().setVisible(False)
        table_header = self.entry_table.horizontalHeader()
        table_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        table_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        table_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        table_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        for row, item in enumerate(self.entries):
            is_available = self._entry_is_available(item)
            checked_item = QTableWidgetItem()
            check_flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable
            if is_available:
                check_flags |= Qt.ItemFlag.ItemIsEnabled
            checked_item.setFlags(check_flags)
            checked_item.setCheckState(Qt.CheckState.Checked if is_available else Qt.CheckState.Unchecked)
            checked_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            index_item = QTableWidgetItem(str(item.get("index") or row + 1))
            index_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            status_item = QTableWidgetItem(self._entry_status_text(item))
            title_item = QTableWidgetItem(str(item.get("title") or item.get("url") or "제목 없음"))
            url_item = QTableWidgetItem(str(item.get("url") or "-"))

            if not is_available:
                disabled_brush = QBrush(QColor("#8a939b"))
                for table_item in (checked_item, index_item, status_item, title_item, url_item):
                    table_item.setForeground(disabled_brush)

            self.entry_table.setItem(row, 0, checked_item)
            self.entry_table.setItem(row, 1, index_item)
            self.entry_table.setItem(row, 2, status_item)
            self.entry_table.setItem(row, 3, title_item)
            self.entry_table.setItem(row, 4, url_item)
        self.entry_table.itemChanged.connect(self._update_selection_label)
        layout.addWidget(self.entry_table, 1)

        selection_row = QHBoxLayout()
        selection_row.setSpacing(8)
        select_all_btn = QPushButton("전체 선택", self)
        select_all_btn.clicked.connect(self._select_all_entries)
        clear_btn = QPushButton("선택 해제", self)
        clear_btn.clicked.connect(self._clear_entry_selection)
        for button in (select_all_btn, clear_btn):
            button.setMinimumHeight(34)
            button.setEnabled(available_count > 0)
            selection_row.addWidget(button)
        selection_row.addStretch(1)
        layout.addLayout(selection_row)

        range_row = QHBoxLayout()
        range_row.setSpacing(8)
        range_row.addWidget(QLabel("범위"))
        self.start_spin = QSpinBox(self)
        self.start_spin.setRange(1, max(1, count))
        self.start_spin.setValue(1)
        self.end_spin = QSpinBox(self)
        self.end_spin.setRange(1, max(1, count))
        self.end_spin.setValue(max(1, count))
        self.start_spin.valueChanged.connect(self._sync_range)
        self.end_spin.valueChanged.connect(self._sync_range)
        range_row.addWidget(self.start_spin)
        range_row.addWidget(QLabel("부터"))
        range_row.addWidget(self.end_spin)
        range_row.addWidget(QLabel("까지"))
        range_row.addStretch(1)
        layout.addLayout(range_row)

        action_row = QHBoxLayout()
        action_row.addStretch(1)
        add_all_btn = QPushButton("전체 추가", self)
        add_all_btn.setObjectName("primaryButton")
        add_all_btn.clicked.connect(self._accept_all)
        add_selected_btn = QPushButton("선택 추가", self)
        add_selected_btn.setObjectName("secondaryButton")
        add_selected_btn.clicked.connect(self._accept_selected)
        add_range_btn = QPushButton("범위 추가", self)
        add_range_btn.setObjectName("secondaryButton")
        add_range_btn.clicked.connect(self._accept_range)
        cancel_btn = QPushButton("취소", self)
        cancel_btn.clicked.connect(self.reject)
        for button in (add_all_btn, add_selected_btn, add_range_btn, cancel_btn):
            button.setMinimumHeight(38)
            button.setEnabled(available_count > 0 or button is cancel_btn)
            action_row.addWidget(button)
        layout.addLayout(action_row)
        self._update_selection_label()

    def _entry_is_available(self, entry: dict[str, Any]) -> bool:
        return bool(entry.get("available", bool(entry.get("url"))) and entry.get("url"))

    def _entry_status_text(self, entry: dict[str, Any]) -> str:
        if not self._entry_is_available(entry):
            reason = str(entry.get("skip_reason") or "등록할 수 없음").strip()
            return f"등록 불가: {reason}"
        warning = str(entry.get("warning") or "").strip()
        if warning:
            return warning
        return "등록 가능"

    def _sync_range(self) -> None:
        if self.start_spin.value() > self.end_spin.value():
            sender = self.sender()
            if sender is self.start_spin:
                self.end_spin.setValue(self.start_spin.value())
            else:
                self.start_spin.setValue(self.end_spin.value())

    def _update_selection_label(self) -> None:
        checked = len(self._selected_table_entries())
        available = len([entry for entry in self.entries if self._entry_is_available(entry)])
        total = len(self.entries)
        self.selection_label.setText(f"선택된 영상 {checked}개 / 등록 가능 {available}개 / 전체 {total}개")

    def _set_all_entries_checked(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.entry_table.blockSignals(True)
        try:
            for row in range(self.entry_table.rowCount()):
                item = self.entry_table.item(row, 0)
                if item is not None and (not checked or self._entry_is_available(self.entries[row])):
                    item.setCheckState(state)
        finally:
            self.entry_table.blockSignals(False)
        self._update_selection_label()

    def _select_all_entries(self) -> None:
        self._set_all_entries_checked(True)

    def _clear_entry_selection(self) -> None:
        self._set_all_entries_checked(False)

    def _selected_table_entries(self) -> list[dict[str, Any]]:
        selected: list[dict[str, Any]] = []
        for row, entry in enumerate(self.entries):
            item = self.entry_table.item(row, 0)
            if (
                item is not None
                and item.checkState() == Qt.CheckState.Checked
                and self._entry_is_available(entry)
            ):
                selected.append(entry)
        return selected

    def _accept_all(self) -> None:
        self.action = "all"
        self.accept()

    def _accept_selected(self) -> None:
        self.action = "selected"
        self.accept()

    def _accept_range(self) -> None:
        self.action = "range"
        self.accept()

    def selected_range(self) -> tuple[int, int]:
        if self.action == "all":
            entries = self.payload.get("entries") if isinstance(self.payload.get("entries"), list) else []
            return 1, max(1, len(entries))
        return self.start_spin.value(), self.end_spin.value()

    def selected_entries(self) -> list[dict[str, Any]]:
        if self.action == "selected":
            return self._selected_table_entries()
        if self.action == "range":
            start, end = self.selected_range()
            start_idx = max(0, min(len(self.entries), int(start) - 1))
            end_idx = max(start_idx, min(len(self.entries), int(end)))
            return list(self.entries[start_idx:end_idx])
        if self.action == "all":
            return list(self.entries)
        return [entry for entry in self.entries if self._entry_is_available(entry)]


class MainWindow(QMainWindow):
    """큐 상태 렌더링과 입력 제어를 담당하는 메인 창."""

    COL_URL = 0
    COL_STATE = 1
    COL_PROGRESS = 2
    COL_SPEED = 3
    COL_ETA = 4

    PRESET_VIDEO = "영상 다운로드"
    PRESET_MP3 = "음원 추출 (MP3)"

    def __init__(self, config: AppConfig, logger, resume_policy: ResumePolicy | None = None) -> None:
        super().__init__()
        self.config = config
        self.logger = logger
        self.queue = QueueManager(
            workspace=config.workspace,
            max_concurrent=config.policy.max_concurrent,
            default_output_dir=config.default_output_dir,
            skip_duplicate=config.archive.enabled,
            default_ydl_opts=config.policy.default_ydl_opts(),
            resume_policy=resume_policy,
        )

        self._task_row: dict[str, int] = {}
        self._task_output_dir: dict[str, str] = {}
        self._task_errors: dict[str, str] = {}
        self._quality_cache: dict[str, list[dict[str, Any]]] = {"video": [], "audio": []}
        self._format_probe_worker: FormatProbeWorker | None = None
        self._stale_format_probe_workers: list[FormatProbeWorker] = []
        self._playlist_probe_worker: PlaylistProbeWorker | None = None
        self._playlist_groups: dict[str, dict[str, Any]] = {}
        self._config_path = Path.home() / ".yhy-download" / "config.json"
        self._last_url = ""
        self._last_playlist_url = ""
        self._probed_url = ""
        self._last_progress_ui_update: dict[str, float] = {}
        self._last_progress_ui_value: dict[str, int] = {}
        self._quality_probe_timeout_ms = 25000

        self.setWindowTitle("YHY-Download")
        self.resize(config.ui.min_window_width, config.ui.min_window_height)
        self.setMinimumSize(config.ui.min_window_width, config.ui.min_window_height)

        self._build_ui()
        self._bind_signals()
        self._reset_quality_combo()
        self._refresh_from_tasks(self.queue.list_tasks())

    def _build_ui(self) -> None:
        root = QWidget(self)
        root.setObjectName("appRoot")
        self.setCentralWidget(root)

        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(18, 18, 18, 18)
        root_layout.setSpacing(14)

        title_label = QLabel("YHY Download")
        title_label.setObjectName("titleLabel")
        subtitle_label = QLabel("링크를 붙여 넣고, 영상 해상도나 음원 품질을 고른 뒤 바로 추가하세요.")
        subtitle_label.setObjectName("subtitleLabel")

        root_layout.addWidget(title_label)
        root_layout.addWidget(subtitle_label)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("mainTabs")

        download_tab = QWidget()
        download_layout = QVBoxLayout(download_tab)
        download_layout.setContentsMargins(0, 0, 0, 0)
        download_layout.setSpacing(14)
        self._build_controls(download_layout)
        self._build_queue_table(download_layout)

        self.local_separator_tab = LocalSeparatorTab(self.config, self.logger)
        self.tabs.addTab(download_tab, "링크 다운로드")
        self.tabs.addTab(self.local_separator_tab, "로컬 파일 분리")
        root_layout.addWidget(self.tabs, 1)

        self._apply_theme()

        self.url_input.textChanged.connect(self._on_url_changed)
        self.url_input.editingFinished.connect(self._on_url_editing_finished)

    def _build_controls(self, root_layout: QVBoxLayout) -> None:
        control_card = QFrame()
        control_card.setObjectName("panelCard")
        control_layout = QVBoxLayout(control_card)
        control_layout.setContentsMargins(18, 18, 18, 18)
        control_layout.setSpacing(12)

        control_title = QLabel("새 작업")
        control_title.setObjectName("sectionTitle")

        self.url_input = QLineEdit()
        self.url_input.setObjectName("urlInput")
        self.url_input.setPlaceholderText("YouTube / Instagram / TikTok URL을 붙여 넣으세요")
        self.url_input.setClearButtonEnabled(True)
        self.url_input.setMinimumHeight(58)

        option_row = QHBoxLayout()
        option_row.setSpacing(10)

        self.preset_combo = QComboBox()
        self.preset_combo.addItem(self.PRESET_VIDEO)
        self.preset_combo.addItem(self.PRESET_MP3)
        self.preset_combo.currentTextChanged.connect(self._on_mode_changed)
        self.preset_combo.setMinimumWidth(170)

        self.quality_combo = QComboBox()
        self.quality_combo.setMinimumWidth(360)

        output_row = QHBoxLayout()
        output_row.setSpacing(10)

        self.output_dir_input = QLineEdit(str(Path(self.config.default_output_dir).expanduser()))
        self.output_dir_input.setReadOnly(True)
        self.output_dir_input.setMinimumHeight(42)

        self.choose_folder_btn = QPushButton("저장 위치")
        self.choose_folder_btn.setObjectName("ghostButton")
        self.choose_folder_btn.clicked.connect(self._on_browse_output_folder)

        self.cookie_combo = QComboBox()
        self.cookie_combo.addItem("쿠키 사용 안 함", None)
        self.cookie_combo.addItem("Chrome 쿠키", ("chrome",))
        self.cookie_combo.addItem("Edge 쿠키", ("edge",))
        self.cookie_combo.addItem("Firefox 쿠키", ("firefox",))
        self.cookie_combo.setMinimumWidth(150)

        output_row.addWidget(self.output_dir_input, 1)
        output_row.addWidget(self.choose_folder_btn, 0)
        output_row.addWidget(self.cookie_combo, 0)

        cookie_file_row = QHBoxLayout()
        cookie_file_row.setSpacing(10)
        self.cookie_file_input = QLineEdit()
        self.cookie_file_input.setReadOnly(True)
        self.cookie_file_input.setPlaceholderText("cookies.txt")
        self.cookie_file_input.setMinimumHeight(42)
        self.cookie_file_input.textChanged.connect(self._update_cookie_file_status)

        self.choose_cookie_file_btn = QPushButton("cookies.txt")
        self.choose_cookie_file_btn.setObjectName("ghostButton")
        self.choose_cookie_file_btn.clicked.connect(self._on_browse_cookie_file)

        self.clear_cookie_file_btn = QPushButton("clear")
        self.clear_cookie_file_btn.setObjectName("ghostButton")
        self.clear_cookie_file_btn.clicked.connect(self._on_clear_cookie_file)

        self.cookie_help_btn = QPushButton("guide")
        self.cookie_help_btn.setObjectName("ghostButton")
        self.cookie_help_btn.clicked.connect(self._on_open_cookie_guide)

        cookie_file_row.addWidget(self.cookie_file_input, 1)
        cookie_file_row.addWidget(self.choose_cookie_file_btn, 0)
        cookie_file_row.addWidget(self.clear_cookie_file_btn, 0)
        cookie_file_row.addWidget(self.cookie_help_btn, 0)

        self.cookie_file_status_label = QLabel("cookies.txt not selected")
        self.cookie_file_status_label.setObjectName("hintLabel")

        self.refresh_quality_btn = QPushButton("품질 조회")
        self.refresh_quality_btn.setObjectName("ghostButton")
        self.refresh_quality_btn.clicked.connect(self._on_refresh_quality)
        self.refresh_quality_btn.setEnabled(False)

        self.import_playlist_btn = QPushButton("재생목록 가져오기")
        self.import_playlist_btn.setObjectName("ghostButton")
        self.import_playlist_btn.clicked.connect(self._on_import_playlist)
        self.import_playlist_btn.setEnabled(False)

        self.add_btn = QPushButton("다운로드 추가")
        self.add_btn.setObjectName("primaryButton")
        self.add_btn.clicked.connect(self._on_add_task)

        self.open_folder_btn = QPushButton("폴더 열기")
        self.open_folder_btn.setObjectName("secondaryButton")
        self.open_folder_btn.clicked.connect(self._on_open_output_folder)

        for widget in (
            self.preset_combo,
            self.quality_combo,
            self.choose_folder_btn,
            self.cookie_combo,
            self.choose_cookie_file_btn,
            self.clear_cookie_file_btn,
            self.cookie_help_btn,
            self.refresh_quality_btn,
            self.import_playlist_btn,
            self.add_btn,
            self.open_folder_btn,
        ):
            widget.setMinimumHeight(46)

        option_row.addWidget(self.preset_combo, 0)
        option_row.addWidget(self.quality_combo, 1)
        option_row.addWidget(self.refresh_quality_btn, 0)
        option_row.addWidget(self.import_playlist_btn, 0)
        option_row.addWidget(self.add_btn, 0)
        option_row.addWidget(self.open_folder_btn, 0)

        self.quality_hint_label = QLabel("URL 입력 후 엔터를 누르거나 품질 조회 버튼을 눌러 목록을 불러오세요.")
        self.quality_hint_label.setObjectName("hintLabel")

        control_layout.addWidget(control_title)
        control_layout.addWidget(self.url_input)
        control_layout.addLayout(output_row)
        control_layout.addLayout(cookie_file_row)
        control_layout.addWidget(self.cookie_file_status_label)
        control_layout.addLayout(option_row)
        control_layout.addWidget(self.quality_hint_label)
        root_layout.addWidget(control_card)

    def _build_queue_table(self, root_layout: QVBoxLayout) -> None:
        table_card = QFrame()
        table_card.setObjectName("panelCard")
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(18, 18, 18, 18)
        table_layout.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)

        queue_title = QLabel("다운로드 큐")
        queue_title.setObjectName("sectionTitle")
        self.queue_caption_label = QLabel("작업이 없습니다.")
        self.queue_caption_label.setObjectName("hintLabel")
        self.playlist_group_label = QLabel("")
        self.playlist_group_label.setObjectName("hintLabel")
        self.playlist_group_label.setWordWrap(True)
        self.playlist_group_label.setVisible(False)

        self.detail_task_btn = QPushButton("상세")
        self.detail_task_btn.setObjectName("ghostButton")
        self.detail_task_btn.clicked.connect(self._on_show_selected_task_details)

        self.pause_task_btn = QPushButton("일시정지")
        self.pause_task_btn.setObjectName("ghostButton")
        self.pause_task_btn.clicked.connect(self._on_pause_selected_task)

        self.resume_task_btn = QPushButton("재개")
        self.resume_task_btn.setObjectName("ghostButton")
        self.resume_task_btn.clicked.connect(self._on_resume_selected_task)

        self.cancel_task_btn = QPushButton("취소")
        self.cancel_task_btn.setObjectName("secondaryButton")
        self.cancel_task_btn.clicked.connect(self._on_cancel_selected_task)

        self.remove_task_btn = QPushButton("삭제")
        self.remove_task_btn.setObjectName("dangerButton")
        self.remove_task_btn.clicked.connect(self._on_remove_selected_task)

        for button in (
            self.detail_task_btn,
            self.pause_task_btn,
            self.resume_task_btn,
            self.cancel_task_btn,
            self.remove_task_btn,
        ):
            button.setMinimumHeight(36)
            button.setEnabled(False)

        header_row.addWidget(queue_title)
        header_row.addStretch(1)
        header_row.addWidget(self.queue_caption_label)
        header_row.addWidget(self.detail_task_btn)
        header_row.addWidget(self.pause_task_btn)
        header_row.addWidget(self.resume_task_btn)
        header_row.addWidget(self.cancel_task_btn)
        header_row.addWidget(self.remove_task_btn)

        self.table = QTableWidget(0, 5)
        self.table.setObjectName("queueTable")
        self.table.setHorizontalHeaderLabels(["주소", "상태", "진행률", "속도", "남은 시간"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        self.table.itemDoubleClicked.connect(lambda _item: self._on_show_selected_task_details())
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.table.verticalHeader().setDefaultSectionSize(50)

        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(self.COL_URL, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_STATE, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(self.COL_PROGRESS, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(self.COL_SPEED, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(self.COL_ETA, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(self.COL_STATE, 86)
        self.table.setColumnWidth(self.COL_PROGRESS, 170)
        self.table.setColumnWidth(self.COL_SPEED, 120)
        self.table.setColumnWidth(self.COL_ETA, 96)

        table_layout.addLayout(header_row)
        table_layout.addWidget(self.playlist_group_label)
        table_layout.addWidget(self.table)
        root_layout.addWidget(table_card, 1)

    def _apply_theme(self) -> None:
        self.setStyleSheet(
            """
            QWidget#appRoot {
                background: #f3f5f7;
                color: #1b2733;
                font-family: "Pretendard", "Segoe UI Variable Text", "Malgun Gothic";
                font-size: 13px;
            }
            QLabel#titleLabel {
                font-size: 28px;
                font-weight: 700;
                color: #12253a;
                font-family: "Segoe UI Variable Display", "Pretendard", "Malgun Gothic";
            }
            QLabel#subtitleLabel {
                color: #66737f;
                font-size: 13px;
                margin-bottom: 2px;
            }
            QLabel#sectionTitle {
                font-size: 18px;
                font-weight: 700;
                color: #12253a;
                font-family: "Segoe UI Variable Display", "Pretendard", "Malgun Gothic";
            }
            QLabel#hintLabel {
                color: #687580;
                font-size: 12px;
            }
            QTabWidget#mainTabs::pane {
                border: none;
                background: transparent;
            }
            QTabBar::tab {
                background: #e8eef3;
                color: #405262;
                border: 1px solid #d5dee6;
                border-radius: 10px;
                padding: 10px 18px;
                margin-right: 8px;
                font-weight: 700;
            }
            QTabBar::tab:selected {
                background: #0f766e;
                color: #ffffff;
                border-color: #0f766e;
            }
            QFrame#panelCard {
                background: #ffffff;
                border: 1px solid #dce3ea;
                border-radius: 18px;
            }
            QLineEdit, QComboBox {
                background: #ffffff;
                color: #152432;
                border: 1px solid #cfd8df;
                border-radius: 12px;
                padding: 0 14px;
                selection-background-color: #0f766e;
                selection-color: #ffffff;
            }
            QLineEdit:focus, QComboBox:focus {
                border: 2px solid #0f766e;
            }
            QLineEdit#urlInput {
                font-size: 15px;
                padding: 0 18px;
            }
            QTextEdit {
                background: #fbfcfd;
                color: #152432;
                border: 1px solid #dce3ea;
                border-radius: 12px;
                padding: 10px;
                selection-background-color: #0f766e;
                selection-color: #ffffff;
            }
            QPushButton {
                border-radius: 12px;
                padding: 0 18px;
                font-weight: 700;
                border: 1px solid transparent;
            }
            QPushButton#primaryButton {
                background: #0f766e;
                color: #ffffff;
            }
            QPushButton#primaryButton:hover {
                background: #0d675f;
            }
            QPushButton#secondaryButton {
                background: #18314a;
                color: #ffffff;
            }
            QPushButton#secondaryButton:hover {
                background: #12283c;
            }
            QPushButton#dangerButton {
                background: #b44725;
                color: #ffffff;
            }
            QPushButton#dangerButton:hover {
                background: #9f3a1f;
            }
            QPushButton#ghostButton {
                background: #eef5f4;
                color: #0f766e;
                border-color: #c8ddd8;
            }
            QPushButton#ghostButton:hover {
                background: #e4f0ee;
            }
            QPushButton:disabled {
                background: #eceff2;
                color: #95a0a8;
                border-color: #dde3e8;
            }
            QTableWidget {
                background: transparent;
                border: none;
                outline: 0;
                alternate-background-color: #f7fafc;
                selection-background-color: #e4f4f1;
                selection-color: #152432;
            }
            QHeaderView::section {
                background: transparent;
                color: #6a7680;
                border: none;
                border-bottom: 1px solid #e4eaf0;
                padding: 12px 10px;
                font-size: 12px;
                font-weight: 700;
            }
            QTableCornerButton::section {
                background: transparent;
                border: none;
                border-bottom: 1px solid #e4eaf0;
            }
            QWidget#progressCell {
                background: transparent;
            }
            QProgressBar {
                min-width: 132px;
                border: none;
                border-radius: 8px;
                background: #e9eef2;
                text-align: center;
                color: #163047;
                font-weight: 700;
            }
            QProgressBar::chunk {
                border-radius: 8px;
                background: qlineargradient(
                    x1: 0, y1: 0, x2: 1, y2: 0,
                    stop: 0 #0f766e,
                    stop: 1 #3fb5a1
                );
            }
            """
        )

    def _bind_signals(self) -> None:
        if hasattr(self.queue, "queue_updated"):
            self.queue.queue_updated.connect(self._on_queue_updated)  # type: ignore[attr-defined]
        else:
            self.queue.task_added.connect(self._on_queue_snapshot)
            self.queue.task_state_changed.connect(self._on_queue_snapshot)
            self.queue.task_progress.connect(self._on_queue_snapshot)
            self.queue.task_completed.connect(self._on_queue_snapshot)
            self.queue.task_removed.connect(self._on_queue_snapshot)

        self.queue.task_progress.connect(self._on_worker_progress)
        self.queue.task_error.connect(self._on_task_error)

    def _current_mode_key(self) -> str:
        return "audio" if self.preset_combo.currentText() == self.PRESET_MP3 else "video"

    def _default_quality_items(self) -> dict[str, list[dict[str, Any]]]:
        return {
            "video": [
                {
                    "label": "최고 화질 자동",
                    "format_mode": self.config.policy.default_format,
                    "audio_format": self.config.policy.audio_format,
                    "extra_ydl_opts": {},
                },
            ],
            "audio": [
                {
                    "label": "최고 음질 자동 -> MP3",
                    "format_mode": "bestaudio/best",
                    "audio_format": self.config.policy.audio_format,
                    "extra_ydl_opts": {},
                },
            ],
        }

    def _reset_quality_combo(self) -> None:
        mode_key = self._current_mode_key()
        defaults = self._default_quality_items()
        items = defaults[mode_key] + list(self._quality_cache.get(mode_key, []))

        self.quality_combo.blockSignals(True)
        self.quality_combo.clear()
        for item in items:
            label = str(item.get("label") or "")
            if label:
                self.quality_combo.addItem(label, item)
        self.quality_combo.blockSignals(False)

        if mode_key == "video":
            self.quality_hint_label.setText("영상은 입력 후 자동으로 해상도 목록을 조회합니다. 필요하면 품질 조회를 다시 누르세요.")
        else:
            self.quality_hint_label.setText("음원은 실제 오디오 스트림 목록이 표시되며, 선택한 소스를 MP3로 변환합니다.")

    def _apply_state_style(self, item: QTableWidgetItem, state: str) -> None:
        styles = {
            "Queued": ("#8a5a00", "#fff2da"),
            "Running": ("#0d625b", "#dcf4ef"),
            "Paused": ("#35557d", "#e5eefb"),
            "Completed": ("#1f6d35", "#e4f5e5"),
            "Failed": ("#b44725", "#fde3dc"),
            "Canceled": ("#655f59", "#efebe5"),
        }
        foreground, background = styles.get(state, ("#46535d", "#edf1f2"))

        font = item.font()
        font.setBold(True)
        item.setFont(font)
        item.setForeground(QBrush(QColor(foreground)))
        item.setBackground(QBrush(QColor(background)))
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

    def _selected_output_dir(self) -> str:
        path = Path(self.output_dir_input.text().strip() or self.config.default_output_dir).expanduser()
        return str(path)

    def _selected_cookies_from_browser(self) -> tuple[str, ...] | None:
        value = self.cookie_combo.currentData()
        if isinstance(value, tuple) and value:
            return tuple(str(part) for part in value if str(part).strip())
        if isinstance(value, list) and value:
            return tuple(str(part) for part in value if str(part).strip())
        return None

    def _selected_cookies_file(self) -> str | None:
        raw = self.cookie_file_input.text().strip()
        if not raw:
            return None
        path = Path(raw).expanduser()
        if not path.is_file():
            return None
        return str(path.resolve())

    def _selected_cookie_options(self, url: str | None = None) -> tuple[tuple[str, ...] | None, str | None]:
        cookies_file = self._selected_cookies_file()
        if cookies_file:
            if url and self._is_instagram_url(url):
                names = self._cookie_names_from_file(Path(cookies_file))
                if "sessionid" not in names:
                    return self._selected_cookies_from_browser(), None
            return None, cookies_file
        return self._selected_cookies_from_browser(), None

    def _with_cookie_file_option(self, extra_ydl_opts: Dict[str, Any], cookies_file: str | None) -> Dict[str, Any]:
        options = dict(extra_ydl_opts)
        if cookies_file:
            options["cookiefile"] = cookies_file
            options.setdefault("sleep_interval_requests", 2)
        return options

    def _is_instagram_url(self, url: str) -> bool:
        lowered = str(url or "").lower()
        return "instagram.com/" in lowered or lowered.endswith("instagram.com")

    def _cookie_names_from_file(self, path: Path) -> set[str]:
        names: set[str] = set()
        try:
            with path.open("r", encoding="utf-8-sig", errors="ignore") as source:
                for raw_line in source:
                    line = raw_line.strip()
                    if not line or line.startswith("#"):
                        continue
                    parts = line.split("\t")
                    if len(parts) >= 7:
                        names.add(parts[5].strip())
        except OSError:
            return set()
        return {name for name in names if name}

    def _cookie_file_age_days(self, path: Path) -> int | None:
        try:
            age_seconds = max(0.0, time.time() - path.stat().st_mtime)
        except OSError:
            return None
        return int(age_seconds // 86400)

    def _cookie_file_status_message(self, raw_path: str) -> str:
        raw = str(raw_path or "").strip()
        if not raw:
            return "cookies.txt not selected"

        path = Path(raw).expanduser()
        if not path.is_file():
            return "cookies.txt not found"

        names = self._cookie_names_from_file(path)
        missing = sorted(INSTAGRAM_COOKIE_NAMES - names)
        age_days = self._cookie_file_age_days(path)
        age_text = "" if age_days is None else f" / {age_days}d old"
        if "sessionid" not in names:
            return f"cookies.txt selected, but Instagram sessionid is missing; ignored for Instagram{age_text}"
        if missing:
            return f"cookies.txt selected / missing: {', '.join(missing)}{age_text}"
        stale_text = " / refresh recommended" if age_days is not None and age_days >= 30 else ""
        return f"cookies.txt ready for Instagram{age_text}{stale_text}"

    @Slot(str)
    def _update_cookie_file_status(self, raw_path: str = "") -> None:
        if hasattr(self, "cookie_file_status_label"):
            self.cookie_file_status_label.setText(self._cookie_file_status_message(raw_path))

    def _validate_cookie_file_for_url(self, url: str) -> bool:
        raw = self.cookie_file_input.text().strip()
        if not raw:
            return True

        self._update_cookie_file_status(raw)
        return True

    def _friendly_download_error(self, message: str) -> str:
        lowered = str(message or "").lower()
        if "failed to decrypt with dpapi" in lowered:
            return (
                "Chrome/Edge 쿠키를 Windows DPAPI/App-Bound Encryption 때문에 읽지 못했습니다.\n"
                "Chrome 쿠키 대신 cookies.txt 파일을 선택하거나 Firefox 쿠키를 사용하세요.\n\n"
                f"원문 오류:\n{message}"
            )
        if "could not copy chrome cookie database" in lowered:
            return (
                "브라우저 쿠키 DB가 잠겨 있어 복사하지 못했습니다.\n"
                "Chrome/Edge를 완전히 종료하거나 cookies.txt 파일 방식을 사용하세요.\n\n"
                f"원문 오류:\n{message}"
            )
        if "this content isn't available to everyone" in lowered or "can't be seen by certain audiences" in lowered:
            return (
                "이 Instagram 게시물은 일부 계정/대상에게만 공개되어 쿠키 없는 다운로드가 막혔습니다.\n"
                "앱이 로그인 sessionid가 포함된 cookies.txt를 자동으로 찾아 재시도합니다.\n"
                "계속 실패하면 PC에 유효한 Instagram cookies.txt가 없거나 세션이 만료된 상태입니다.\n\n"
                f"원문 오류:\n{message}"
            )
        if "instagram sent an empty media response" in lowered or "instagram api is not granting access" in lowered:
            return (
                "Instagram이 로그인 없는 요청을 차단했거나 yt-dlp가 사이트 변경을 따라가지 못했습니다.\n"
                "먼저 yt-dlp를 최신 버전으로 업데이트한 뒤 쿠키 없이 다시 시도하세요.\n"
                "비공개/로그인 제한/요청 제한 링크라면 앱이 sessionid가 포함된 cookies.txt를 자동으로 찾아 재시도합니다.\n\n"
                f"원문 오류:\n{message}"
            )
        return message

    def _can_refresh_quality(self, url: str | None = None) -> bool:
        target_url = self.url_input.text().strip() if url is None else str(url or "").strip()
        return bool(target_url) and not is_youtube_playlist_url(target_url)

    def _selected_download_options(self) -> tuple[bool, str, str, Dict[str, Any]]:
        selected = self.quality_combo.currentData()
        extract_audio = self._current_mode_key() == "audio"
        if not isinstance(selected, dict):
            selected = self._default_quality_items()[self._current_mode_key()][0]

        format_mode = str(
            selected.get("format_mode")
            or ("bestaudio/best" if extract_audio else self.config.policy.default_format)
        )
        audio_format = str(selected.get("audio_format") or self.config.policy.audio_format)
        extra_ydl_opts = dict(selected.get("extra_ydl_opts") or {})
        return extract_audio, format_mode, audio_format, extra_ydl_opts

    def _persist_config(self) -> None:
        try:
            self.config.to_file(str(self._config_path))
        except Exception as exc:
            if self.logger is not None:
                self.logger.warning("Failed to persist config: %s", exc)

    @Slot()
    def _on_import_playlist(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            QMessageBox.information(self, "알림", "재생목록 URL을 먼저 입력하세요.")
            return
        if not is_youtube_playlist_url(url):
            QMessageBox.warning(self, "재생목록 아님", "YouTube 재생목록 URL의 list 파라미터를 찾지 못했습니다.")
            return
        if self._playlist_probe_worker is not None and self._playlist_probe_worker.isRunning():
            QMessageBox.information(self, "안내", "현재 재생목록을 가져오는 중입니다.")
            return

        self._last_playlist_url = url
        self.import_playlist_btn.setEnabled(False)
        self.import_playlist_btn.setText("가져오는 중...")

        cookies_from_browser, cookies_file = self._selected_cookie_options(url)
        probe_cfg = PlaylistProbeConfig(
            url=url,
            cookies_from_browser=cookies_from_browser,
            cookies_file=cookies_file,
            max_dynamic_items=self.config.policy.playlist_mix_max_items,
        )
        self._playlist_probe_worker = PlaylistProbeWorker(probe_cfg, self)
        self._playlist_probe_worker.playlist_ready.connect(self._on_playlist_ready)
        self._playlist_probe_worker.error_signal.connect(self._on_playlist_error)
        self._playlist_probe_worker.finished.connect(self._on_playlist_probe_finished)
        self._playlist_probe_worker.start()

    @Slot()
    def _on_playlist_probe_finished(self) -> None:
        self.import_playlist_btn.setText("재생목록 가져오기")
        self.import_playlist_btn.setEnabled(bool(self.url_input.text().strip()))
        sender = self.sender()
        if sender is self._playlist_probe_worker:
            self._playlist_probe_worker = None

    @Slot(str, str)
    def _on_playlist_error(self, url: str, message: str) -> None:
        if url != self._last_playlist_url:
            return
        QMessageBox.warning(self, "재생목록 가져오기 실패", message)

    @Slot(str, dict)
    def _on_playlist_ready(self, url: str, payload: dict) -> None:
        if url != self._last_playlist_url:
            return

        dialog = PlaylistPreviewDialog(payload, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        self._enqueue_playlist_entry_dicts(payload, dialog.selected_entries())

    def _playlist_entries_in_range(self, payload: dict, *, start: int, end: int) -> list[dict[str, Any]]:
        entries = payload.get("entries") if isinstance(payload.get("entries"), list) else []
        start_idx = max(0, min(len(entries), int(start) - 1))
        end_idx = max(start_idx, min(len(entries), int(end)))
        return [entry for entry in entries[start_idx:end_idx] if isinstance(entry, dict)]

    def _enqueue_playlist_entries(self, payload: dict, *, start: int, end: int) -> tuple[int, int]:
        entries = self._playlist_entries_in_range(payload, start=start, end=end)
        return self._enqueue_playlist_entry_dicts(payload, entries)

    def _enqueue_playlist_entry_dicts(self, payload: dict, entries: list[dict[str, Any]]) -> tuple[int, int]:
        if not entries:
            QMessageBox.information(self, "재생목록", "추가할 영상이 없습니다.")
            return 0, 0

        playlist_title = str(payload.get("title") or "YouTube Playlist")
        output_dir = Path(self._selected_output_dir()).expanduser() / playlist_folder_name(playlist_title)
        output_dir.mkdir(parents=True, exist_ok=True)

        extract_audio, format_mode, audio_format, extra_ydl_opts = self._selected_download_options()
        cookies, cookies_file = self._selected_cookie_options()
        extra_ydl_opts = self._with_cookie_file_option(extra_ydl_opts, cookies_file)

        added = 0
        skipped = 0
        task_ids: list[str] = []
        for entry in entries:
            url = str(entry.get("url") or "").strip()
            if not entry.get("available", bool(url)) or not url:
                skipped += 1
                continue
            if self.queue.is_downloaded(
                url=url,
                format_mode=format_mode,
                extract_audio=extract_audio,
                audio_format=audio_format,
                output_dir=output_dir,
            ):
                skipped += 1
                continue
            force_download = self.queue.has_download_record(
                url=url,
                format_mode=format_mode,
                extract_audio=extract_audio,
                audio_format=audio_format,
            )

            task_id = self.queue.add_task(
                url=url,
                output_dir=str(output_dir),
                format_mode=format_mode,
                extract_audio=extract_audio,
                audio_format=audio_format,
                ffmpeg_path=self.config.ffmpeg_path,
                retries=self.config.policy.retries,
                continue_download=self.config.policy.continue_download,
                use_ffmpeg_copy_merge=self.config.policy.enable_ffmpeg_copy_merge,
                cookies_from_browser=cookies,
                extra_ydl_opts=extra_ydl_opts,
                force_download=force_download,
            )
            task_ids.append(task_id)
            added += 1

        self._record_playlist_group(
            payload=payload,
            task_ids=task_ids,
            total=added + skipped,
            skipped=skipped,
            output_dir=str(output_dir),
        )

        QMessageBox.information(
            self,
            "재생목록 추가 완료",
            f"추가 {added}개, 스킵 {skipped}개\n저장 위치: {output_dir}",
        )
        return added, skipped

    def _record_playlist_group(
        self,
        *,
        payload: dict[str, Any],
        task_ids: list[str],
        total: int,
        skipped: int,
        output_dir: str,
    ) -> None:
        if total <= 0:
            return

        group_id = f"playlist-{len(self._playlist_groups) + 1}"
        title = str(payload.get("title") or "YouTube Playlist")
        self._playlist_groups[group_id] = {
            "group_id": group_id,
            "title": title,
            "task_ids": list(task_ids),
            "total": int(total),
            "skipped": int(skipped),
            "output_dir": output_dir,
        }
        self._refresh_playlist_group_label()

    @Slot()
    def _on_refresh_quality(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            QMessageBox.information(self, "알림", "URL을 먼저 입력하세요.")
            return
        if not self._validate_cookie_file_for_url(url):
            return

        if is_youtube_playlist_url(url):
            self._quality_cache = {"video": [], "audio": []}
            self._probed_url = ""
            self._reset_quality_combo()
            self.refresh_quality_btn.setEnabled(False)
            self.quality_hint_label.setText(
                "재생목록은 품질 조회를 생략합니다. 선택한 자동 품질을 각 영상에 적용합니다."
            )
            return

        if self._format_probe_worker is not None and self._format_probe_worker.isRunning():
            QMessageBox.information(self, "안내", "현재 품질 조회 중입니다.")
            return

        self._last_url = url
        self.refresh_quality_btn.setEnabled(False)
        self.refresh_quality_btn.setText("조회 중...")
        self.quality_hint_label.setText("품질 목록을 조회하는 중입니다.")

        cookies_from_browser, cookies_file = self._selected_cookie_options(url)
        probe_cfg = FormatProbeConfig(
            url=url,
            cookies_from_browser=cookies_from_browser,
            cookies_file=cookies_file,
            impersonate=None,
        )

        self._format_probe_worker = FormatProbeWorker(probe_cfg, self)
        self._format_probe_worker.formats_ready.connect(self._on_quality_ready)
        self._format_probe_worker.error_signal.connect(self._on_quality_error)
        self._format_probe_worker.finished.connect(self._on_quality_probe_finished)
        worker = self._format_probe_worker
        worker.finished.connect(lambda worker=worker: self._forget_stale_format_probe_worker(worker))
        worker.finished.connect(worker.deleteLater)
        worker.start()
        QTimer.singleShot(
            self._quality_probe_timeout_ms,
            lambda worker=worker: self._on_quality_probe_timeout(worker),
        )

    @Slot()
    def _on_quality_probe_finished(self) -> None:
        sender = self.sender()
        if sender is not self._format_probe_worker:
            return
        self.refresh_quality_btn.setText("품질 조회")
        self.refresh_quality_btn.setEnabled(self._can_refresh_quality())
        self._format_probe_worker = None

    def _on_quality_probe_timeout(self, worker: FormatProbeWorker | None) -> None:
        if worker is None or worker is not self._format_probe_worker or not worker.isRunning():
            return
        worker.requestInterruption()
        self._stale_format_probe_workers.append(worker)
        self._format_probe_worker = None
        self.refresh_quality_btn.setText("?덉쭏 議고쉶")
        self.refresh_quality_btn.setEnabled(self._can_refresh_quality())
        self.quality_hint_label.setText(
            "품질 조회 시간이 초과되었습니다. 자동 품질로 다운로드할 수 있습니다."
        )

    def _forget_stale_format_probe_worker(self, worker: FormatProbeWorker) -> None:
        self._stale_format_probe_workers = [
            stale_worker for stale_worker in self._stale_format_probe_workers if stale_worker is not worker
        ]

    @Slot(str, str)
    def _on_quality_error(self, url: str, message: str) -> None:
        if self.sender() is not self._format_probe_worker:
            return
        if url != self._last_url or url != self.url_input.text().strip():
            return
        QMessageBox.warning(self, "품질 조회 실패", message)
        self._quality_cache = {"video": [], "audio": []}
        self._reset_quality_combo()
        self.quality_hint_label.setText(f"품질 조회 실패: {message}")
        self._probed_url = ""

    @Slot(str, dict)
    def _on_quality_ready(self, url: str, payload: dict) -> None:
        if self.sender() is not self._format_probe_worker:
            return
        if url != self._last_url or url != self.url_input.text().strip():
            return

        video_items: list[dict[str, Any]] = []
        audio_items: list[dict[str, Any]] = []

        if isinstance(payload.get("video"), list):
            for item in payload["video"]:
                if isinstance(item, dict) and item.get("format_expr"):
                    video_items.append(
                        {
                            "label": str(item.get("label") or ""),
                            "format_mode": str(item.get("format_expr") or self.config.policy.default_format),
                            "audio_format": self.config.policy.audio_format,
                            "extra_ydl_opts": {},
                        }
                    )

        if isinstance(payload.get("audio"), list):
            for item in payload["audio"]:
                if isinstance(item, dict) and item.get("format_expr"):
                    audio_items.append(
                        {
                            "label": str(item.get("label") or ""),
                            "format_mode": str(item.get("format_expr") or "bestaudio/best"),
                            "audio_format": self.config.policy.audio_format,
                            "extra_ydl_opts": {},
                        }
                    )

        self._quality_cache = {
            "video": video_items,
            "audio": audio_items,
        }
        self._probed_url = url
        self._reset_quality_combo()
        mode_items = video_items if self._current_mode_key() == "video" else audio_items
        if mode_items and self.quality_combo.count() > 1:
            self.quality_combo.setCurrentIndex(1)
        self.quality_hint_label.setText(
            f"품질 조회 완료: 영상 {len(video_items)}개, 음원 {len(audio_items)}개"
        )

    @Slot(str)
    def _on_mode_changed(self, _: str) -> None:
        self._reset_quality_combo()
        self.refresh_quality_btn.setEnabled(self._can_refresh_quality())

    def _confirm_overwrite_existing_download(self, files: list[Path]) -> bool:
        preview = "\n".join(str(path) for path in files[:5])
        if len(files) > 5:
            preview += f"\n...외 {len(files) - 5}개"

        result = QMessageBox.question(
            self,
            "이미 다운로드된 파일",
            (
                "같은 링크로 받은 파일이 이미 있습니다.\n\n"
                f"{preview}\n\n"
                "기존 파일을 덮어쓰고 다시 다운로드할까요?"
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return result == QMessageBox.StandardButton.Yes

    @Slot()
    def _on_add_task(self) -> None:
        url = self.url_input.text().strip()
        if not url:
            return
        if not self._validate_cookie_file_for_url(url):
            return

        extract_audio, format_mode, audio_format, extra_ydl_opts = self._selected_download_options()
        cookies, cookies_file = self._selected_cookie_options(url)
        extra_ydl_opts = self._with_cookie_file_option(extra_ydl_opts, cookies_file)
        output_dir = self._selected_output_dir()
        force_download = False

        existing_files = self.queue.existing_download_files(
            url=url,
            format_mode=format_mode,
            extract_audio=extract_audio,
            audio_format=audio_format,
            output_dir=output_dir,
        )
        if existing_files:
            if not self._confirm_overwrite_existing_download(existing_files):
                return
            force_download = True
        elif self.queue.has_download_record(
            url=url,
            format_mode=format_mode,
            extract_audio=extract_audio,
            audio_format=audio_format,
        ):
            force_download = True

        if extract_audio and not self.config.ffmpeg_path:
            QMessageBox.warning(
                self,
                "ffmpeg 없음",
                "ffmpeg를 찾지 못해 MP3 변환 대신 원본 오디오 파일로 저장됩니다.",
            )

        self.queue.add_task(
            url=url,
            output_dir=output_dir,
            format_mode=format_mode,
            extract_audio=extract_audio,
            audio_format=audio_format,
            ffmpeg_path=self.config.ffmpeg_path,
            retries=self.config.policy.retries,
            continue_download=self.config.policy.continue_download,
            use_ffmpeg_copy_merge=self.config.policy.enable_ffmpeg_copy_merge,
            cookies_from_browser=cookies,
            extra_ydl_opts=extra_ydl_opts,
            force_download=force_download,
        )
        self.url_input.clear()
        self._reset_quality_combo()
        self.refresh_quality_btn.setEnabled(False)

    @Slot(str)
    def _on_url_changed(self, _: str) -> None:
        current_url = self.url_input.text().strip()
        self.refresh_quality_btn.setEnabled(self._can_refresh_quality(current_url))
        self.import_playlist_btn.setEnabled(bool(current_url))

        if current_url != self._probed_url and (self._quality_cache["video"] or self._quality_cache["audio"]):
            self._quality_cache = {"video": [], "audio": []}
            self._probed_url = ""
            self._reset_quality_combo()
        if current_url and is_youtube_playlist_url(current_url):
            self.quality_hint_label.setText(
                "재생목록은 품질 조회를 생략합니다. 선택한 자동 품질을 각 영상에 적용합니다."
            )

    @Slot()
    def _on_url_editing_finished(self) -> None:
        url = self.url_input.text().strip()
        if not url or url == self._probed_url:
            return
        if is_youtube_playlist_url(url):
            return
        self._on_refresh_quality()

    @Slot(dict)
    def _on_queue_updated(self, payload: dict) -> None:
        if isinstance(payload.get("tasks"), list):
            tasks: Iterable[Any] = payload["tasks"]  # type: ignore[assignment]
        elif isinstance(payload.get("queue"), list):
            tasks = payload["queue"]  # type: ignore[assignment]
        elif isinstance(payload.get("items"), list):
            tasks = payload["items"]  # type: ignore[assignment]
        elif isinstance(payload.get("data"), list):
            tasks = payload["data"]  # type: ignore[assignment]
        else:
            tasks = []
        self._refresh_from_tasks(tasks)

    def _on_queue_snapshot(self, *_: Any) -> None:
        self._refresh_from_tasks(self.queue.list_tasks())

    @Slot()
    def _on_table_selection_changed(self) -> None:
        self._update_task_action_buttons()

    def _extract_task(self, task: Any) -> tuple[str, str, str, Dict[str, Any], str]:
        if isinstance(task, dict):
            task_id = str(task.get("task_id") or "")
            url = str(task.get("url") or "")
            state = str(task.get("state") or "")
            progress = task.get("progress")
            output_dir = str(task.get("output_dir") or "")
        else:
            task_id = str(getattr(task, "task_id", "") or "")
            url = str(getattr(task, "url", "") or "")
            state = str(getattr(task, "state", "") or "")
            progress = getattr(task, "progress", None)
            output_dir = str(getattr(task, "output_dir", "") or "")
        return task_id, url, state, progress if isinstance(progress, dict) else {}, output_dir

    def _refresh_from_tasks(self, tasks: Iterable[Any]) -> None:
        task_list = list(tasks)
        active_task_ids: set[str] = set()
        selected_task_id = self._selected_task_id()

        running_count = 0
        failed_count = 0

        for task in task_list:
            task_id, url, state, progress, output_dir = self._extract_task(task)
            if not task_id or not url:
                continue

            active_task_ids.add(task_id)
            if state == "Running":
                running_count += 1
            elif state == "Failed":
                failed_count += 1

            percent = self._normalize_percent(progress.get("percent"))
            speed = self._format_speed(progress.get("speed"))
            eta = self._format_eta(progress.get("eta"))
            row = self._ensure_row(task_id, url, output_dir)

            state_item = self.table.item(row, self.COL_STATE)
            if state_item is not None:
                state_item.setText(self._state_display_text(state, progress))
                state_item.setToolTip(self._task_errors.get(task_id, "") if state == "Failed" else "")
                self._apply_state_style(state_item, state)

            speed_item = self.table.item(row, self.COL_SPEED)
            if speed_item is not None:
                speed_item.setText(speed)

            eta_item = self.table.item(row, self.COL_ETA)
            if eta_item is not None:
                eta_item.setText(eta)

            self._set_progress(row, percent)

        self._remove_stale_task_rows(active_task_ids)

        self._task_errors = {
            task_id: message
            for task_id, message in self._task_errors.items()
            if task_id in active_task_ids
        }

        if not task_list:
            self.queue_caption_label.setText("작업이 없습니다.")
        elif running_count > 0:
            self.queue_caption_label.setText(f"{running_count}개 진행 중")
        elif failed_count > 0:
            self.queue_caption_label.setText(f"실패 {failed_count}개")
        else:
            self.queue_caption_label.setText(f"총 {len(task_list)}개 작업")

        target_task_id = selected_task_id if selected_task_id in active_task_ids else ""
        if not target_task_id:
            target_task_id = self._auto_select_task_id(task_list)
        if target_task_id:
            row = self._task_row.get(target_task_id)
            if row is not None:
                self.table.selectRow(row)
        self._refresh_playlist_group_label()
        self._update_task_action_buttons()

    def _auto_select_task_id(self, tasks: Iterable[Any]) -> str:
        priority = {
            "Running": 0,
            "Paused": 1,
            "Queued": 2,
            "Failed": 3,
            "Canceled": 4,
            "Completed": 5,
        }
        candidates: list[tuple[int, int, str]] = []
        for index, task in enumerate(tasks):
            task_id, _url, state, _progress, _output_dir = self._extract_task(task)
            if task_id:
                candidates.append((priority.get(state, 99), index, task_id))
        if not candidates:
            return ""
        candidates.sort()
        return candidates[0][2]

    def _playlist_group_counts(self, group: dict[str, Any]) -> dict[str, int]:
        counts = {
            "queued": 0,
            "running": 0,
            "paused": 0,
            "completed": 0,
            "failed": 0,
            "canceled": 0,
            "skipped": max(0, int(group.get("skipped") or 0)),
            "removed": 0,
        }
        for task_id in group.get("task_ids") or []:
            task = self.queue.get_task(str(task_id))
            if task is None:
                counts["removed"] += 1
                continue
            state = str(getattr(task, "state", "") or "")
            if state == "Queued":
                counts["queued"] += 1
            elif state == "Running":
                counts["running"] += 1
            elif state == "Paused":
                counts["paused"] += 1
            elif state == "Completed":
                counts["completed"] += 1
            elif state == "Failed":
                counts["failed"] += 1
            elif state == "Canceled":
                counts["canceled"] += 1
        return counts

    def _format_playlist_group_summary(self, group: dict[str, Any]) -> str:
        counts = self._playlist_group_counts(group)
        total = max(1, int(group.get("total") or 0))
        processed = min(
            total,
            counts["completed"]
            + counts["failed"]
            + counts["canceled"]
            + counts["skipped"]
            + counts["removed"],
        )
        percent = int(round((processed / total) * 100))
        title = str(group.get("title") or "YouTube Playlist")
        if len(title) > 54:
            title = f"{title[:51]}..."

        parts = [
            f"{title} · 처리 {processed}/{total} ({percent}%)",
            f"완료 {counts['completed']}",
            f"진행 {counts['running']}",
            f"대기 {counts['queued']}",
            f"실패 {counts['failed']}",
            f"스킵 {counts['skipped']}",
        ]
        if counts["paused"]:
            parts.append(f"일시정지 {counts['paused']}")
        if counts["canceled"]:
            parts.append(f"취소 {counts['canceled']}")
        if counts["removed"]:
            parts.append(f"삭제 {counts['removed']}")
        return " · ".join(parts)

    def _refresh_playlist_group_label(self) -> None:
        if not self._playlist_groups:
            self.playlist_group_label.setText("")
            self.playlist_group_label.setVisible(False)
            return

        groups = list(self._playlist_groups.values())[-3:]
        lines = [self._format_playlist_group_summary(group) for group in groups]
        if len(self._playlist_groups) > len(groups):
            lines.append(f"외 {len(self._playlist_groups) - len(groups)}개 재생목록")
        self.playlist_group_label.setText("\n".join(lines))
        self.playlist_group_label.setVisible(True)

    def _remove_stale_task_rows(self, active_task_ids: set[str]) -> None:
        rows_to_remove: list[int] = []
        for row in range(self.table.rowCount()):
            task_id = self._task_id_from_row(row)
            if task_id and task_id not in active_task_ids:
                rows_to_remove.append(row)

        for row in reversed(rows_to_remove):
            task_id = self._task_id_from_row(row)
            self.table.removeRow(row)
            if task_id:
                self._task_row.pop(task_id, None)
                self._task_output_dir.pop(task_id, None)
                self._last_progress_ui_update.pop(task_id, None)
                self._last_progress_ui_value.pop(task_id, None)

        self._task_row = {}
        for row in range(self.table.rowCount()):
            task_id = self._task_id_from_row(row)
            if task_id:
                self._task_row[task_id] = row

    def _ensure_row(self, task_id: str, url: str, output_dir: str = "") -> int:
        row = self._task_row.get(task_id)
        if row is not None and row < self.table.rowCount():
            item = self.table.item(row, self.COL_URL)
            if item is not None:
                item.setText(url)
                item.setToolTip(url)
                item.setData(Qt.ItemDataRole.UserRole, task_id)
                if output_dir:
                    self._task_output_dir[task_id] = output_dir
                return row
            self._task_row.pop(task_id, None)

        row = self.table.rowCount()
        self._task_row[task_id] = row
        self._task_output_dir[task_id] = output_dir

        self.table.insertRow(row)

        url_item = QTableWidgetItem(url)
        url_item.setToolTip(url)
        url_item.setData(Qt.ItemDataRole.UserRole, task_id)

        state_item = QTableWidgetItem(self._state_to_korean("Queued"))
        speed_item = QTableWidgetItem("-")
        eta_item = QTableWidgetItem("-")

        speed_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        eta_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self._apply_state_style(state_item, "Queued")

        self.table.setItem(row, self.COL_URL, url_item)
        self.table.setItem(row, self.COL_STATE, state_item)
        self.table.setItem(row, self.COL_SPEED, speed_item)
        self.table.setItem(row, self.COL_ETA, eta_item)
        self._set_progress(row, 0.0)
        return row

    def _state_to_korean(self, state: str) -> str:
        return {
            "Queued": "대기",
            "Running": "다운로드 중",
            "Paused": "일시정지",
            "Completed": "완료",
            "Failed": "실패",
            "Canceled": "취소",
        }.get(state, state)

    def _state_display_text(self, state: str, progress: Dict[str, Any] | None = None) -> str:
        progress_status = str((progress or {}).get("status") or "")
        if state == "Running" and progress_status == "postprocessing":
            return "변환 중"
        if state == "Running" and progress_status == "postprocessed":
            return "변환 완료"
        return self._state_to_korean(state)

    def _set_progress(self, row: int, percent: float) -> None:
        cell_widget = self.table.cellWidget(row, self.COL_PROGRESS)
        bar = cell_widget if isinstance(cell_widget, QProgressBar) else None
        if bar is None and isinstance(cell_widget, QWidget):
            found_bar = cell_widget.findChild(QProgressBar, "queueProgressBar")
            if isinstance(found_bar, QProgressBar):
                bar = found_bar

        if bar is None:
            wrapper = QWidget()
            wrapper.setObjectName("progressCell")
            wrapper_layout = QHBoxLayout(wrapper)
            wrapper_layout.setContentsMargins(8, 8, 8, 8)
            wrapper_layout.setSpacing(0)

            bar = QProgressBar(wrapper)
            bar.setObjectName("queueProgressBar")
            bar.setRange(0, 100)
            bar.setTextVisible(True)
            bar.setFormat("%p%")
            bar.setFixedHeight(34)
            wrapper_layout.addWidget(bar, 1, Qt.AlignmentFlag.AlignVCenter)
            self.table.setCellWidget(row, self.COL_PROGRESS, wrapper)
        value = int(max(0.0, min(100.0, percent)))
        if bar.value() != value:
            bar.setValue(value)

    def _normalize_percent(self, raw: Any) -> float:
        if raw is None:
            return 0.0
        try:
            return max(0.0, min(100.0, float(raw)))
        except Exception:
            return 0.0

    def _format_speed(self, raw: Any) -> str:
        if raw is None:
            return "-"
        try:
            return f"{float(raw) / 1024 / 1024:.2f} MB/s"
        except Exception:
            return str(raw)

    def _format_eta(self, raw: Any) -> str:
        if raw is None:
            return "-"
        try:
            sec = int(raw)
        except Exception:
            return str(raw)
        if sec < 60:
            return f"{sec}초"
        return f"{sec // 60}분 {sec % 60}초"

    def _should_skip_progress_ui_update(self, task_id: str, percent: float, *, force: bool = False) -> bool:
        if force:
            self._last_progress_ui_update[task_id] = time.monotonic()
            self._last_progress_ui_value[task_id] = int(max(0.0, min(100.0, percent)))
            return False

        now = time.monotonic()
        value = int(max(0.0, min(100.0, percent)))
        last_update = self._last_progress_ui_update.get(task_id, 0.0)
        last_value = self._last_progress_ui_value.get(task_id)
        if now - last_update < 0.3:
            return True
        if last_value == value and now - last_update < 0.25:
            return True

        self._last_progress_ui_update[task_id] = now
        self._last_progress_ui_value[task_id] = value
        return False

    @Slot(str, dict)
    def _on_worker_progress(self, task_id: str, payload: Dict[str, Any]) -> None:
        task = self.queue.get_task(task_id)
        if task is None:
            return

        self._task_errors.pop(task_id, None)

        row = self._ensure_row(task_id, task.url, str(getattr(task, "output_dir", "")))
        percent = self._normalize_percent(payload.get("percent"))
        speed = self._format_speed(payload.get("speed"))
        eta = self._format_eta(payload.get("eta"))
        display_state = str(getattr(task, "state", "") or "Running")
        if display_state not in {"Queued", "Running", "Paused", "Completed", "Failed", "Canceled"}:
            display_state = "Running"
        force_update = display_state != "Running" or str(payload.get("status") or "") == "finished"
        if self._should_skip_progress_ui_update(task_id, percent, force=force_update):
            return

        state_item = self.table.item(row, self.COL_STATE)
        if state_item is None:
            state_item = QTableWidgetItem(self._state_display_text(display_state, payload))
            self.table.setItem(row, self.COL_STATE, state_item)
        else:
            state_item.setText(self._state_display_text(display_state, payload))
        state_item.setToolTip("")
        self._apply_state_style(state_item, display_state)

        speed_item = self.table.item(row, self.COL_SPEED)
        if speed_item is None:
            speed_item = QTableWidgetItem(speed)
            speed_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, self.COL_SPEED, speed_item)
        else:
            speed_item.setText(speed)

        eta_item = self.table.item(row, self.COL_ETA)
        if eta_item is None:
            eta_item = QTableWidgetItem(eta)
            eta_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, self.COL_ETA, eta_item)
        else:
            eta_item.setText(eta)

        self._set_progress(row, percent)

    @Slot(str, str)
    def _on_task_error(self, task_id: str, message: str) -> None:
        msg = str(message or "").strip()
        if not msg:
            return

        self._task_errors[task_id] = msg
        task = self.queue.get_task(task_id)
        url = str(getattr(task, "url", "") or "")
        row = self._task_row.get(task_id)
        if row is not None and row < self.table.rowCount():
            state_item = self.table.item(row, self.COL_STATE)
            if state_item is not None:
                state_item.setToolTip(msg)

        if self.logger is not None:
            self.logger.warning("Download failed for %s: %s", url or task_id, msg)

        friendly_msg = self._friendly_download_error(msg)
        details = friendly_msg if not url else f"{url}\n\n{friendly_msg}"
        QMessageBox.warning(self, "다운로드 실패", details)

    def _task_id_from_row(self, row: int) -> str:
        item = self.table.item(row, self.COL_URL)
        if item is not None:
            value = item.data(Qt.ItemDataRole.UserRole)
            if value:
                return str(value)
        for task_id, task_row in self._task_row.items():
            if task_row == row:
                return task_id
        return ""

    def _selected_task_id(self) -> str:
        selection_model = self.table.selectionModel()
        selected_rows = selection_model.selectedRows() if selection_model else []
        if not selected_rows:
            return ""
        return self._task_id_from_row(selected_rows[0].row())

    def _selected_task_state(self) -> str:
        task_id = self._selected_task_id()
        task = self.queue.get_task(task_id) if task_id else None
        return str(getattr(task, "state", "") or "")

    def _update_task_action_buttons(self) -> None:
        task_id = self._selected_task_id()
        task = self.queue.get_task(task_id) if task_id else None
        state = str(getattr(task, "state", "") or "")
        has_task = task is not None
        running_ids = getattr(self.queue, "_running", set())
        queued_ids = getattr(self.queue, "_queue", [])
        is_running = bool(task_id and task_id in running_ids)
        is_queued = bool(task_id and task_id in queued_ids)
        is_terminal = state in {"Completed", "Failed", "Canceled"}
        is_paused = state == "Paused"
        is_active = has_task and not is_terminal

        self.detail_task_btn.setEnabled(has_task)
        self.pause_task_btn.setEnabled(is_active and not is_paused)
        self.resume_task_btn.setEnabled(is_paused)
        self.cancel_task_btn.setEnabled(is_active or is_running or is_queued)
        self.remove_task_btn.setEnabled(has_task)

    def _resolve_output_dir_from_row(self, row: int) -> str:
        task_id = self._task_id_from_row(row)
        if not task_id:
            return ""
        task = self.queue.get_task(task_id)
        if task is None:
            return ""
        return str(getattr(task, "output_dir", ""))

    def _format_detail_value(self, value: Any) -> str:
        if value is None or value == "":
            return "-"
        return str(value)

    def _build_task_detail_text(self, task_id: str) -> str:
        task = self.queue.get_task(task_id)
        if task is None:
            return "작업을 찾을 수 없습니다."

        progress = getattr(task, "progress", None)
        if not isinstance(progress, dict):
            progress = {}

        error_message = self._task_errors.get(task_id, "")
        if not error_message:
            error_message = str(progress.get("error") or progress.get("reason") or "")

        cookies = getattr(task, "cookies_from_browser", None)
        if isinstance(cookies, (tuple, list)):
            cookies_text = ", ".join(str(item) for item in cookies) or "-"
        else:
            cookies_text = "-"
        extra_ydl_opts = getattr(task, "extra_ydl_opts", {}) or {}
        cookies_file_text = "-"
        if isinstance(extra_ydl_opts, dict):
            cookies_file_text = self._format_detail_value(extra_ydl_opts.get("cookiefile"))

        lines = [
            "[작업]",
            f"작업 ID: {task_id}",
            f"상태: {self._state_to_korean(str(getattr(task, 'state', '') or ''))} ({getattr(task, 'state', '')})",
            f"URL: {self._format_detail_value(getattr(task, 'url', ''))}",
            f"출력 폴더: {self._format_detail_value(getattr(task, 'output_dir', ''))}",
            "",
            "[다운로드 옵션]",
            f"모드: {'음원 추출' if getattr(task, 'extract_audio', False) else '영상 다운로드'}",
            f"포맷 selector: {self._format_detail_value(getattr(task, 'format_mode', ''))}",
            f"오디오 포맷: {self._format_detail_value(getattr(task, 'audio_format', ''))}",
            f"이어받기: {getattr(task, 'continue_download', False)}",
            f"재시도 횟수: {self._format_detail_value(getattr(task, 'retries', None))}",
            f"작업 재시도 잔여: {self._format_detail_value(getattr(task, 'task_retry_budget', None))}",
            f"ffmpeg 경로: {self._format_detail_value(getattr(task, 'ffmpeg_path', None))}",
            f"archive 경로: {self._format_detail_value(getattr(task, 'archive_path', None))}",
            f"브라우저 쿠키: {cookies_text}",
            f"cookies.txt: {cookies_file_text}",
            "",
            "[진행률]",
            f"상태값: {self._format_detail_value(progress.get('status'))}",
            f"진행률: {self._format_detail_value(progress.get('percent'))}%",
            f"속도: {self._format_speed(progress.get('speed'))}",
            f"남은 시간: {self._format_eta(progress.get('eta'))}",
            f"받은 바이트: {self._format_detail_value(progress.get('downloaded_bytes'))}",
            f"전체 바이트: {self._format_detail_value(progress.get('total_bytes'))}",
            f"파일명: {self._format_detail_value(progress.get('filename'))}",
            "",
            "[오류]",
            error_message.strip() or "-",
        ]
        return "\n".join(lines)

    @Slot()
    def _on_show_selected_task_details(self) -> None:
        task_id = self._selected_task_id()
        if not task_id:
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("작업 상세")
        dialog.resize(760, 540)

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        viewer = QTextEdit(dialog)
        viewer.setReadOnly(True)
        viewer.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        viewer.setPlainText(self._build_task_detail_text(task_id))
        layout.addWidget(viewer, 1)

        close_btn = QPushButton("닫기", dialog)
        close_btn.setObjectName("secondaryButton")
        close_btn.setMinimumHeight(38)
        close_btn.clicked.connect(dialog.accept)
        layout.addWidget(close_btn, 0, Qt.AlignmentFlag.AlignRight)

        dialog.exec()

    @Slot()
    def _on_pause_selected_task(self) -> None:
        task_id = self._selected_task_id()
        if task_id and self.queue.pause_task(task_id):
            self._update_task_action_buttons()

    @Slot()
    def _on_resume_selected_task(self) -> None:
        task_id = self._selected_task_id()
        if task_id and self.queue.resume_task(task_id):
            self._update_task_action_buttons()

    @Slot()
    def _on_cancel_selected_task(self) -> None:
        task_id = self._selected_task_id()
        if task_id and self.queue.cancel_task(task_id):
            self._update_task_action_buttons()

    @Slot()
    def _on_remove_selected_task(self) -> None:
        task_id = self._selected_task_id()
        if task_id and self.queue.remove_task(task_id):
            self._update_task_action_buttons()

    @Slot()
    def _on_browse_output_folder(self) -> None:
        current = self._selected_output_dir()
        selected = QFileDialog.getExistingDirectory(self, "저장 폴더 선택", current)
        if not selected:
            return

        path = Path(selected).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        self.config.default_output_dir = str(path.resolve())
        self.output_dir_input.setText(self.config.default_output_dir)
        self.queue.default_output_dir = path
        self._persist_config()

    @Slot()
    def _on_browse_cookie_file(self) -> None:
        current_dir = str(Path(self._selected_output_dir()).expanduser())
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select cookies.txt",
            current_dir,
            "Cookie files (*.txt);;All files (*)",
        )
        if not selected:
            return

        path = Path(selected).expanduser()
        if not path.is_file():
            QMessageBox.warning(self, "cookies.txt", "Selected cookie file was not found.")
            return
        self.cookie_file_input.setText(str(path.resolve()))

    @Slot()
    def _on_clear_cookie_file(self) -> None:
        self.cookie_file_input.clear()

    @Slot()
    def _on_open_cookie_guide(self) -> None:
        QDesktopServices.openUrl(QUrl(COOKIE_EXPORT_GUIDE_URL))

    @Slot()
    def _on_open_output_folder(self) -> None:
        selected_rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        task_output_dir = self._resolve_output_dir_from_row(selected_rows[0].row()) if selected_rows else ""
        path = Path(task_output_dir or self._selected_output_dir()).expanduser()
        path.mkdir(parents=True, exist_ok=True)

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def _stop_format_probe_worker(self) -> None:
        workers = [worker for worker in [self._format_probe_worker, *self._stale_format_probe_workers] if worker is not None]
        for worker in workers:
            if worker.isRunning():
                worker.requestInterruption()
                worker.quit()
                worker.wait(12000)
        self._format_probe_worker = None
        self._stale_format_probe_workers = []

    def _stop_playlist_probe_worker(self) -> None:
        worker = self._playlist_probe_worker
        if worker is None:
            return
        if worker.isRunning():
            worker.requestInterruption()
            worker.quit()
            worker.wait(12000)
        self._playlist_probe_worker = None

    def closeEvent(self, event) -> None:
        self._stop_format_probe_worker()
        self._stop_playlist_probe_worker()
        self.queue.shutdown()
        super().closeEvent(event)

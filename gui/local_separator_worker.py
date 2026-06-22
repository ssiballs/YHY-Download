"""Worker for local media separation."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal, Slot

from core.local_media_separator import (
    LocalMediaSeparator,
    LocalSeparatorError,
    LocalSeparatorOptions,
)


@dataclass(frozen=True)
class LocalSeparatorWorkerConfig:
    input_file: str
    output_dir: str
    ffmpeg_path: str | None
    extract_audio: bool = True
    create_video_only: bool = True
    audio_format: str = "m4a"


class LocalSeparatorWorker(QThread):
    log_signal = Signal(str)
    completed_signal = Signal(dict)
    error_signal = Signal(str)

    def __init__(self, config: LocalSeparatorWorkerConfig, parent=None) -> None:
        super().__init__(parent)
        self._config = config
        self._separator: LocalMediaSeparator | None = None
        self._cancel_requested = False

    @Slot()
    def run(self) -> None:
        try:
            self._separator = LocalMediaSeparator(
                ffmpeg_path=self._config.ffmpeg_path,
                log_callback=self.log_signal.emit,
            )
            if self._cancel_requested or self.isInterruptionRequested():
                self.error_signal.emit("작업이 취소되었습니다.")
                return

            result = self._separator.split(
                input_file=self._config.input_file,
                output_dir=self._config.output_dir,
                options=LocalSeparatorOptions(
                    extract_audio=self._config.extract_audio,
                    create_video_only=self._config.create_video_only,
                    audio_format=self._config.audio_format,
                ),
            )
            self.completed_signal.emit(
                {
                    "input_file": str(result.input_file),
                    "output_dir": str(Path(self._config.output_dir)),
                    "output_files": [str(path) for path in result.output_files],
                }
            )
        except LocalSeparatorError as exc:
            self.error_signal.emit(str(exc))
        except Exception as exc:  # pragma: no cover
            self.error_signal.emit(str(exc))
        finally:
            self._separator = None

    @Slot()
    def request_cancel(self) -> None:
        self._cancel_requested = True
        self.requestInterruption()
        if self._separator is not None:
            self._separator.request_cancel()


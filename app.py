"""YHY-Download 실행 진입점."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from core.config import AppConfig
from core.resume_policy import ResumePolicy
from gui.main_window import MainWindow
from utils.logger import build_logger


def main() -> None:
    config_path = Path.home() / ".yhy-download" / "config.json"
    config = AppConfig.from_file(str(config_path))
    config.resolve_paths()
    config.to_file(str(config_path))

    # PyInstaller 실행 시 번들 내 assets 위치를 우선 탐색해 ffmpeg 경로를 보정한다.
    runtime_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    bundled_ffmpeg = runtime_root / "assets" / "ffmpeg.exe"
    if bundled_ffmpeg.exists():
        if not config.ffmpeg_path or not Path(config.ffmpeg_path).exists():
            config.ffmpeg_path = str(bundled_ffmpeg)

    logger = build_logger("yhy_download", config.workspace)
    logger.info("YHY-Download started")

    if not config.ffmpeg_path:
        logger.warning("ffmpeg.exe path is not set. ffmpeg.exe must be available in assets or config.ffmpeg_path.")
    elif not Path(config.ffmpeg_path).exists():
        logger.warning("Configured ffmpeg.exe is not found: %s", config.ffmpeg_path)

    resume_policy = ResumePolicy(
        archive_path=config.archive.path(config.workspace),
        temp_root=str(Path(config.workspace) / "temp"),
        marker_path=str(Path(config.workspace) / "resume_markers.txt"),
        partial_ttl_days=config.resume.partial_ttl_days,
        keep_partial_seconds=config.resume.keep_partial_seconds,
        enable_partial_cleanup=config.resume.enable_partial_cleanup,
    )

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow(config=config, logger=logger, resume_policy=resume_policy)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

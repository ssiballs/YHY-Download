"""로컬 파일 로깅 유틸.\n\n- 앱 실행 로그를 파일/콘솔에 동시 출력\n- 파일명 타임스탬프 기반 롤링 없이 날짜 단위 보관\n"""
from __future__ import annotations

from pathlib import Path
import logging
from datetime import datetime


def build_logger(name: str, log_dir: str) -> logging.Logger:
    """앱 전체에서 공유 가능한 기본 로거를 반환."""
    log_root = Path(log_dir).expanduser()
    log_root.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)

    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    file_handler = logging.FileHandler(
        log_root / f"{datetime.now().strftime('%Y-%m-%d')}.log",
        encoding="utf-8",
    )
    file_handler.setLevel(logging.INFO)

    fmt = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
        "%Y-%m-%d %H:%M:%S",
    )
    console.setFormatter(fmt)
    file_handler.setFormatter(fmt)

    logger.addHandler(console)
    logger.addHandler(file_handler)
    logger.propagate = False
    return logger

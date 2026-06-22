"""파일명 및 경로 보조 유틸.\n\n- 파일명 sanitize\n- 윈도우 경로 길이 제한 대응\n- 안전한 경로 결합\n"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable
import re


INVALID_CHARS = r'[<>:"/\\|?*]'


def sanitize_filename(name: str, max_len: int = 180) -> str:
    """Windows/Unix 공통으로 안전한 파일명으로 정리."""
    if not name:
        return "untitled"
    text = re.sub(INVALID_CHARS, "_", name.strip())
    text = text.replace("\u0000", "")
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text:
        text = "untitled"
    return text[:max_len]


def safe_join(base: str, *parts: str) -> str:
    """상위 폴더 침범 없이 경로를 결합."""
    base_path = Path(base).expanduser()
    out = base_path
    for p in parts:
        out = out / p
    return str(out)


def enforce_path_length(path: str, max_chars: int = 240) -> str:
    """너무 긴 경로는 파일명만 절단해 윈도우 제한을 회피."""
    path_obj = Path(path)
    if len(str(path_obj)) <= max_chars:
        return str(path_obj)

    parent = path_obj.parent
    stem = path_obj.stem
    suffix = path_obj.suffix
    budget = max(12, max_chars - len(str(parent)) - len(suffix) - 2)
    trimmed = stem[:budget]
    return str(parent / f"{trimmed}{suffix}")


def split_lines(lines: Iterable[str], width: int) -> list[str]:
    """로그/푸터 표시용 텍스트를 고정 길이로 절단."""
    out: list[str] = []
    for line in lines:
        if len(line) <= width:
            out.append(line)
            continue
        while len(line) > width:
            out.append(line[:width])
            line = line[width:]
        if line:
            out.append(line)
    return out

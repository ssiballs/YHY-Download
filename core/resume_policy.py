"""Resilience policy for download markers and temporary files."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import hashlib
import json
import time
from typing import Any, Iterable


@dataclass
class ResumePolicy:
    """Maintain lightweight completion markers and temp-file cleanup."""

    archive_path: str
    temp_root: str
    marker_path: str | None = None
    enable_partial_cleanup: bool = True
    partial_ttl_days: int = 7
    keep_partial_seconds: int = 30

    def __post_init__(self) -> None:
        self.archive = Path(self.archive_path).expanduser()
        self.archive.parent.mkdir(parents=True, exist_ok=True)
        self.archive.touch(exist_ok=True)

        marker_source = self.marker_path or str(self.archive.with_name("resume_markers.txt"))
        self.marker_file = Path(marker_source).expanduser()
        self.marker_file.parent.mkdir(parents=True, exist_ok=True)
        self.marker_file.touch(exist_ok=True)
        self.completed_file = self.marker_file.with_suffix(".files.json")
        self.completed_file.touch(exist_ok=True)

        self.temp_dir = Path(self.temp_root).expanduser()
        self.temp_dir.mkdir(parents=True, exist_ok=True)

    def _archive_marker(self, key: str) -> str:
        """Build a namespaced completion marker from an arbitrary request key."""
        digest = hashlib.sha1(key.encode("utf-8", errors="ignore")).hexdigest()
        return f"resume:{digest}"

    def is_downloaded(self, key: str) -> bool:
        """Return whether the request key is already marked completed."""
        marker = self._archive_marker(key)
        with self.marker_file.open("r", encoding="utf-8", errors="ignore") as file:
            for line in file:
                if line.strip() == marker:
                    return True
        return False

    def touch_archive(self, key: str) -> None:
        """Record a completed request key only once."""
        if self.is_downloaded(key):
            return
        with self.marker_file.open("a", encoding="utf-8") as file:
            file.write(f"{self._archive_marker(key)}\n")

    def _load_completed_files(self) -> dict[str, dict[str, Any]]:
        try:
            with self.completed_file.open("r", encoding="utf-8") as file:
                raw = json.load(file)
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {
            str(marker): record
            for marker, record in raw.items()
            if isinstance(record, dict)
        }

    def _save_completed_files(self, records: dict[str, dict[str, Any]]) -> None:
        self.completed_file.parent.mkdir(parents=True, exist_ok=True)
        temp_file = self.completed_file.with_suffix(f"{self.completed_file.suffix}.tmp")
        with temp_file.open("w", encoding="utf-8") as file:
            json.dump(records, file, ensure_ascii=False, indent=2, sort_keys=True)
        temp_file.replace(self.completed_file)

    def record_completed_files(self, key: str, files: Iterable[str | Path]) -> None:
        """Persist final output files for a completed request key."""
        cleaned: list[str] = []
        seen: set[str] = set()
        for file in files:
            raw = str(file or "").strip()
            if not raw:
                continue
            try:
                path = Path(raw).expanduser().resolve()
            except OSError:
                path = Path(raw).expanduser()
            value = str(path)
            if value in seen:
                continue
            seen.add(value)
            cleaned.append(value)

        if not cleaned:
            return

        records = self._load_completed_files()
        records[self._archive_marker(key)] = {
            "files": cleaned,
            "updated_at": time.time(),
        }
        self._save_completed_files(records)

    def completed_files(self, key: str) -> list[Path]:
        """Return recorded output files for a completed request key."""
        record = self._load_completed_files().get(self._archive_marker(key), {})
        files = record.get("files") if isinstance(record, dict) else []
        if not isinstance(files, list):
            return []
        return [Path(str(file)).expanduser() for file in files if str(file or "").strip()]

    def existing_files(self, key: str, output_dir: str | Path | None = None) -> list[Path]:
        """Return recorded output files that still exist, optionally inside output_dir."""
        existing = [path for path in self.completed_files(key) if path.exists()]
        if output_dir is None:
            return existing

        try:
            root = Path(output_dir).expanduser().resolve()
        except OSError:
            root = Path(output_dir).expanduser()

        filtered: list[Path] = []
        for path in existing:
            try:
                resolved = path.resolve()
                if resolved == root or resolved.is_relative_to(root):
                    filtered.append(path)
            except OSError:
                continue
        return filtered

    def temp_path(self, url: str, idx: int = 0) -> Path:
        """Return a deterministic partial-file path for a URL."""
        safe_name = hashlib.sha1(url.encode("utf-8", errors="ignore")).hexdigest()
        return self.temp_dir / f"{safe_name}_{idx:02d}.part"

    def iter_partial_paths(self, url: str) -> Iterable[Path]:
        """Yield partial paths for the given URL."""
        base = hashlib.sha1(url.encode("utf-8", errors="ignore")).hexdigest()
        for path in self.temp_dir.glob(f"{base}_*.part*"):
            yield path

    def can_retry_immediately(self, url: str) -> bool:
        """Prefer continue/resume when a recent partial file exists."""
        now = time.time()
        for path in self.iter_partial_paths(url):
            try:
                if now - path.stat().st_mtime < self.keep_partial_seconds:
                    return True
            except OSError:
                continue
        return False

    def cleanup_old_partials(self) -> list[Path]:
        """Delete expired partial download files."""
        if not self.enable_partial_cleanup or self.partial_ttl_days <= 0:
            return []

        cutoff = time.time() - (self.partial_ttl_days * 24 * 60 * 60)
        removed: list[Path] = []
        for path in self.temp_dir.glob("*.part*"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
                    removed.append(path)
            except OSError:
                continue
        return removed

    def ensure_consistency(self) -> None:
        """Ensure all working files/directories exist."""
        self.archive.touch(exist_ok=True)
        self.marker_file.touch(exist_ok=True)
        self.completed_file.touch(exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)

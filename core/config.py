"""???꾩껜 ?ㅼ젙 紐⑤뜽."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional
import json
import shutil


DEFAULT_VIDEO_FORMAT = (
    "bestvideo[height<=4320][ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a][acodec^=mp4a]/"
    "bestvideo[height<=4320][vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
    "best[ext=mp4][vcodec^=avc1][acodec^=mp4a]"
)
_LEGACY_DEFAULT_VIDEO_FORMAT = "bestvideo[height<=4320]+bestaudio/best"
_BROKEN_DEFAULT_VIDEO_FORMAT = "bestvideo[height<=4320]+bestaudio/bestvideo+bestaudio/best"


def _default_data_dir() -> Path:
    """湲곕낯 ?뚰겕?ㅽ럹?댁뒪 寃쎈줈."""
    return Path.home() / "YHY-Download"


def _resolve_ffmpeg_path(value: Optional[str]) -> Optional[str]:
    """설정/환경에서 ffmpeg 실행 파일의 실제 경로를 찾는다."""
    candidates: list[Path] = []

    if value:
        raw = str(value).strip()
        if raw:
            path = Path(raw).expanduser()
            if path.is_dir():
                candidates.extend([path / "ffmpeg.exe", path / "ffmpeg"])
            else:
                candidates.append(path)

            for probe in (raw, path.name):
                found = shutil.which(probe)
                if found:
                    candidates.append(Path(found))
    else:
        base = Path(__file__).resolve().parents[1]
        candidates.extend(
            [
                base / "assets" / "ffmpeg.exe",
                base / "assets" / "ffmpeg",
            ]
        )
        found = shutil.which("ffmpeg")
        if found:
            candidates.append(Path(found))

    for candidate in candidates:
        try:
            if candidate.exists():
                return str(candidate.resolve())
        except OSError:
            continue
    return None


def _normalize_default_format(value: Any) -> str:
    """잘못 저장된 기본 포맷 문자열을 보정한다."""
    raw = str(value or "").strip()
    if not raw or raw in {_LEGACY_DEFAULT_VIDEO_FORMAT, _BROKEN_DEFAULT_VIDEO_FORMAT}:
        return DEFAULT_VIDEO_FORMAT
    return raw


def _default_ffmpeg_path() -> Optional[str]:
    """assets 또는 PATH에서 기본 ffmpeg 경로를 찾는다."""
    return _resolve_ffmpeg_path(None)


@dataclass
class ArchiveConfig:
    """以묐났 諛⑹???archive ?ㅼ젙."""

    enabled: bool = True
    filename: str = "download_archive.txt"

    def path(self, workspace: str) -> str:
        return str(Path(workspace).expanduser() / self.filename)


@dataclass
class ResumeConfig:
    """?ш컻 ?뺤콉."""

    enable_partial_cleanup: bool = True
    partial_ttl_days: int = 7
    keep_partial_seconds: int = 30


@dataclass
class DownloadPolicy:
    """?ㅼ슫濡쒕뱶 湲곕낯 ?뺤콉."""

    default_format: str = DEFAULT_VIDEO_FORMAT
    audio_format: str = "mp3"
    retries: int = 8
    max_concurrent: int = 2
    enable_ffmpeg_copy_merge: bool = True
    continue_download: bool = True
    use_aria2: bool = False
    playlist_mix_max_items: int = 50

    def default_ydl_opts(self) -> Dict[str, Any]:
        opts: Dict[str, Any] = {
            "restrictfilenames": False,
            "windowsfilenames": True,
            "retries": max(0, int(self.retries)),
            "fragment_retries": max(0, int(self.retries)),
            "file_access_retries": max(0, int(self.retries)),
            "retry_sleep": 2,
        }
        if self.use_aria2:
            opts["external_downloader"] = "aria2c"
            opts["external_downloader_args"] = ["-x", "8", "-s", "8", "-k", "1M"]
        return opts


@dataclass
class UIConfig:
    """UI 湲곕낯媛?"""

    auto_scroll: bool = True
    show_toast: bool = True
    min_window_width: int = 980
    min_window_height: int = 700


@dataclass
class AppConfig:
    """?꾩껜 ???ㅼ젙 DTO."""

    app_version: str = "0.1.0"
    workspace: str = field(default_factory=lambda: str(_default_data_dir()))
    ffmpeg_path: Optional[str] = field(default_factory=_default_ffmpeg_path)
    default_output_dir: str = field(default_factory=lambda: str(_default_data_dir() / "downloads"))
    archive: ArchiveConfig = field(default_factory=ArchiveConfig)
    resume: ResumeConfig = field(default_factory=ResumeConfig)
    policy: DownloadPolicy = field(default_factory=DownloadPolicy)
    ui: UIConfig = field(default_factory=UIConfig)

    @staticmethod
    def _normalize_path(value: str) -> str:
        return str(Path(value).expanduser().resolve())

    @classmethod
    def from_file(cls, path: str) -> "AppConfig":
        """JSON 파일에서 설정을 읽어옵니다."""
        cfg_path = Path(path).expanduser()
        if not cfg_path.exists():
            return cls()
        with cfg_path.open("r", encoding="utf-8") as f:
            raw = json.load(f)

        defaults = cls()
        raw_policy = dict(raw.get("policy", {}))
        raw_policy["default_format"] = _normalize_default_format(
            raw_policy.get("default_format", defaults.policy.default_format)
        )

        return cls(
            app_version=raw.get("app_version", defaults.app_version),
            workspace=raw.get("workspace", defaults.workspace),
            ffmpeg_path=raw.get("ffmpeg_path", defaults.ffmpeg_path),
            default_output_dir=raw.get("default_output_dir", defaults.default_output_dir),
            archive=ArchiveConfig(**raw.get("archive", {})), 
            resume=ResumeConfig(**raw.get("resume", {})), 
            policy=DownloadPolicy(**raw_policy), 
            ui=UIConfig(**raw.get("ui", {})), 
        )
    def to_file(self, path: str) -> None:
        """JSON ?뚯씪濡????"""
        cfg_path = Path(path).expanduser()
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        with cfg_path.open("w", encoding="utf-8") as f:
            json.dump(self.as_dict(), f, ensure_ascii=False, indent=2)

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def resolve_paths(self) -> None:
        """寃쎈줈 ?뺢퇋??諛??꾩닔 ?대뜑 ?앹꽦."""
        self.workspace = self._normalize_path(self.workspace)
        self.default_output_dir = self._normalize_path(self.default_output_dir)
        self.ffmpeg_path = _resolve_ffmpeg_path(self.ffmpeg_path)
        self.policy.default_format = _normalize_default_format(self.policy.default_format)

        Path(self.workspace).mkdir(parents=True, exist_ok=True)
        Path(self.default_output_dir).mkdir(parents=True, exist_ok=True)

        if self.policy.max_concurrent < 1:
            self.policy.max_concurrent = 1
        if self.policy.playlist_mix_max_items < 1:
            self.policy.playlist_mix_max_items = 1



"""Local video/audio separation with ffmpeg."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


LogCallback = Callable[[str], None]


AUDIO_FORMATS = ("m4a", "mp3", "wav", "flac")
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


@dataclass(frozen=True)
class LocalSeparatorOptions:
    extract_audio: bool = True
    create_video_only: bool = True
    audio_format: str = "m4a"


@dataclass(frozen=True)
class LocalSeparatorResult:
    input_file: Path
    output_files: tuple[Path, ...]


class LocalSeparatorError(RuntimeError):
    """Raised when local media separation fails."""


class LocalMediaSeparator:
    """Run local ffmpeg jobs without touching the download queue."""

    def __init__(self, ffmpeg_path: str | None, log_callback: LogCallback | None = None) -> None:
        self.ffmpeg_path = self._resolve_ffmpeg_path(ffmpeg_path)
        self.log = log_callback or (lambda _message: None)
        self._process: subprocess.Popen[str] | None = None
        self._cancel_requested = False

    def request_cancel(self) -> None:
        self._cancel_requested = True
        process = self._process
        if process and process.poll() is None:
            self.log("작업 중지 요청")
            process.terminate()

    def split(
        self,
        input_file: str | Path,
        output_dir: str | Path,
        options: LocalSeparatorOptions,
    ) -> LocalSeparatorResult:
        source = Path(input_file).expanduser()
        target_dir = Path(output_dir).expanduser()
        if not source.is_file():
            raise LocalSeparatorError(f"입력 파일이 없습니다: {source}")
        if not options.extract_audio and not options.create_video_only:
            raise LocalSeparatorError("오디오 추출 또는 무음 영상 생성 중 하나 이상 선택하세요.")

        audio_format = options.audio_format.lower().strip()
        if audio_format not in AUDIO_FORMATS:
            raise LocalSeparatorError(f"지원하지 않는 오디오 형식입니다: {audio_format}")

        target_dir.mkdir(parents=True, exist_ok=True)
        outputs: list[Path] = []
        base_name = _safe_name(source.stem)

        if options.extract_audio:
            audio_output = _unique_path(target_dir / f"{base_name}_audio.{audio_format}")
            self._extract_audio(source, audio_output, audio_format)
            outputs.append(audio_output)

        if options.create_video_only:
            video_output = _unique_path(target_dir / f"{base_name}_video_only{_video_suffix(source)}")
            try:
                self._create_video_only_copy(source, video_output)
            except LocalSeparatorError:
                if self._cancel_requested:
                    raise
                fallback_output = _unique_path(target_dir / f"{base_name}_video_only.mp4")
                self.log("영상 스트림 복사 실패. H.264 MP4로 다시 인코딩합니다.")
                self._create_video_only_transcoded(source, fallback_output)
                video_output = fallback_output
            outputs.append(video_output)

        return LocalSeparatorResult(input_file=source, output_files=tuple(outputs))

    def _extract_audio(self, source: Path, final_output: Path, audio_format: str) -> None:
        self.log(f"오디오 추출 시작: {final_output.name}")
        command = [
            self.ffmpeg_path,
            "-y",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-vn",
        ]
        if audio_format == "m4a":
            command += ["-c:a", "aac", "-b:a", "192k"]
        elif audio_format == "mp3":
            command += ["-c:a", "libmp3lame", "-b:a", "192k"]
        elif audio_format == "wav":
            command += ["-c:a", "pcm_s16le"]
        elif audio_format == "flac":
            command += ["-c:a", "flac"]
        command.append(str(_part_path(final_output)))
        self._run_to_final(command, final_output)

    def _create_video_only_copy(self, source: Path, final_output: Path) -> None:
        self.log(f"무음 영상 생성 시작: {final_output.name}")
        command = [
            self.ffmpeg_path,
            "-y",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-an",
            "-c:v",
            "copy",
            str(_part_path(final_output)),
        ]
        self._run_to_final(command, final_output)

    def _create_video_only_transcoded(self, source: Path, final_output: Path) -> None:
        command = [
            self.ffmpeg_path,
            "-y",
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            str(_part_path(final_output)),
        ]
        self._run_to_final(command, final_output)

    def _run_to_final(self, command: list[str], final_output: Path) -> None:
        part_output = _part_path(final_output)
        _delete_if_exists(part_output)
        try:
            self._run(command)
            if self._cancel_requested:
                raise LocalSeparatorError("작업이 취소되었습니다.")
            if not part_output.is_file() or part_output.stat().st_size <= 0:
                raise LocalSeparatorError(f"출력 파일을 만들지 못했습니다: {final_output.name}")
            part_output.replace(final_output)
            self.log(f"생성 완료: {final_output}")
        except Exception:
            _delete_if_exists(part_output)
            raise

    def _run(self, command: list[str]) -> None:
        if self._cancel_requested:
            raise LocalSeparatorError("작업이 취소되었습니다.")

        self.log("$ " + " ".join(_quote(arg) for arg in command))
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self._process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        try:
            assert self._process.stdout is not None
            for line in self._process.stdout:
                if self._cancel_requested:
                    self.request_cancel()
                    break
                line = line.strip()
                if line:
                    self.log(line)
            code = self._process.wait()
            if self._cancel_requested:
                raise LocalSeparatorError("작업이 취소되었습니다.")
            if code != 0:
                raise LocalSeparatorError(f"ffmpeg 실패: exit code {code}")
        finally:
            self._process = None

    @staticmethod
    def _resolve_ffmpeg_path(value: str | None) -> str:
        raw = str(value or "").strip()
        if raw:
            path = Path(raw).expanduser()
            if path.is_dir():
                for name in ("ffmpeg.exe", "ffmpeg"):
                    candidate = path / name
                    if candidate.exists():
                        return str(candidate)
            if path.exists():
                return str(path)
        found = shutil_which("ffmpeg")
        if found:
            return found
        raise LocalSeparatorError("ffmpeg 실행 파일을 찾지 못했습니다. 설정의 ffmpeg 경로를 확인하세요.")


def shutil_which(name: str) -> str | None:
    from shutil import which

    return which(name)


def _safe_name(value: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", value).strip(" ._")
    return cleaned[:120] or "media"


def _video_suffix(path: Path) -> str:
    suffix = path.suffix.lower()
    return suffix if suffix in VIDEO_EXTENSIONS else ".mp4"


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(1, 10000):
        candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise LocalSeparatorError(f"사용 가능한 파일명을 만들지 못했습니다: {path}")


def _part_path(path: Path) -> Path:
    return path.with_name(f"{path.stem}.part{path.suffix}")


def _delete_if_exists(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _quote(value: str) -> str:
    return f'"{value}"' if re.search(r"\s", value) else value


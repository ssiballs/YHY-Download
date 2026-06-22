# YHY-Download

Python 3.10+ + PySide6 + yt-dlp 기반의 데스크톱 다운로드 매니저입니다.

## 핵심 기능

- YouTube 4K, Instagram/TikTok Shorts, MP3 오디오 추출 지원
- YouTube 재생목록 일괄 가져오기 및 4K 큐 등록
- asyncio 미사용, PySide6 `QThread + QObject` 기반의 백그라운드 처리
- 6단계 상태 머신: `Queued`, `Running`, `Paused`, `Completed`, `Failed`, `Canceled`
- 선택 작업 일시정지/재개/취소/삭제 제어
- 선택 작업 상세 보기: 실패 원문, URL, 출력 폴더, 포맷, 진행률 확인
- `download_archive`/`continuedl`/`retries` 기반 재개/복구 정책
- 브라우저 쿠키/세션 공유: Chrome/Edge/Firefox `cookiesfrombrowser` 선택 지원
- YouTube Mix/동적 재생목록은 `playlist_mix_max_items` 제한 적용
- 병합 단계 CPU/IO 부하 완화를 위한 `ffmpeg -c:v copy -c:a copy`

## 실행 방법

### 1) 의존성 설치

```bash
pip install -r requirements.txt
```

### 2) 실행

```bash
python app.py
```

## 디렉토리 구조

```text
YHY-Download/
├── app.py
├── build.spec
├── assets/
│   ├── ffmpeg.exe   # 선택: 없으면 PATH에서 탐색
│   └── ffprobe.exe  # 선택: 없으면 PATH에서 탐색
├── core/
│   ├── config.py
│   ├── playlist.py
│   ├── queue_manager.py
│   ├── ytdlp_client.py
│   └── resume_policy.py
├── gui/
│   ├── main_window.py
│   ├── workers.py
│   └── viewmodels.py
├── tools/
│   └── integration_smoke.py
└── utils/
    ├── file_ops.py
    └── logger.py
```

## 설정 파일

- 위치: `%USERPROFILE%\.yhy-download\config.json`
- 앱 시작 시 `config.json`을 읽고, 없으면 기본값으로 생성합니다.
- 실행 후 `max_concurrent` 변경은 즉시 큐 스케줄러에 반영됩니다.

## 주요 동작

- 작업 등록: URL + 출력 폴더 + 프리셋 + 브라우저 쿠키 옵션으로 큐에 추가
- 재생목록 등록: URL 입력 후 `재생목록 가져오기` 버튼으로 미리보기 확인, 전체/범위/개별 선택 추가
- 재생목록 미리보기: 삭제됨/비공개/URL 없음/중복 항목은 등록 불가 사유를 표시하고 큐 등록에서 제외
- 재생목록 진행 요약: 가져온 재생목록별 처리/완료/진행/대기/실패/스킵 개수를 큐 상단에 표시
- 재생목록 저장 구조: `{다운로드 루트}/{재생목록 제목}/{영상 파일}`
- 작업 제어: 큐에서 행을 선택한 뒤 일시정지/재개/취소/삭제
- 오류 확인: 실패 항목을 선택한 뒤 상세 버튼으로 실패 원문과 작업 옵션 확인
- 상태 업데이트: `progress_hooks`는 UI를 직접 수정하지 않고 Worker Signal을 통해 전달
- 실패 처리: 재시도/복구 정책을 거쳐 `download_archive` 및 `.part` 기반으로 이어받기

## 보안/운영 주의

- `ffmpeg.exe`/`ffprobe.exe`는 `assets/` 폴더 또는 PATH를 통해 제공해야 합니다. 없으면 MP3 변환과 고화질 병합은 제한됩니다.
- `cookiesfrombrowser`는 브라우저 세션 기반 정식 접근을 위한 옵션이며, UI에서 Chrome/Edge/Firefox 중 선택할 수 있습니다.
- YouTube Mix처럼 끝이 불명확한 재생목록은 기본 최대 50개만 가져옵니다. 설정 파일의 `policy.playlist_mix_max_items`로 조정할 수 있습니다.
- 정책 설정은 `core/config.py`의 기본값을 기반으로 동작합니다.

## 검사

```bash
python -m unittest discover -s tests -v
```

## 실제 URL 통합 스모크

기본 실행은 품질 조회만 수행합니다.

```bash
python tools/integration_smoke.py "https://example.com/video-url"
```

실제 다운로드, archive 기록, 중복 스킵 흐름까지 확인하려면 `--download`를 붙입니다.

```bash
python tools/integration_smoke.py "https://example.com/video-url" --download --preset video
python tools/integration_smoke.py "https://example.com/video-url" --download --preset audio --cookies-browser chrome
```

## 실행 파일 빌드

```bash
pyinstaller build.spec
```

- `build.spec`에는 `assets/` 또는 PATH의 `ffmpeg`/`ffprobe` 바이너리 번들, 주요 hidden import, splash 이미지(존재 시) 설정이 포함되어 있습니다.
- 빌드 결과물은 하나만 사용합니다: `dist/YHY-Download.exe`

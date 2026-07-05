# YHY-Download

Python 3.10+ + PySide6 + yt-dlp 기반의 데스크톱 다운로드 매니저입니다.

## 핵심 기능

## ✨ Key Features (핵심 기능)

### 📥 High-Quality Downloading (yt-dlp 기반 고화질 다운로드)
- YouTube, Instagram, TikTok 등 yt-dlp가 지원하는 URL 다운로드 지원
- 최대 4320p까지 고려한 고화질 영상 포맷 선택
- MP4 영상 다운로드 및 MP3 오디오 추출 지원

### 🔍 Auto Format Fetching (화질/오디오 포맷 자동 조회)
- 입력한 URL의 사용 가능한 영상 화질과 오디오 품질을 미리 조회
- 선택한 품질에 맞는 yt-dlp 포맷 셀렉터를 자동 생성
- 포맷 오류 발생 시 안전한 기본 셀렉터로 재시도

### 📑 Playlist Batch Processing (YouTube 재생목록 일괄 처리)
- YouTube 재생목록 URL을 분석해 다운로드 목록 미리보기 제공
- 전체 추가, 선택 추가, 범위 추가 지원
- 삭제됨/비공개/URL 없음/중복 항목은 자동으로 구분
- YouTube Mix 같은 동적 재생목록은 최대 항목 수 제한 적용
- 재생목록 제목 기준으로 폴더를 나누어 저장

### ⚙️ Download Queue Management (다운로드 큐 관리)
- 여러 작업을 큐에 등록하고 동시 다운로드 개수 조절 가능
- `Queued`, `Running`, `Paused`, `Completed`, `Failed`, `Canceled` 상태 관리
- 선택 작업 일시정지, 재개, 취소, 삭제 지원
- 진행률, 속도, 남은 시간, 실패 원인, 출력 폴더 등 상세 정보 확인 가능

### 🛡️ Resume & Anti-Duplication (이어받기와 중복 방지)
- `download_archive`, 완료 마커, 기록된 출력 파일을 활용해 중복 다운로드 방지
- `.part` 임시 파일 기반 이어받기 지원
- 오래된 임시 파일 자동 정리
- 403/포맷 오류 등 일부 실패 상황에서 자동 복구 재시도

### 🍪 Browser Cookies Support (브라우저 쿠키 및 cookies.txt 지원)
- Chrome, Edge, Firefox 브라우저 쿠키 연동 지원
- 직접 선택한 `cookies.txt` 파일 사용 가능
- Instagram 접근 제한 오류 발생 시 로컬 cookies.txt를 자동 탐색해 재시도
- 임시 쿠키 파일은 작업 후 자동 삭제

### 🎬 ffmpeg Post-Processing (ffmpeg 기반 후처리)
- 영상/오디오 병합 및 MP3 변환 지원
- PowerPoint 삽입 호환성을 위한 H.264/AAC MP4 변환 처리
- ffmpeg가 없을 경우 가능한 단일 파일 포맷으로 자동 fallback

### ✂️ Local Media Splitting (로컬 미디어 파일 분리)
- PC에 저장된 영상 파일에서 오디오만 추출
- 무음 영상 파일 생성 지원
- m4a, mp3, wav, flac 오디오 형식 지원
- 드래그 앤 드롭, 작업 로그, 중지 기능 제공

### 🖥️ Desktop GUI Application (데스크톱 앱 구성)
- PySide6 기반 Windows 데스크톱 GUI
- 백그라운드 작업은 `QThread` 기반으로 처리하여 UI 멈춤 최소화
- 설정 파일은 `%USERPROFILE%\.yhy-download\config.json`에 저장
- PyInstaller 기반 단일 실행 파일 빌드 지원
- 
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

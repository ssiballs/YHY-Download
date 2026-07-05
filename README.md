# YHY-Download

A desktop download manager built with Python 3.10+, PySide6, and yt-dlp.

## ✨ Key Features

### 📥 High-Quality Downloading
- Supports URL downloading for platforms officially supported by yt-dlp (YouTube, Instagram, TikTok, etc.).
- Intelligent video format selection targeting maximum resolution (up to 4320p).
- Supports both MP4 video downloads and MP3 audio extraction.

### 🔍 Auto Format Fetching
- Pre-fetches available video and audio qualities for the input URL.
- Automatically generates the optimal yt-dlp format selector based on user preference.
- Safe fallback to a default selector if a format error occurs.

### 📑 Playlist Batch Processing
- Analyzes YouTube playlist URLs to provide a download preview list.
- Options to add all items, specific selections, or ranges.
- Automatically filters out deleted, private, missing, or duplicate items.
- Applies a maximum item limit for dynamic playlists (e.g., YouTube Mix).
- Automatically creates subfolders based on the playlist title.

### ⚙️ Download Queue Management
- Registers multiple tasks in a queue with adjustable concurrent download limits.
- Robust state management: `Queued`, `Running`, `Paused`, `Completed`, `Failed`, and `Canceled`.
- Supports pausing, resuming, canceling, and deleting selected tasks.
- Real-time detailed info: progress, speed, ETA, error causes, and output directories.

### 🛡️ Resume & Anti-Duplication
- Prevents duplicate downloads utilizing `download_archive`, completion markers, and existing output files.
- Resumes incomplete downloads via `.part` temporary files.
- Automatically cleans up outdated temporary files.
- Auto-recovery and retry logic for specific failures (e.g., HTTP 403, format errors).

### 🍪 Browser Cookies Support
- Seamless integration with Chrome, Edge, and Firefox browser cookies.
- Supports custom `cookies.txt` files.
- Auto-scans for local `cookies.txt` to retry upon Instagram access restriction errors.
- Automatically deletes temporary cookie files after task completion.

### 🎬 ffmpeg Post-Processing
- Merges video and audio streams and converts audio to MP3.
- Forces H.264/AAC MP4 conversion to guarantee Microsoft PowerPoint insertion compatibility.
- Auto-fallback to the best available single-file format if `ffmpeg` is not found on the system.

### ✂️ Local Media Splitting
- Extracts audio tracks directly from locally saved video files.
- Generates muted (video-only) files.
- Supports m4a, mp3, wav, and flac audio formats.
- Features drag-and-drop support, detailed task logs, and a stop function.

### 🖥️ Desktop GUI Application
- Modern Windows desktop GUI powered by PySide6.
- Background tasks are delegated to `QThread` to completely eliminate UI freezing.
- Configuration is safely stored at `%USERPROFILE%\.yhy-download\config.json`.
- Supports single-executable building via PyInstaller.

---

## 🚀 Getting Started

### 1) Install Dependencies

```bash
pip install -r requirements.txt

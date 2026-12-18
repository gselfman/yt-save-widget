#!/usr/bin/env python3
"""Native messaging host for YT Save Widget.

Accepts only YouTube video URLs and downloads them with yt-dlp + FFmpeg.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

HOST_DIR = Path(__file__).resolve().parent


def downloads_dir() -> Path:
    if os.name == "nt":
        known = _windows_downloads()
        if known:
            return known
    return Path.home() / "Downloads"


def _windows_downloads() -> Path | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", wintypes.BYTE * 8),
            ]

        folder_id = GUID(0x374DE290, 0x123F, 0x4565, (wintypes.BYTE * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
        path_ptr = ctypes.c_wchar_p()
        ole32 = ctypes.windll.ole32
        shell32 = ctypes.windll.shell32
        result = shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(path_ptr))
        if result != 0 or not path_ptr.value:
            return None
        path = Path(path_ptr.value)
        ole32.CoTaskMemFree(path_ptr)
        return path
    except Exception:
        return None


def log_path() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "YTSaveWidget" / "yt-save-widget.log"
    return Path.home() / "Library" / "Logs" / "yt-save-widget.log"


LOG_PATH = log_path()
DOWNLOAD_DIR = downloads_dir()
QUALITY_HEIGHT = {"highest": None, "normal": 720, "low": 360}
QUALITY_LABEL = {"highest": "лучшее", "normal": "720p", "low": "360p"}
ALLOWED_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
PROGRESS_RE = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%")


def log(message: str) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(message.rstrip() + "\n")
    except OSError:
        pass


def read_message() -> dict[str, Any] | None:
    raw_len = sys.stdin.buffer.read(4)
    if not raw_len:
        return None
    if len(raw_len) < 4:
        return None
    length = struct.unpack("<I", raw_len)[0]
    if length <= 0 or length > 1024 * 1024:
        raise ValueError("Некорректный размер сообщения.")
    payload = sys.stdin.buffer.read(length)
    if len(payload) < length:
        return None
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Сообщение должно быть объектом.")
    return data


def send_message(message: dict[str, Any]) -> None:
    encoded = json.dumps(message, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(encoded)))
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


def which_tool(env_name: str, fallback: str) -> str | None:
    configured = os.environ.get(env_name)
    if configured and Path(configured).exists():
        return configured
    found = shutil.which(fallback)
    return found


def tool_status() -> dict[str, Any]:
    yt_dlp = which_tool("YTSAVE_YTDLP", "yt-dlp")
    ffmpeg = which_tool("YTSAVE_FFMPEG", "ffmpeg")
    ffprobe = which_tool("YTSAVE_FFPROBE", "ffprobe")
    node = which_tool("YTSAVE_NODE", "node")
    deno = which_tool("YTSAVE_DENO", "deno")
    return {
        "ytDlp": bool(yt_dlp),
        "ffmpeg": bool(ffmpeg),
        "ffprobe": bool(ffprobe),
        "jsRuntime": "deno" if deno else ("node" if node else None),
        "ytDlpPath": yt_dlp,
        "ffmpegPath": ffmpeg,
        "downloads": str(DOWNLOAD_DIR),
    }


def extract_video_id(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("Нужна ссылка http или https.")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise ValueError("Можно скачивать только ролики YouTube.")

    video_id = ""
    if host in {"youtu.be", "www.youtu.be"}:
        video_id = parsed.path.strip("/").split("/")[0]
    else:
        parts = [part for part in parsed.path.split("/") if part]
        if parts[:1] == ["watch"]:
            video_id = parse_qs(parsed.query).get("v", [""])[0]
        elif len(parts) >= 2 and parts[0] in {"shorts", "embed", "live", "v"}:
            video_id = parts[1]
        elif "v" in parse_qs(parsed.query):
            video_id = parse_qs(parsed.query).get("v", [""])[0]

    if not VIDEO_ID_RE.match(video_id or ""):
        raise ValueError("Не удалось определить ролик YouTube.")
    return video_id


def canonical_url(url: str) -> str:
    return f"https://www.youtube.com/watch?v={extract_video_id(url)}"


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\n\r\t]+', " ", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned[:150] or "youtube-video"


def unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    index = 2
    while True:
        next_candidate = directory / f"{stem} ({index}){suffix}"
        if not next_candidate.exists():
            return next_candidate
        index += 1


def video_format(quality: str) -> str:
    # Prefer H.264 + AAC so the MP4 can be remuxed instead of re-encoded.
    # Size limits use both sides because Shorts are vertical: 720p is 720x1280.
    box = {"highest": None, "normal": 1280, "low": 640}[quality]
    size = f"[width<={box}][height<={box}]" if box else ""
    return (
        f"bv*[vcodec^=avc1]{size}+ba[acodec^=mp4a]/"
        f"bv*[vcodec^=avc1]{size}+ba/"
        f"bv*{size}+ba[acodec^=mp4a]/"
        f"bv*{size}+ba/"
        f"b{size}/"
        "bv*+ba/b"
    )


def installer_hint() -> str:
    if os.name == "nt":
        return "Запустите scripts\\install-windows.bat."
    return "Запустите scripts/install-macos.sh."


def humanize_error(text: str) -> str:
    lowered = text.lower()
    mapping = [
        ("private video", "Ролик закрытый, скачать его нельзя."),
        ("video unavailable", "Ролик недоступен."),
        ("this video is not available", "Ролик недоступен."),
        ("sign in to confirm", "YouTube просит подтвердить вход. Попробуйте позже."),
        ("login required", "Для этого ролика нужен вход в аккаунт."),
        ("age", "Ролик с возрастным ограничением сейчас недоступен для скачивания."),
        ("copyright", "Ролик недоступен из-за ограничений правообладателя."),
        ("http error 429", "YouTube временно ограничил запросы. Подождите и повторите."),
        ("ffmpeg", f"Не найден FFmpeg. {installer_hint()}"),
        ("requested format is not available", "Подходящий поток не найден. Выберите другое качество."),
    ]
    for needle, message in mapping:
        if needle in lowered:
            return message
    compact = re.sub(r"\s+", " ", text).strip()
    return compact[:280] or "Не удалось скачать ролик."


def probe_codecs(path: Path, ffprobe: str) -> tuple[str | None, str | None, str | None]:
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,codec_name:format=format_name",
        "-of",
        "json",
        str(path),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "Не удалось проверить файл.")
    data = json.loads(result.stdout or "{}")
    video = audio = None
    for stream in data.get("streams") or []:
        if stream.get("codec_type") == "video" and not video:
            video = stream.get("codec_name")
        if stream.get("codec_type") == "audio" and not audio:
            audio = stream.get("codec_name")
    container = (data.get("format") or {}).get("format_name")
    return video, audio, container


def probe_duration(path: Path, ffprobe: str) -> float:
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    try:
        return max(float((result.stdout or "0").strip()), 0.0)
    except ValueError:
        return 0.0


def run_ffmpeg(cmd: list[str], duration: float, label: str) -> None:
    process = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    assert process.stderr is not None
    stderr_chunks: list[str] = []

    def drain_stderr() -> None:
        stderr_chunks.append(process.stderr.read())

    reader = threading.Thread(target=drain_stderr, daemon=True)
    reader.start()
    last_percent = -1
    for line in process.stdout:
        if not line.startswith("out_time_us="):
            continue
        try:
            out_us = int(line.split("=", 1)[1].strip())
        except ValueError:
            continue
        if duration <= 0 or out_us < 0:
            continue
        percent = min(99, max(0, int(out_us / 1_000_000 / duration * 100)))
        if percent >= last_percent + 2:
            last_percent = percent
            send_message(
                {
                    "type": "progress",
                    "stage": "finishing",
                    "percent": 96,
                    "message": f"{label} {percent}%",
                }
            )
    code = process.wait()
    reader.join(timeout=5)
    stderr = "".join(stderr_chunks)
    if code != 0:
        raise RuntimeError(humanize_error(stderr or "FFmpeg не смог собрать MP4."))


def ensure_mp4(src: Path, dest: Path, ffmpeg: str, ffprobe: str) -> None:
    video, audio, container = probe_codecs(src, ffprobe)
    is_mp4 = bool(container and "mp4" in container.split(","))
    video_ok = video in {"h264", "avc1"}
    audio_ok = audio in {None, "aac"}
    send_message({"type": "progress", "stage": "finishing", "percent": 96, "message": "Готовлю MP4"})
    partial = dest.with_name(dest.stem + ".partial.mp4")
    if partial.exists():
        partial.unlink()
    if is_mp4 and video_ok and audio_ok:
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(src),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            "-progress",
            "pipe:1",
            "-nostats",
            str(partial),
        ]
        run_ffmpeg(cmd, probe_duration(src, ffprobe), "Готовлю MP4")
    else:
        duration = probe_duration(src, ffprobe)
        encoded = False
        if sys.platform == "darwin":
            hardware = [
                ffmpeg,
                "-y",
                "-i",
                str(src),
                "-c:v",
                "h264_videotoolbox",
                "-b:v",
                "6M",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                "-progress",
                "pipe:1",
                "-nostats",
                str(partial),
            ]
            try:
                run_ffmpeg(hardware, duration, "Готовлю MP4")
                encoded = True
            except RuntimeError:
                if partial.exists():
                    partial.unlink()
        if not encoded:
            software = [
                ffmpeg,
                "-y",
                "-i",
                str(src),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                "-progress",
                "pipe:1",
                "-nostats",
                str(partial),
            ]
            run_ffmpeg(software, duration, "Готовлю MP4")
    if not partial.exists():
        raise RuntimeError("FFmpeg не смог собрать MP4.")
    partial.replace(dest)


def find_media_file(directory: Path, suffix: str) -> Path:
    files = [
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() == suffix and not path.name.endswith(".part")
    ]
    if not files:
        raise RuntimeError("Скачанный файл не найден.")
    files.sort(key=lambda item: item.stat().st_mtime, reverse=True)
    return files[0]


def run_yt_dlp(args: list[str]) -> None:
    log("yt-dlp " + " ".join(args))
    process = subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert process.stdout is not None
    collected: list[str] = []
    last_percent = -1.0
    for line in process.stdout:
        collected.append(line)
        log(line.rstrip())
        match = PROGRESS_RE.search(line)
        if match:
            percent = float(match.group(1))
            if percent - last_percent >= 1 or percent >= 99:
                last_percent = percent
                send_message(
                    {
                        "type": "progress",
                        "stage": "downloading",
                        "percent": min(percent, 95),
                        "message": f"Скачивание {percent:.0f}%",
                    }
                )
        elif "[Merger]" in line or "[ExtractAudio]" in line or "Merging" in line:
            send_message(
                {
                    "type": "progress",
                    "stage": "finishing",
                    "percent": 95,
                    "message": "Склеиваю дорожки",
                }
            )
    code = process.wait()
    if code != 0:
        raise RuntimeError(humanize_error("".join(collected[-40:])))


def download(url: str, quality: str, media_format: str) -> dict[str, Any]:
    if quality not in QUALITY_HEIGHT:
        raise ValueError("Неизвестное качество.")
    if media_format not in {"mp4", "mp3"}:
        raise ValueError("Неизвестный формат.")

    status = tool_status()
    if not status["ytDlp"]:
        raise RuntimeError(f"Не найден yt-dlp. {installer_hint()}")
    if not status["ffmpeg"] or not status["ffprobe"]:
        raise RuntimeError(f"Не найден FFmpeg. {installer_hint()}")
    if not status["jsRuntime"]:
        raise RuntimeError("Нужен Node.js или Deno для скачивания с YouTube.")

    canonical = canonical_url(url)
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    send_message({"type": "progress", "stage": "preparing", "percent": 1, "message": "Подготовка"})

    yt_dlp = status["ytDlpPath"]
    ffmpeg = status["ffmpegPath"]
    ffprobe = which_tool("YTSAVE_FFPROBE", "ffprobe")
    node = which_tool("YTSAVE_NODE", "node")
    deno = which_tool("YTSAVE_DENO", "deno")

    with tempfile.TemporaryDirectory(prefix="yt-save-") as tmp:
        tmp_dir = Path(tmp)
        output_template = str(tmp_dir / "%(title).120B [%(id)s].%(ext)s")
        cmd = [
            yt_dlp,
            "--no-playlist",
            "--newline",
            "--no-mtime",
            "--ffmpeg-location",
            str(Path(ffmpeg).parent),
            "-o",
            output_template,
            "-P",
            str(tmp_dir),
        ]
        if deno:
            cmd.extend(["--js-runtimes", f"deno:{deno}"])
        elif node:
            cmd.extend(["--js-runtimes", f"node:{node}"])

        if media_format == "mp3":
            cmd.extend(
                [
                    "-f",
                    "ba/b",
                    "-x",
                    "--audio-format",
                    "mp3",
                    "--audio-quality",
                    "192K",
                ]
            )
        else:
            cmd.extend(["-f", video_format(quality), "--merge-output-format", "mp4"])
        cmd.append(canonical)
        run_yt_dlp(cmd)

        info_title = None
        media_suffix = ".mp3" if media_format == "mp3" else ".mp4"
        try:
            downloaded = find_media_file(tmp_dir, media_suffix)
        except RuntimeError:
            leftovers = [p for p in tmp_dir.iterdir() if p.is_file() and p.suffix.lower() in {".mp4", ".webm", ".mkv", ".m4a", ".mp3"}]
            if not leftovers:
                raise
            downloaded = leftovers[0]

        video_id = extract_video_id(canonical)
        stem = downloaded.stem
        if stem.endswith(f" [{video_id}]"):
            stem = stem[: -len(f" [{video_id}]")]
        title = sanitize_filename(stem)
        label = "mp3" if media_format == "mp3" else QUALITY_LABEL[quality]
        final_name = f"{title} [{label}].{media_format}"
        final_path = unique_path(DOWNLOAD_DIR, final_name)

        if media_format == "mp3":
            send_message({"type": "progress", "stage": "finishing", "percent": 97, "message": "Сохраняю MP3"})
            shutil.move(str(downloaded), str(final_path))
        else:
            ensure_mp4(downloaded, final_path, ffmpeg, ffprobe or "ffprobe")

        return {
            "type": "done",
            "path": str(final_path),
            "filename": final_path.name,
            "title": info_title or title,
        }


def handle(message: dict[str, Any]) -> None:
    msg_type = message.get("type")
    if msg_type == "ping":
        status = tool_status()
        ready = bool(status["ytDlp"] and status["ffmpeg"] and status["ffprobe"] and status["jsRuntime"])
        send_message({"type": "pong", "ready": ready, **status})
        return
    if msg_type == "download":
        result = download(
            str(message.get("url") or ""),
            str(message.get("quality") or "highest"),
            str(message.get("format") or "mp4"),
        )
        send_message(result)
        return
    raise ValueError("Неизвестная команда.")


def configure_runtime() -> None:
    if os.name == "nt":
        extras = [
            str(HOST_DIR / ".venv" / "Scripts"),
            str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "ffmpeg" / "bin"),
            str(Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links"),
            str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs"),
        ]
    else:
        extras = [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            str(HOST_DIR / ".venv" / "bin"),
            str(Path.home() / ".nvm" / "versions" / "node" / "v22.22.0" / "bin"),
        ]
    os.environ["PATH"] = os.pathsep.join(extras + [os.environ.get("PATH", "")])
    venv_bin = HOST_DIR / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    yt_dlp = venv_bin / ("yt-dlp.exe" if os.name == "nt" else "yt-dlp")
    if yt_dlp.exists():
        os.environ.setdefault("YTSAVE_YTDLP", str(yt_dlp))
    if os.name != "nt":
        ffmpeg = Path("/opt/homebrew/bin/ffmpeg")
        ffprobe = Path("/opt/homebrew/bin/ffprobe")
        if ffmpeg.exists():
            os.environ.setdefault("YTSAVE_FFMPEG", str(ffmpeg))
        if ffprobe.exists():
            os.environ.setdefault("YTSAVE_FFPROBE", str(ffprobe))
        node = Path.home() / ".nvm" / "versions" / "node" / "v22.22.0" / "bin" / "node"
        if node.exists():
            os.environ.setdefault("YTSAVE_NODE", str(node))


def enable_windows_binary_stdio() -> None:
    if os.name != "nt":
        return
    import msvcrt

    msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
    msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)


def main() -> None:
    enable_windows_binary_stdio()
    configure_runtime()
    log(f"host started argv={sys.argv!r} cwd={os.getcwd()!r} stdin_isatty={sys.stdin.isatty()}")
    while True:
        try:
            message = read_message()
        except Exception as exc:
            log("read error: " + traceback.format_exc())
            try:
                send_message({"type": "error", "message": humanize_error(str(exc))})
            except Exception:
                log("send error failed: " + traceback.format_exc())
            continue
        if message is None:
            log("stdin closed")
            break
        log("got message " + json.dumps(message, ensure_ascii=False))
        try:
            handle(message)
        except Exception as exc:
            log("handle error: " + traceback.format_exc())
            send_message({"type": "error", "message": humanize_error(str(exc))})
    log("host stopped")


if __name__ == "__main__":
    main()

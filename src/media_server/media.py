
import hashlib
import json
import subprocess
import threading
from pathlib import Path

from config import (
    ALLOW_VIDEO_ENCODING,
    CACHE_DIR,
    FFMPEG,
    FFPROBE,
)

# These codecs have been selected for the target playback environment.
# HEVC is included because you have confirmed that your Android device
# plays HEVC successfully when it is in an MP4 container.
MP4_COPY_VIDEO_CODECS = {"h264", "hevc"}

# AAC is the preferred audio format. MP3 can also be copied into MP4.
MP4_COPY_AUDIO_CODECS = {"aac", "mp3"}

CACHE_VERSION = "3"

class UnsupportedMediaError(Exception):
    pass


class MediaProcessingError(Exception):
    pass


_lock_guard = threading.Lock()
_cache_locks: dict[str, threading.Lock] = {}


def _cache_lock(key: str) -> threading.Lock:
    with _lock_guard:
        return _cache_locks.setdefault(key, threading.Lock())


def probe(path: Path) -> dict:
    result = subprocess.run(
        [
            FFPROBE,
            "-v", "error",
            "-show_format",
            "-show_streams",
            "-of", "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    return json.loads(result.stdout)


def _first_stream(info: dict, kind: str) -> dict | None:
    return next(
        (
            stream
            for stream in info.get("streams", [])
            if stream.get("codec_type") == kind
        ),
        None,
    )


def _cache_key(path: Path) -> str:
    stat = path.stat()

    identity = (
        f"{CACHE_VERSION}:"
        f"{path.resolve()}:"
        f"{stat.st_size}:"
        f"{stat.st_mtime_ns}"
    )

    return hashlib.sha256(identity.encode()).hexdigest()


def _is_mp4_container(path: Path, info: dict) -> bool:
    # Don't rely on the extension alone: verify that ffprobe identifies
    # the file as an MP4-family container too.
    format_names = set(
        info.get("format", {}).get("format_name", "").split(",")
    )

    return (
        path.suffix.lower() in {".mp4", ".m4v"}
        and "mp4" in format_names
    )


def _can_direct_play(path: Path, video: dict, audio: dict | None, info: dict) -> bool:
    suffix = path.suffix.lower()
    format_names = set(
        info.get("format", {}).get("format_name", "").split(",")
    )

    video_codec = video.get("codec_name")
    audio_codec = audio.get("codec_name") if audio else None

    if suffix in {".mp4", ".m4v"} and "mp4" in format_names:
        return (
            video_codec in MP4_COPY_VIDEO_CODECS
            and (audio_codec is None or audio_codec in MP4_COPY_AUDIO_CODECS)
        )

    if suffix == ".webm" and "webm" in format_names:
        return (
            video_codec in {"vp8", "vp9"}
            and (audio_codec is None or audio_codec in {"opus", "vorbis"})
        )

    return False


def prepare_video(source: Path) -> tuple[Path, bool]:
    """
    Returns (playable_path, is_cached).

    Compatible MP4 files are returned directly.
    Other files are repackaged into the MP4 cache, copying compatible
    streams and transcoding only incompatible audio.
    """

    info = probe(source)

    video = _first_stream(info, "video")
    audio = _first_stream(info, "audio")

    if not video:
        raise UnsupportedMediaError("No video stream found")

    if _can_direct_play(source, video, audio, info):
        return source, False

    video_codec = video.get("codec_name")

    copy_video = video_codec in MP4_COPY_VIDEO_CODECS

    if not copy_video and not ALLOW_VIDEO_ENCODING:
        raise UnsupportedMediaError(
            f"Video codec {video_codec!r} requires video re-encoding"
        )

    copy_audio = (
        audio is not None
        and audio.get("codec_name") in MP4_COPY_AUDIO_CODECS
    )

    key = _cache_key(source)
    destination = CACHE_DIR / f"{key}.mp4"

    if destination.is_file():
        return destination, True

    with _cache_lock(key):
        if destination.is_file():
            return destination, True

        CACHE_DIR.mkdir(parents=True, exist_ok=True)

        temporary = CACHE_DIR / f"{key}.tmp.mp4"

        command = [
            FFMPEG,
            "-hide_banner",
            "-loglevel", "error",
            "-nostdin",
            "-y",
            "-i", str(source),
            "-map", f"0:{video['index']}",
        ]

        if audio:
            command += ["-map", f"0:{audio['index']}"]

        command += ["-sn", "-dn"]

        if copy_video:
            command += ["-c:v", "copy"]
        else:
            command += [
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "23",
                "-pix_fmt", "yuv420p",
            ]

        if audio:
            if copy_audio:
                command += ["-c:a", "copy"]
            else:
                command += ["-c:a", "aac", "-b:a", "192k"]

        command += [
            "-movflags", "+faststart",
            "-f", "mp4",
            str(temporary),
        ]

        try:
            subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
            )

            temporary.replace(destination)

        except subprocess.CalledProcessError as exc:
            temporary.unlink(missing_ok=True)

            message = (exc.stderr or str(exc)).strip()
            raise MediaProcessingError(message) from exc

        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    return destination, True


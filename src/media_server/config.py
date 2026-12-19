from dataclasses import dataclass
import os
from pathlib import Path
import sys
import argparse

parser = argparse.ArgumentParser()

parser.add_argument(
    "-m",
    "--media-root",
    type=Path,
    default=os.environ.get("MEDIA_ROOT", Path.cwd()),
)
parser.add_argument(
    "-c",
    "--cache-dir",
    type=Path,
    default=Path("d:\\Videos\\media-server-cache"),
)
parser.add_argument(
    "--host",
    type=str,
    default=os.environ.get("MEDIA_HOST", "0.0.0.0"),
)
parser.add_argument(
    "--port",
    type=int,
    default=os.environ.get("MEDIA_PORT", 8080),
)


@dataclass
class Args:
    media_root: Path
    cache_dir: Path
    host: str
    port: int

    def __post_init__(self):
        self.media_root = self.media_root.resolve()
        self.cache_dir = self.cache_dir.resolve()


ARGS = Args(**vars(parser.parse_args()))


ROOT = ARGS.media_root
CACHE_DIR = ARGS.cache_dir

HOST = ARGS.host
PORT = ARGS.port

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE", "ffprobe")

# Video re-encoding is deliberately disabled by default.
ALLOW_VIDEO_ENCODING = os.environ.get("ALLOW_VIDEO_ENCODING", "0").lower() in {
    "1",
    "true",
    "yes",
}

VIDEO_EXTENSIONS = {
    ".mp4",
    ".m4v",
    ".mkv",
    ".webm",
    ".avi",
    ".mov",
    ".3gp",
    ".mpeg",
    ".mpg",
}

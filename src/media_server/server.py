import html
import mimetypes
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from config import HOST, PORT, ROOT, VIDEO_EXTENSIONS
from media import (
    MediaProcessingError,
    UnsupportedMediaError,
    prepare_video,
)

from jinja2 import Environment, FileSystemLoader

env = Environment(loader=FileSystemLoader("templates"))


CHUNK_SIZE = 64 * 1024


def safe_path(url_path: str) -> Path | None:
    relative = Path(unquote(url_path).lstrip("/"))
    target = (ROOT / relative).resolve()

    try:
        target.relative_to(ROOT)
    except ValueError:
        return None

    return target


def player_page(
    video_url: str,
    title: str,
    prev_url: str | None = None,
    next_url: str | None = None,
) -> bytes:
    safe_title = html.escape(title)
    src = html.escape(video_url, quote=False)
    content = env.get_template("player.html").render(
        title=safe_title,
        src=src,
        prev_url=prev_url,
        next_url=next_url,
    )
    return content.encode("utf-8")


def relevant_files(directory: Path):
    entries = []

    for item in sorted(
        directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())
    ):
        if item.name == ".mp4-cache":
            continue
        relative = item.relative_to(ROOT).as_posix()
        href = "/" + quote(relative, safe="/")

        if item.is_file() and item.suffix.lower() in VIDEO_EXTENSIONS:
            href += "?player"
        entries.append(
            {
                "href": href,
                "item": item,
                "relative": relative,
            }
        )
    return entries


def directory_page(directory: Path) -> bytes:
    entries = []

    for item in sorted(
        directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())
    ):
        if item.name == ".mp4-cache":
            continue
        relative = item.relative_to(ROOT).as_posix()
        href = "/" + quote(relative, safe="/")

        if item.is_file() and item.suffix.lower() in VIDEO_EXTENSIONS:
            href += "?player"

        label = item.name + ("/" if item.is_dir() else "")
        entries.append(
            f'<li><a href="{html.escape(href, quote=True)}">'
            f"{html.escape(label)}</a></li>"
        )
    if directory == ROOT:
        current_path = ROOT
    else:
        current_path = directory.relative_to(ROOT)
    content = env.get_template("index.html").render(
        title=html.escape(current_path.as_posix()),
        entries="".join(entries),
    )

    return content.encode("utf-8")


class MediaHandler(BaseHTTPRequestHandler):

    def do_GET(self):
        self.handle_request(send_body=True)

    def do_HEAD(self):
        self.handle_request(send_body=False)

    def handle_request(self, send_body: bool):
        url_path = urlsplit(self.path).path
        path = safe_path(url_path)

        if path is None:
            self.send_error(403)
            return

        if not path.exists():
            self.send_error(404)
            return

        if path.is_dir():
            body = directory_page(path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()

            if send_body:
                self.wfile.write(body)
            return

        if not path.is_file():
            self.send_error(404)
            return

        relevant = relevant_files(path.parent)
        curr_idx = None
        for i, e in enumerate(relevant):
            if e["item"] == path:
                curr_idx = i
        assert curr_idx
        if curr_idx > 0:
            prev_url = relevant[curr_idx - 1]["href"]
        if curr_idx + 1 < len(relevant):
            next_url = relevant[curr_idx + 1]["href"]
        # prev_idx = curr_idx - 1
        # next_idx = curr_idx + 1
        # print("pppp", curr_idx, prev_idx, next_idx)

        if path.suffix.lower() in VIDEO_EXTENSIONS:
            if urlsplit(self.path).query == "player":
                relative = path.relative_to(ROOT).as_posix()
                video_url = "/" + quote(relative, safe="/") + "?video"
                body = player_page(
                    video_url,
                    path.name,
                    prev_url,
                    next_url,
                )

                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()

                if send_body:
                    self.wfile.write(body)
                return

            try:
                playable, cached = prepare_video(path)

            except UnsupportedMediaError as exc:
                self.send_error(415, str(exc))
                return

            except MediaProcessingError as exc:
                self.send_error(500, f"FFmpeg failed: {exc}")
                return

            except Exception as exc:
                self.send_error(500, f"Media inspection failed: {exc}")
                return

            content_type = (
                "video/mp4"
                if cached
                else mimetypes.guess_type(playable.name)[0]
                or "application/octet-stream"
            )

            self.serve_file(playable, content_type, send_body)
            return

        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.serve_file(path, content_type, send_body)

    def serve_file(self, path: Path, content_type: str, send_body: bool):
        size = path.stat().st_size
        range_header = self.headers.get("Range")

        start = 0
        end = size - 1
        status = 200

        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())

            if not match:
                self.send_range_error(size)
                return

            first, last = match.groups()

            if not first and not last:
                self.send_range_error(size)
                return

            if not first:
                suffix_length = int(last)

                if suffix_length <= 0:
                    self.send_range_error(size)
                    return

                start = max(0, size - suffix_length)

            else:
                start = int(first)
                end = int(last) if last else size - 1

            if start >= size or end < start:
                self.send_range_error(size)
                return

            end = min(end, size - 1)
            status = 206

        length = end - start + 1

        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))

        if status == 206:
            self.send_header(
                "Content-Range",
                f"bytes {start}-{end}/{size}",
            )

        self.end_headers()

        if not send_body:
            return

        with path.open("rb") as file:
            file.seek(start)
            remaining = length

            while remaining:
                chunk = file.read(min(CHUNK_SIZE, remaining))

                if not chunk:
                    break

                self.wfile.write(chunk)
                remaining -= len(chunk)

    def send_range_error(self, size: int):
        self.send_response(416)
        self.send_header("Content-Range", f"bytes */{size}")
        self.send_header("Content-Length", "0")
        self.end_headers()


def run():
    server = ThreadingHTTPServer((HOST, PORT), MediaHandler)

    print(f"Serving {ROOT}")
    print(f"Listening on http://{HOST}:{PORT}")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server")
    finally:
        server.server_close()

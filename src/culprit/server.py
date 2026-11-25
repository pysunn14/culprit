"""Serve the Story viewer and its game and library APIs."""

from __future__ import annotations

import json
import mimetypes
import re
import sys
import time
from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from .story.app import StoryApp
from .story.game import ActionError, VersionConflict
from .story.library import EntryNotFound, LockedChapter

WEB_DIR = Path(__file__).with_name("web")


def make_handler(app: StoryApp):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # keep the terminal for heartbeat/status lines
            pass

        def _send(self, status: int, body: bytes, content_type: str | None, *, etag: str | None = None,
                  headers: tuple[tuple[str, str], ...] = ()) -> None:
            self.send_response(status)
            if content_type is not None:
                self.send_header("Content-Type", content_type)
            if status != HTTPStatus.NOT_MODIFIED:
                self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "private, no-cache" if etag else "no-store")
            if etag:
                self.send_header("ETag", etag)
            for name, value in headers:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _send_asset(self, file: Path, content_type: str | None = None, *, ranged: bool = False) -> None:
            body = file.read_bytes()
            kind = content_type or mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            # Pack URLs stay stable. A content tag lets the browser keep the bytes and detect edits on revalidation.
            etag = f'"{sha256(body).hexdigest()}"'
            validators = ",".join(self.headers.get_all("If-None-Match", []))
            if validators.strip() == "*" or etag in re.findall(r'"[^"]*"', validators):
                return self._send(HTTPStatus.NOT_MODIFIED, b"", None, etag=etag)
            if ranged:
                return self._send_ranged(body, kind, etag)
            return self._send(HTTPStatus.OK, body, kind, etag=etag)

        def _send_ranged(self, body: bytes, kind: str, etag: str) -> None:
            """Whole file, or the one byte range asked for: Safari plays <audio> only from servers
            that answer range requests with 206."""
            byte_range = self.headers.get("Range", "") if self.headers.get("If-Range", etag) == etag else ""
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", byte_range)
            headers = (("Accept-Ranges", "bytes"),)
            if not match or match.groups() == ("", ""):
                return self._send(HTTPStatus.OK, body, kind, etag=etag, headers=headers)
            first, last = match.groups()
            start = int(first) if first else max(len(body) - int(last), 0)  # "bytes=-N" is the last N bytes
            end = min(int(last), len(body) - 1) if first and last else len(body) - 1
            if start > end:
                return self._send(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, b"", None,
                                  headers=(("Content-Range", f"bytes */{len(body)}"),))
            headers += (("Content-Range", f"bytes {start}-{end}/{len(body)}"),)
            return self._send(HTTPStatus.PARTIAL_CONTENT, body[start:end + 1], kind, etag=etag, headers=headers)

        def _json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/api/state":
                return self._json(app.state())
            if path == "/api/library":
                if app.library is not None:
                    return self._library_response(app.library_state)
                return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            if path == "/manifest.webmanifest":
                body = json.dumps(app.manifest(), ensure_ascii=False).encode()
                return self._send(HTTPStatus.OK, body, "application/manifest+json; charset=utf-8")
            for prefix, find in (("/portraits/", app.pack.portrait_path), ("/art/", app.pack.art_path),
                                 ("/items/", app.pack.item_image_path), ("/box/", app.pack.box_path),
                                 ("/scenarios/", app.pack.scenario_art_path),
                                 ("/backgrounds/", app.pack.background_image_path)):
                if path.startswith(prefix):
                    name = path.removeprefix(prefix)
                    image = find(unquote(name) if prefix == "/scenarios/" else name)
                    if image is None:
                        return self._json({"error": "no image"}, HTTPStatus.NOT_FOUND)
                    return self._send_asset(image, "image/png" if prefix == "/backgrounds/" else None)
            if path == "/card-back":
                image = app.pack.card_back_path()
                if image is None:
                    return self._json({"error": "no image"}, HTTPStatus.NOT_FOUND)
                return self._send_asset(image, mimetypes.guess_type(image.name)[0] or "image/png")
            if path == "/card-front":
                image = app.pack.card_front_path()
                if image is None:
                    return self._json({"error": "no image"}, HTTPStatus.NOT_FOUND)
                return self._send_asset(image, "image/png")
            title_layers = {"/title/art": app.pack.title_art_path, "/title/logo": app.pack.title_logo_path,
                            "/title/hero": app.pack.title_hero_path}
            if path in title_layers or path.startswith("/title/clouds/"):
                index = path.removeprefix("/title/clouds/")
                image = (title_layers[path]() if path in title_layers else
                         app.pack.title_cloud_path(int(index)) if index.isdigit() else None)
                if image is None:
                    return self._json({"error": "no image"}, HTTPStatus.NOT_FOUND)
                return self._send_asset(image, mimetypes.guess_type(image.name)[0] or "image/png")
            if path.startswith("/music/"):
                music = app.pack.music_path(path.removeprefix("/music/"))
                if music is None:
                    return self._json({"error": "no music"}, HTTPStatus.NOT_FOUND)
                return self._send_asset(music, ranged=True)
            name = "index.html" if path == "/" else path.lstrip("/")
            file = (WEB_DIR / name).resolve()
            if not file.is_file() or not file.is_relative_to(WEB_DIR.resolve()):
                return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            if file.name == "index.html":
                return self._send(HTTPStatus.OK, file.read_bytes(), f"{kind}; charset=utf-8")
            return self._send_asset(file, f"{kind}; charset=utf-8")

        def _library_response(self, operation, *args) -> None:
            try:
                result = operation(*args)
            except LockedChapter as error:
                return self._json({"error": str(error)}, HTTPStatus.FORBIDDEN)
            except EntryNotFound as error:
                return self._json({"error": str(error)}, HTTPStatus.NOT_FOUND)
            except ValueError as error:
                return self._json({"error": str(error)}, HTTPStatus.BAD_REQUEST)
            except OSError as error:
                return self._storage_error(error)
            return self._json(result)

        def _storage_error(self, error: OSError) -> None:
            print(f"story storage error: {error}", file=sys.stderr, flush=True)
            return self._json({"error": "story storage is unavailable"}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _post_library(self, body) -> None:
            if app.library is None:
                return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            if not isinstance(body, dict):
                return self._json({"error": "expected a JSON object"}, HTTPStatus.BAD_REQUEST)
            if self.path == "/api/library/select":
                return self._library_response(app.select_entry, body.get("kind"), body.get("id"))
            if self.path == "/api/library/custom/import":
                return self._library_response(app.import_custom, body.get("case", body))
            if self.path == "/api/library/custom/delete":
                return self._library_response(app.delete_custom, body.get("id"))
            return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length < 0:
                    raise ValueError("negative content length")
            except ValueError:
                return self._json({"error": "invalid content length"}, HTTPStatus.BAD_REQUEST)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                return self._json({"error": "invalid json"}, HTTPStatus.BAD_REQUEST)
            if self.path.startswith("/api/library/"):
                return self._post_library(body)
            if self.path == "/api/act":
                try:
                    return self._json(app.act(body))
                except VersionConflict as refused:
                    return self._json({"error": str(refused), "state": app.state()}, HTTPStatus.CONFLICT)
                except ActionError as refused:
                    return self._json({"error": str(refused), "state": app.state()}, HTTPStatus.BAD_REQUEST)
                except OSError as error:
                    return self._storage_error(error)
            if self.path == "/api/reset":
                return self._json(app.reset())
            if self.path == "/api/shown":
                return self._json({"error": "this action is unavailable for story cases"}, HTTPStatus.BAD_REQUEST)
            if self.path == "/api/pause":
                return self._json(app.pause())
            if self.path == "/api/resume":
                return self._json(app.resume())
            return self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    return Handler


class StoryServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], app: StoryApp):
        super().__init__(address, make_handler(app))
        self.app = app
        self.next_heartbeat = time.monotonic() + 30

    def service_actions(self) -> None:
        if time.monotonic() >= self.next_heartbeat:
            print(self.app.heartbeat(), flush=True)
            self.next_heartbeat = time.monotonic() + 30


def serve(app: StoryApp, host: str, port: int) -> None:
    server = StoryServer((host, port), app)
    print(f"trial view: http://{host}:{port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

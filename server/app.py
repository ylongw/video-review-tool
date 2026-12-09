"""ReviewApp orchestrator and HTTP request router (SPA routes + REST API + streaming media)."""
from __future__ import annotations

from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import time
from urllib.parse import parse_qs, urlparse

from . import __version__
from .config import ServerConfig, get_local_addresses
from .http_utils import read_json_body, safe_resolve_project_path, send_json, serve_file_range
from .media import DOC_EXTS, IMAGE_EXTS, MEDIA_EXTS, VIDEO_EXTS, MediaProbeCache
from .notes import NoteStore
from .proxy import ProxyManager
from .scanner import ProjectScanner


class ReviewApp:
    """Centralized application container owning caches, note store, proxy pool, and project scanner."""

    def __init__(self, config: ServerConfig):
        self.config = config
        self.projects_root = config.projects_root.resolve()
        self.proxy_cache_dir = config.proxy_cache_dir.resolve()
        self.proxy_cache_dir.mkdir(parents=True, exist_ok=True)
        self.static_dir = config.static_dir.resolve()
        self.auth_token = config.auth_token
        self.start_time = time.time()

        self.proxies = ProxyManager(
            self.proxy_cache_dir,
            max_height=config.proxy_max_height,
            video_bitrate=config.proxy_video_bitrate,
        )
        self.scanner: ProjectScanner | None = None
        self.probes = MediaProbeCache(
            self.proxy_cache_dir / "media_meta_cache.json",
            on_enrich=self._invalidate_scanner,
        )
        self.notes = NoteStore(on_change=self._invalidate_scanner)
        self.scanner = ProjectScanner(
            self.projects_root,
            probes=self.probes,
            notes=self.notes,
            proxies=self.proxies,
            ttl_s=config.scan_ttl_s,
        )

    def _invalidate_scanner(self):
        if self.scanner is not None:
            self.scanner.invalidate()

    def resolve_path(self, rel: str) -> Path | None:
        return safe_resolve_project_path(self.projects_root, rel)

    def warm(self):
        assert self.scanner is not None
        self.scanner.warm_async()

    def shutdown(self):
        self.probes.shutdown()
        self.proxies.shutdown()


class ReviewHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def app(self) -> ReviewApp:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):
        if getattr(self.server, "quiet", False):
            return
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] {self.client_address[0]} {fmt % args}", flush=True)

    def _check_auth(self, parsed) -> bool:
        token = self.app.auth_token
        if not token:
            return True
        qs = parse_qs(parsed.query)
        q_tok = (qs.get("token") or [""])[0]
        h_tok = self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        cookie = self.headers.get("Cookie", "")
        c_tok = ""
        for part in cookie.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "review_token":
                c_tok = v
        return token in (q_tok, h_tok, c_tok)

    def do_HEAD(self):
        self._handle_get(head_only=True)

    def do_GET(self):
        self._handle_get(head_only=False)

    def _handle_get(self, *, head_only: bool):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if not self._check_auth(parsed):
            send_json(self, {"error": "Unauthorized"}, status=HTTPStatus.UNAUTHORIZED, head_only=head_only)
            return

        # Dedicated SPA page routes (/ for Cinema Video Studio, /covers for Cover Studio)
        if path in ("/", "/index.html", "/covers", "/covers/"):
            serve_file_range(
                self,
                self.app.static_dir / "index.html",
                head_only=head_only,
                cache_control="no-cache",
                allow_gzip=True,
            )
            return

        if path.startswith("/static/"):
            rel = path.removeprefix("/static/")
            fp = (self.app.static_dir / rel).resolve()
            if fp.is_relative_to(self.app.static_dir) and fp.is_file():
                serve_file_range(self, fp, head_only=head_only, cache_control="no-cache", allow_gzip=True)
                return
            send_json(self, {"error": "Static asset not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)
            return

        if path == "/api/info":
            net = get_local_addresses()
            send_json(
                self,
                {
                    "service": "video-review-tool",
                    "version": __version__,
                    "port": int(self.server.server_port),
                    "projects_root": str(self.app.projects_root),
                    "uptime_s": round(time.time() - self.app.start_time, 1),
                    "local_hostname": net["local_hostname"],
                    "addresses": net["addresses"],
                },
                head_only=head_only,
            )
            return

        if path == "/api/projects":
            assert self.app.scanner is not None
            force = (qs.get("refresh") or ["0"])[0] == "1"
            projects, etag = self.app.scanner.get_snapshot(force=force)
            send_json(
                self,
                {"projects": projects},
                etag=etag,
                cache_control="no-cache",
                head_only=head_only,
            )
            return

        if path == "/api/doc":
            rel = (qs.get("path") or [""])[0]
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in DOC_EXTS:
                send_json(self, {"error": "Document not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)
                return
            send_json(
                self,
                {"path": rel, "name": fp.name, "content": fp.read_text(encoding="utf-8", errors="replace")},
                head_only=head_only,
            )
            return

        if path == "/api/notes":
            rel = (qs.get("path") or [""])[0]
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                send_json(self, {"error": "Media not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)
                return
            send_json(
                self,
                {
                    "path": rel,
                    "kind": "image" if fp.suffix.lower() in IMAGE_EXTS else "video",
                    "notes": self.app.notes.load(fp),
                },
                head_only=head_only,
            )
            return

        if path == "/api/proxy":
            rel = (qs.get("path") or [""])[0]
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in VIDEO_EXTS:
                send_json(self, {"error": "Video not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)
                return
            send_json(self, self.app.proxies.status_for(fp), head_only=head_only)
            return

        if path.startswith("/media/"):
            rel = path.removeprefix("/media/")
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file():
                send_json(self, {"error": "Media not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)
                return
            want_proxy = (qs.get("proxy") or ["0"])[0] == "1"
            download = (qs.get("download") or ["0"])[0] == "1"
            if want_proxy and fp.suffix.lower() in VIDEO_EXTS:
                p_fp = self.app.proxies.path_for(fp)
                if p_fp.is_file() and p_fp.stat().st_size > 1024:
                    serve_file_range(self, p_fp, head_only=head_only, download=download)
                    return
                send_json(self, {"error": "Proxy not ready yet"}, status=HTTPStatus.CONFLICT, head_only=head_only)
                return
            serve_file_range(self, fp, head_only=head_only, download=download)
            return

        send_json(self, {"error": "Not found"}, status=HTTPStatus.NOT_FOUND, head_only=head_only)

    def do_POST(self):
        parsed = urlparse(self.path)
        if not self._check_auth(parsed):
            send_json(self, {"error": "Unauthorized"}, status=HTTPStatus.UNAUTHORIZED)
            return

        body = read_json_body(self)
        if body is None:
            send_json(self, {"error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/notes":
            rel = str(body.get("path", ""))
            text = str(body.get("text", "")).strip()
            device = str(body.get("device", ""))
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                send_json(self, {"error": "Media not found"}, status=HTTPStatus.NOT_FOUND)
                return
            if not text:
                send_json(self, {"error": "Empty note"}, status=HTTPStatus.BAD_REQUEST)
                return

            try:
                time_s = float(body.get("time_s", 0.0)) if body.get("time_s") is not None else 0.0
            except (TypeError, ValueError):
                time_s = 0.0

            note, saved = self.app.notes.create(
                fp,
                text=text,
                device=device,
                time_s=time_s,
                raw_pin=body.get("pin"),
                media_dims=self.app.probes.probe_dimensions(fp),
            )
            send_json(self, {"ok": True, "note": note, "notes": saved}, status=HTTPStatus.CREATED)
            return

        if parsed.path == "/api/proxy":
            rel = str(body.get("path", ""))
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in VIDEO_EXTS:
                send_json(self, {"error": "Video not found"}, status=HTTPStatus.NOT_FOUND)
                return
            send_json(self, self.app.proxies.ensure(fp))
            return

        send_json(self, {"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_PATCH(self):
        parsed = urlparse(self.path)
        if not self._check_auth(parsed):
            send_json(self, {"error": "Unauthorized"}, status=HTTPStatus.UNAUTHORIZED)
            return

        body = read_json_body(self)
        if body is None:
            send_json(self, {"error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
            return

        if parsed.path == "/api/notes":
            rel = str(body.get("path", ""))
            nid = str(body.get("id", ""))
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                send_json(self, {"error": "Media not found"}, status=HTTPStatus.NOT_FOUND)
                return

            new_text = None
            if "text" in body:
                new_text = str(body["text"]).strip()
                if not new_text:
                    send_json(self, {"error": "Empty note"}, status=HTTPStatus.BAD_REQUEST)
                    return

            target, saved = self.app.notes.update(
                fp,
                nid,
                text=new_text,
                resolved=body["resolved"] if "resolved" in body else None,
                pin_present="pin" in body,
                raw_pin=body.get("pin"),
                media_dims=self.app.probes.probe_dimensions(fp),
            )
            if not target:
                send_json(self, {"error": "Note not found"}, status=HTTPStatus.NOT_FOUND)
                return
            send_json(self, {"ok": True, "note": target, "notes": saved})
            return

        send_json(self, {"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        if not self._check_auth(parsed):
            send_json(self, {"error": "Unauthorized"}, status=HTTPStatus.UNAUTHORIZED)
            return
        qs = parse_qs(parsed.query)
        if parsed.path == "/api/notes":
            rel = (qs.get("path") or [""])[0]
            nid = (qs.get("id") or [""])[0]
            fp = self.app.resolve_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                send_json(self, {"error": "Media not found"}, status=HTTPStatus.NOT_FOUND)
                return
            saved = self.app.notes.delete(fp, nid)
            send_json(self, {"ok": True, "notes": saved})
            return
        send_json(self, {"error": "Not found"}, status=HTTPStatus.NOT_FOUND)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, handler_cls, app: ReviewApp, *, quiet: bool = False):
        self.app = app
        self.quiet = quiet
        super().__init__(server_address, handler_cls)

    def handle_error(self, request, client_address):
        import sys
        _, exc, _ = sys.exc_info()
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)):
            return
        super().handle_error(request, client_address)

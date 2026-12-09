"""HTTP helpers: strict path jail, ETag/304 negotiation, gzip compression, and HTTP/1.1 206 Range streaming."""
from __future__ import annotations

import gzip
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
import json
import mimetypes
from pathlib import Path
from urllib.parse import quote, unquote

from .scanner import BLOCKED_DIR_NAMES

COMPRESSIBLE_PREFIXES = ("text/", "application/javascript", "application/json", "image/svg+xml")


def safe_resolve_project_path(projects_root: Path, rel: str) -> Path | None:
    if not rel:
        return None
    rel_clean = unquote(rel).lstrip("/")
    if "\x00" in rel_clean:
        return None
    try:
        full = (projects_root / rel_clean).resolve()
        if full == projects_root or full.is_relative_to(projects_root):
            rel_parts = full.relative_to(projects_root).parts
            if any(p in BLOCKED_DIR_NAMES for p in rel_parts):
                return None
            return full
    except Exception:
        return None
    return None


def accepts_gzip(handler: BaseHTTPRequestHandler) -> bool:
    ae = handler.headers.get("Accept-Encoding", "")
    return "gzip" in ae.lower()


def etag_matches(handler: BaseHTTPRequestHandler, etag: str) -> bool:
    inm = handler.headers.get("If-None-Match", "")
    if not inm or not etag:
        return False
    return any(tag.strip() in (etag, "*") for tag in inm.split(","))


def send_json(
    handler: BaseHTTPRequestHandler,
    obj,
    *,
    status: HTTPStatus = HTTPStatus.OK,
    etag: str | None = None,
    cache_control: str = "no-store",
    head_only: bool = False,
):
    if etag and status == HTTPStatus.OK and etag_matches(handler, etag):
        handler.send_response(HTTPStatus.NOT_MODIFIED)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cache_control)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return

    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    use_gzip = len(raw) > 512 and accepts_gzip(handler)
    payload = gzip.compress(raw, compresslevel=5) if use_gzip else raw

    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(payload)))
    handler.send_header("Cache-Control", cache_control)
    if etag:
        handler.send_header("ETag", etag)
    if use_gzip:
        handler.send_header("Content-Encoding", "gzip")
        handler.send_header("Vary", "Accept-Encoding")
    handler.end_headers()
    if not head_only:
        handler.wfile.write(payload)


def read_json_body(handler: BaseHTTPRequestHandler, *, max_bytes: int = 1 << 20) -> dict | None:
    clen = int(handler.headers.get("Content-Length", "0") or "0")
    body_raw = handler.rfile.read(min(clen, max_bytes)) if clen > 0 else b"{}"
    try:
        data = json.loads(body_raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def guess_content_type(fp: Path) -> str:
    ext = fp.suffix.lower()
    overrides = {
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".m4v": "video/mp4",
        ".webm": "video/webm",
        ".webp": "image/webp",
        ".js": "application/javascript; charset=utf-8",
        ".mjs": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".html": "text/html; charset=utf-8",
        ".svg": "image/svg+xml",
    }
    if ext in overrides:
        return overrides[ext]
    ctype, _ = mimetypes.guess_type(str(fp))
    return ctype or "application/octet-stream"


def serve_file_range(
    handler: BaseHTTPRequestHandler,
    fp: Path,
    *,
    head_only: bool = False,
    download: bool = False,
    cache_control: str | None = None,
    allow_gzip: bool = False,
):
    if not fp.is_file():
        send_json(handler, {"error": "File not found"}, status=HTTPStatus.NOT_FOUND)
        return

    st = fp.stat()
    file_size = st.st_size
    ctype = guess_content_type(fp)
    etag = f'"{st.st_ino}-{file_size}-{st.st_mtime_ns}"'
    cc = cache_control if cache_control is not None else ("public, max-age=300" if ctype.startswith("image/") else "no-cache")

    range_hdr = handler.headers.get("Range")
    if not range_hdr and not download and etag_matches(handler, etag):
        handler.send_response(HTTPStatus.NOT_MODIFIED)
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cc)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return

    # Compress small text assets (HTML/CSS/JS) when no byte range is requested
    is_compressible = allow_gzip and not range_hdr and not download and ctype.startswith(COMPRESSIBLE_PREFIXES)
    if is_compressible and 512 < file_size <= (2 << 20) and accepts_gzip(handler):
        payload = gzip.compress(fp.read_bytes(), compresslevel=6)
        handler.send_response(HTTPStatus.OK)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Encoding", "gzip")
        handler.send_header("Vary", "Accept-Encoding")
        handler.send_header("Content-Length", str(len(payload)))
        handler.send_header("ETag", etag)
        handler.send_header("Cache-Control", cc)
        handler.end_headers()
        if not head_only:
            handler.wfile.write(payload)
        return

    start = 0
    end = max(0, file_size - 1)
    status = HTTPStatus.OK

    if range_hdr and range_hdr.startswith("bytes=") and file_size > 0:
        spec = range_hdr.split("=", 1)[1].split(",")[0].strip()
        try:
            s_str, e_str = spec.split("-", 1)
            if s_str == "":
                suffix = int(e_str)
                start = max(0, file_size - suffix)
                end = file_size - 1
            else:
                start = int(s_str)
                end = int(e_str) if e_str else file_size - 1
            if start < 0 or start >= file_size or end < start:
                handler.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                handler.send_header("Content-Range", f"bytes */{file_size}")
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return
            end = min(end, file_size - 1)
            status = HTTPStatus.PARTIAL_CONTENT
        except ValueError:
            pass

    length = 0 if file_size == 0 else (end - start + 1)
    handler.send_response(status)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Length", str(length))
    handler.send_header("ETag", etag)
    handler.send_header("Cache-Control", cc)
    if status == HTTPStatus.PARTIAL_CONTENT:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
    if download:
        fn = quote(fp.name)
        handler.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{fn}")
    handler.end_headers()

    if head_only or length == 0:
        return

    chunk_size = 512 * 1024
    try:
        with fp.open("rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                buf = f.read(min(chunk_size, remaining))
                if not buf:
                    break
                handler.wfile.write(buf)
                remaining -= len(buf)
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        pass

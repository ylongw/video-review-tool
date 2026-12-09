#!/usr/bin/env python3
"""video-review-tool: Local & LAN Video + Cover Review Server with Figma-style Spatial Pins.

Zero external Python dependencies (Python 3.10+ stdlib only).
Optional system tools: ffmpeg & ffprobe (for video probing and on-demand 1080p proxy generation).

Features:
  - True HTTP/1.1 Byte-Range (206 Partial Content) streaming for instant Mac / iPad Safari scrubbing
  - Auto-discovery of projects, video versions, releases, covers (4:3 / 3:4 / custom), QC sheets, and EDL/QC docs
  - Figma-style spatial pin annotations with exact native pixel coordinates (px_x, px_y) + percentages + region
  - First-class cover image review canvas with the same spatial pin annotation workflow
  - Multi-file safe persistent review_notes.json (backward-compatible with legacy single-video notes)
  - On-demand hardware-accelerated 1080p proxy (Apple VideoToolbox on macOS, libx264 fallback elsewhere)
  - Strict path-traversal jail confined to projects_root
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import mimetypes
import os
from pathlib import Path
import platform
import re
import socket
import struct
import subprocess
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlparse
import uuid

HERE = Path(__file__).resolve().parent
STATIC_DIR = HERE / "static"

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MEDIA_EXTS = VIDEO_EXTS | IMAGE_EXTS
DOC_EXTS = {".md", ".txt", ".json", ".srt", ".vtt"}

BLOCKED_DIR_NAMES = {
    "footage",
    "footage_unused",
    "render_tmp",
    "node_modules",
    ".git",
    "__pycache__",
}
SKIP_COVER_DIR_NAMES = {
    "assets",
    "raw",
    "tmp",
    "inspect",
    "source",
    "sources",
    "frames",
    "frames_10s",
    "frames_badges",
    "frames_clips",
    "qc",
}
SKIP_COVER_PREFIXES = ("still_", "cand_", "frame_", "contact_sheet", "debug_", "tmp_")


def probe_image_size(fp: Path) -> tuple[int, int]:
    """Read (width, height) from PNG, JPEG, WebP, or GIF headers using Python stdlib only."""
    try:
        with fp.open("rb") as f:
            head = f.read(32)
            if len(head) < 10:
                return (0, 0)

            # PNG
            if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
                w, h = struct.unpack(">II", head[16:24])
                return (int(w), int(h))

            # GIF
            if head[:6] in (b"GIF87a", b"GIF89a"):
                w, h = struct.unpack("<HH", head[6:10])
                return (int(w), int(h))

            # WebP
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                chunk = head[12:16]
                if chunk == b"VP8X" and len(head) >= 30:
                    w = 1 + int.from_bytes(head[24:27], "little")
                    h = 1 + int.from_bytes(head[27:30], "little")
                    return (w, h)
                if chunk == b"VP8 " and len(head) >= 30:
                    w, h = struct.unpack("<HH", head[26:30])
                    return (w & 0x3FFF, h & 0x3FFF)
                if chunk == b"VP8L" and len(head) >= 25:
                    bits = struct.unpack("<I", head[21:25])[0]
                    w = (bits & 0x3FFF) + 1
                    h = ((bits >> 14) & 0x3FFF) + 1
                    return (int(w), int(h))

            # JPEG
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    b = f.read(1)
                    if not b:
                        break
                    while b == b"\xff":
                        b = f.read(1)
                        if not b:
                            return (0, 0)
                    marker = b[0]
                    if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                        continue
                    seg_len_raw = f.read(2)
                    if len(seg_len_raw) < 2:
                        break
                    seg_len = struct.unpack(">H", seg_len_raw)[0]
                    if seg_len < 2:
                        break
                    if (0xC0 <= marker <= 0xCF) and marker not in (0xC4, 0xC8, 0xCC):
                        sof = f.read(5)
                        if len(sof) == 5:
                            h, w = struct.unpack(">HH", sof[1:5])
                            return (int(w), int(h))
                        break
                    f.seek(seg_len - 2, os.SEEK_CUR)
    except Exception:
        return (0, 0)
    return (0, 0)


def format_aspect_ratio(w: int, h: int) -> str:
    if w <= 0 or h <= 0:
        return ""
    common = [
        (16, 9),
        (9, 16),
        (4, 3),
        (3, 4),
        (3, 2),
        (2, 3),
        (1, 1),
        (21, 9),
        (16, 10),
        (2, 1),
    ]
    ratio = w / h
    for cw, ch in common:
        if abs(ratio - (cw / ch)) < 0.025:
            return f"{cw}:{ch}"
    g = math.gcd(w, h)
    rw, rh = w // g, h // g
    if rw <= 24 and rh <= 24:
        return f"{rw}:{rh}"
    return f"{ratio:.2f}:1"


def compute_region_label(x_pct: float, y_pct: float) -> str:
    """Map normalized (0..100, 0..100) coordinates to a crisp 3x3 Chinese spatial label."""
    col = 0 if x_pct < 33.34 else (1 if x_pct <= 66.66 else 2)
    row = 0 if y_pct < 33.34 else (1 if y_pct <= 66.66 else 2)
    grid = (
        ("左上", "顶部居中", "右上"),
        ("左侧居中", "画面中央", "右侧居中"),
        ("左下", "底部居中", "右下"),
    )
    return grid[row][col]


def sanitize_pin(raw_pin, media_w: int, media_h: int) -> dict | None:
    if not isinstance(raw_pin, dict):
        return None
    try:
        x_pct = float(raw_pin.get("x_pct"))
        y_pct = float(raw_pin.get("y_pct"))
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(x_pct) and math.isfinite(y_pct)):
        return None
    x_pct = round(min(100.0, max(0.0, x_pct)), 1)
    y_pct = round(min(100.0, max(0.0, y_pct)), 1)

    mw = int(raw_pin.get("media_w") or 0)
    mh = int(raw_pin.get("media_h") or 0)
    if media_w > 0 and media_h > 0:
        mw, mh = media_w, media_h

    if mw > 0 and mh > 0:
        px_x = max(0, min(mw, int(round((x_pct / 100.0) * mw))))
        px_y = max(0, min(mh, int(round((y_pct / 100.0) * mh))))
    else:
        try:
            px_x = max(0, int(round(float(raw_pin.get("px_x", 0)))))
            px_y = max(0, int(round(float(raw_pin.get("px_y", 0)))))
        except (TypeError, ValueError):
            px_x, px_y = 0, 0

    region = str(raw_pin.get("region") or "").strip()[:16] or compute_region_label(x_pct, y_pct)
    return {
        "x_pct": x_pct,
        "y_pct": y_pct,
        "px_x": px_x,
        "px_y": px_y,
        "media_w": mw,
        "media_h": mh,
        "region": region,
    }


def is_ignored_cover_file(fp: Path) -> bool:
    name_low = fp.name.lower()
    if fp.name.startswith("."):
        return True
    if name_low.startswith(SKIP_COVER_PREFIXES):
        return True
    if "_candidates." in name_low or "contact_sheet" in name_low:
        return True
    return False


def get_local_addresses() -> dict:
    ips: list[dict] = []
    seen: set[str] = set()

    if platform.system() == "Darwin":
        try:
            out = subprocess.check_output(["/sbin/ifconfig"], text=True, timeout=2)
            cur_if = ""
            for line in out.splitlines():
                if line and not line[0].isspace():
                    cur_if = line.split(":")[0]
                elif "inet " in line and "127.0.0.1" not in line:
                    m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", line)
                    if m:
                        ip = m.group(1)
                        if ip in seen or ip.startswith("169.254.") or ip.startswith("198.18."):
                            continue
                        seen.add(ip)
                        kind = "tailscale" if ip.startswith("100.") else "lan"
                        ips.append({"interface": cur_if, "ip": ip, "kind": kind})
        except Exception:
            pass
        try:
            local_host = subprocess.check_output(
                ["/usr/sbin/scutil", "--get", "LocalHostName"], text=True, timeout=2
            ).strip()
        except Exception:
            local_host = socket.gethostname().split(".")[0]
    else:
        local_host = socket.gethostname().split(".")[0]
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                    kind = "tailscale" if ip.startswith("100.") else "lan"
                    ips.append({"interface": "default", "ip": ip, "kind": kind})
        except Exception:
            pass

    return {"local_hostname": f"{local_host}.local", "addresses": ips}


class ReviewApp:
    """Encapsulated server configuration, media scanner, note store, and proxy pool."""

    def __init__(
        self,
        *,
        projects_root: Path,
        proxy_cache_dir: Path,
        proxy_max_height: int = 1080,
        proxy_video_bitrate: str = "5M",
        auth_token: str = "",
        static_dir: Path = STATIC_DIR,
    ):
        self.projects_root = Path(projects_root).resolve()
        self.proxy_cache_dir = Path(proxy_cache_dir).resolve()
        self.proxy_cache_dir.mkdir(parents=True, exist_ok=True)
        self.proxy_max_height = int(proxy_max_height)
        self.proxy_video_bitrate = str(proxy_video_bitrate)
        self.auth_token = str(auth_token or "").strip()
        self.static_dir = Path(static_dir).resolve()
        self.start_time = time.time()

        self.proxy_lock = threading.Lock()
        self.proxy_jobs: dict[str, dict] = {}
        self.proxy_pool = ThreadPoolExecutor(max_workers=2)
        self.probe_cache: dict[tuple[str, int, int], dict] = {}
        self.notes_lock = threading.Lock()

    def safe_resolve_project_path(self, rel: str) -> Path | None:
        if not rel:
            return None
        rel_clean = unquote(rel).lstrip("/")
        if "\x00" in rel_clean:
            return None
        try:
            full = (self.projects_root / rel_clean).resolve()
            if full == self.projects_root or full.is_relative_to(self.projects_root):
                rel_parts = full.relative_to(self.projects_root).parts
                if any(p in BLOCKED_DIR_NAMES for p in rel_parts):
                    return None
                return full
        except Exception:
            return None
        return None

    def quick_probe_video(self, vp: Path) -> dict:
        st = vp.stat()
        key = (str(vp), st.st_size, int(st.st_mtime))
        if key in self.probe_cache:
            return self.probe_cache[key]

        # Prefer sibling qc/summary.json when filename matches
        qc_sum = vp.parent / "qc" / "summary.json"
        if qc_sum.exists():
            try:
                d = json.loads(qc_sum.read_text(encoding="utf-8"))
                if Path(d.get("video", "")).name == vp.name:
                    res = str(d.get("resolution", "1920x1080")).split("x")
                    info = {
                        "duration_s": float(d.get("duration_s", 0)),
                        "width": int(res[0]) if len(res) == 2 else 1920,
                        "height": int(res[1]) if len(res) == 2 else 1080,
                        "fps": str(d.get("fps", "")),
                        "video_mbps": d.get("video_mbps", None),
                        "loudness": str(d.get("loudness", "")),
                        "true_peak": str(d.get("true_peak", "")),
                        "decode_ok": d.get("decode_ok", None),
                    }
                    self.probe_cache[key] = info
                    return info
            except Exception:
                pass

        info = {
            "duration_s": 0.0,
            "width": 1920,
            "height": 1080,
            "fps": "",
            "video_mbps": None,
            "loudness": "",
            "true_peak": "",
            "decode_ok": None,
        }
        try:
            out = subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "format=duration,bit_rate:stream=width,height,avg_frame_rate",
                    "-of",
                    "json",
                    str(vp),
                ],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=4,
            )
            p = json.loads(out)
            fmt = p.get("format", {})
            streams = p.get("streams", [])
            info["duration_s"] = round(float(fmt.get("duration", 0) or 0), 2)
            if fmt.get("bit_rate"):
                info["video_mbps"] = round(int(fmt["bit_rate"]) / 1e6, 2)
            if streams:
                info["width"] = int(streams[0].get("width", 1920) or 1920)
                info["height"] = int(streams[0].get("height", 1080) or 1080)
                info["fps"] = str(streams[0].get("avg_frame_rate", ""))
        except Exception:
            pass
        self.probe_cache[key] = info
        return info

    def probe_media_dimensions(self, fp: Path) -> tuple[int, int]:
        ext = fp.suffix.lower()
        if ext in IMAGE_EXTS:
            return probe_image_size(fp)
        if ext in VIDEO_EXTS:
            meta = self.quick_probe_video(fp)
            return (int(meta.get("width", 0)), int(meta.get("height", 0)))
        return (0, 0)

    def proxy_key_for(self, vp: Path) -> str:
        st = vp.stat()
        raw = f"{vp.as_posix()}|{st.st_size}|{int(st.st_mtime)}|{self.proxy_max_height}|{self.proxy_video_bitrate}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    def proxy_path_for(self, vp: Path) -> Path:
        return self.proxy_cache_dir / f"{self.proxy_key_for(vp)}_{vp.stem}_1080p.mp4"

    def ensure_proxy(self, vp: Path) -> dict:
        dst = self.proxy_path_for(vp)
        pkey = self.proxy_key_for(vp)
        if dst.exists() and dst.stat().st_size > 1024:
            return {"status": "ready", "key": pkey, "size_mib": round(dst.stat().st_size / (1024 * 1024), 2)}

        with self.proxy_lock:
            job = self.proxy_jobs.get(pkey)
            if job and job["status"] in ("queued", "running"):
                return dict(job)
            self.proxy_jobs[pkey] = {"status": "queued", "key": pkey, "started_at": time.time()}

        def _run():
            tmp = dst.with_suffix(".tmp.mp4")
            with self.proxy_lock:
                self.proxy_jobs[pkey] = {"status": "running", "key": pkey, "started_at": time.time()}
            try:
                max_h = self.proxy_max_height
                vbr = self.proxy_video_bitrate
                if platform.system() == "Darwin":
                    v_args = [
                        "-c:v", "h264_videotoolbox", "-profile:v", "high", "-tag:v", "avc1",
                        "-b:v", vbr, "-maxrate", "8M", "-bufsize", "12M",
                    ]
                    a_args = ["-c:a", "aac_at", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
                else:
                    v_args = [
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                        "-maxrate", "8M", "-bufsize", "12M",
                    ]
                    a_args = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]

                cmd = [
                    "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-i", str(vp),
                    "-vf", f"scale=-2:'min({max_h},ih)':flags=lanczos",
                    *v_args,
                    "-pix_fmt", "yuv420p",
                    *a_args,
                    "-movflags", "+faststart",
                    str(tmp),
                ]
                subprocess.run(cmd, check=True)
                tmp.replace(dst)
                with self.proxy_lock:
                    self.proxy_jobs[pkey] = {
                        "status": "ready",
                        "key": pkey,
                        "size_mib": round(dst.stat().st_size / (1024 * 1024), 2),
                    }
            except Exception as exc:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except Exception:
                        pass
                with self.proxy_lock:
                    self.proxy_jobs[pkey] = {"status": "error", "key": pkey, "error": str(exc)}

        self.proxy_pool.submit(_run)
        return {"status": "queued", "key": pkey}

    # --- Notes storage (multi-file safe v2, backward-compatible with legacy v1) ---

    def _notes_file(self, fp: Path) -> Path:
        return fp.parent / "review_notes.json"

    def _read_notes_store(self, nf: Path) -> dict[str, list[dict]]:
        if not nf.exists():
            return {}
        try:
            data = json.loads(nf.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if isinstance(data, list):
            return {"*": data}
        if isinstance(data, dict):
            if isinstance(data.get("files"), dict):
                return {str(k): list(v) for k, v in data["files"].items() if isinstance(v, list)}
            if isinstance(data.get("notes"), list):
                key = str(data.get("video") or "*")
                return {key: list(data["notes"])}
        return {}

    def load_notes(self, fp: Path) -> list[dict]:
        nf = self._notes_file(fp)
        store = self._read_notes_store(nf)
        if fp.name in store:
            return list(store[fp.name])
        # Legacy fallback: unnamed list or single-video file in a folder with no files map
        if "*" in store and fp.suffix.lower() in VIDEO_EXTS:
            return list(store["*"])
        return []

    def save_notes(self, fp: Path, notes: list[dict]) -> list[dict]:
        is_video = fp.suffix.lower() in VIDEO_EXTS
        ordered = (
            sorted(notes, key=lambda n: (float(n.get("time_s") or 0.0), str(n.get("created_at") or "")))
            if is_video
            else list(notes)
        )
        nf = self._notes_file(fp)
        with self.notes_lock:
            store = self._read_notes_store(nf)
            if "*" in store and is_video:
                store.pop("*", None)
            store[fp.name] = ordered
            # Drop empty keys unless it's the only file to keep JSON clean
            clean_files = {k: v for k, v in store.items() if v}
            payload = {
                "schema_version": 2,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "files": clean_files,
            }
            # Preserve convenience top-level fields if folder only stores a single video
            if len(clean_files) == 1 and fp.name in clean_files and is_video:
                payload["video"] = fp.name
                payload["notes"] = ordered
            nf.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return ordered

    def _scan_project_dir(self, proj_id: str, proj_dir: Path) -> dict | None:
        video_candidates: list[tuple[str, str, Path]] = []
        seen_video_paths: set[Path] = set()

        def add_video(ver_id: str, ver_label: str, f: Path):
            rf = f.resolve()
            if rf in seen_video_paths:
                return
            seen_video_paths.add(rf)
            video_candidates.append((ver_id, ver_label, f))

        rel_dir = proj_dir / "release"
        if rel_dir.is_dir():
            for f in sorted(rel_dir.iterdir()):
                if f.is_file() and f.suffix.lower() in VIDEO_EXTS and not f.name.startswith("."):
                    add_video("release", "正式交付", f)

        edit_dir = proj_dir / "edit"
        if edit_dir.is_dir():
            for vdir in sorted(edit_dir.iterdir()):
                if not vdir.is_dir() or vdir.name.startswith(".") or vdir.name in BLOCKED_DIR_NAMES:
                    continue
                for f in sorted(vdir.iterdir()):
                    if f.is_file() and f.suffix.lower() in VIDEO_EXTS and not f.name.startswith("."):
                        add_video(vdir.name, vdir.name.upper(), f)

        out_dir = proj_dir / "output"
        if out_dir.is_dir():
            for f in sorted(out_dir.iterdir()):
                if f.is_file() and f.suffix.lower() in VIDEO_EXTS and not f.name.startswith("."):
                    add_video("output", "输出", f)

        lp_dir = proj_dir / "livephoto"
        if lp_dir.is_dir():
            for vdir in sorted(lp_dir.iterdir()):
                if vdir.is_dir() and not vdir.name.startswith("."):
                    for f in sorted(vdir.iterdir()):
                        if f.is_file() and f.suffix.lower() in VIDEO_EXTS and not f.name.startswith("."):
                            add_video(f"livephoto/{vdir.name}", f"Live {vdir.name.upper()}", f)

        # Generic flat-folder support: direct videos inside proj_dir
        for f in sorted(proj_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in VIDEO_EXTS and not f.name.startswith("."):
                add_video("root", f.stem[:20], f)

        # Cover discovery: release/ first (highest priority), then covers/, covers/<ver>/, output/cover*, and flat images
        raw_covers: list[tuple[str, str, Path]] = []
        if rel_dir.is_dir():
            for f in sorted(rel_dir.iterdir()):
                if f.is_file() and f.suffix.lower() in IMAGE_EXTS and not is_ignored_cover_file(f):
                    raw_covers.append(("release", "正式", f))

        covers_root = proj_dir / "covers"
        if covers_root.is_dir():
            for f in sorted(covers_root.iterdir()):
                if f.is_file() and f.suffix.lower() in IMAGE_EXTS and not is_ignored_cover_file(f):
                    raw_covers.append(("covers", "封面", f))
            for sub in sorted(covers_root.iterdir()):
                if not sub.is_dir() or sub.name.startswith(".") or sub.name.lower() in SKIP_COVER_DIR_NAMES:
                    continue
                for f in sorted(sub.iterdir()):
                    if f.is_file() and f.suffix.lower() in IMAGE_EXTS and not is_ignored_cover_file(f):
                        raw_covers.append((f"covers/{sub.name}", sub.name.upper(), f))

        if out_dir.is_dir():
            for f in sorted(out_dir.iterdir()):
                if (
                    f.is_file()
                    and f.suffix.lower() in IMAGE_EXTS
                    and not is_ignored_cover_file(f)
                    and ("cover" in f.name.lower() or "封面" in f.name)
                ):
                    raw_covers.append(("output", "输出", f))

        # Generic flat-folder images
        for f in sorted(proj_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in IMAGE_EXTS and not is_ignored_cover_file(f):
                raw_covers.append(("root", "封面", f))

        if not video_candidates and not raw_covers:
            return None

        # Deduplicate identical cover copies (e.g. release/Foo_4x3.jpg == covers/Foo_4x3.jpg) preferring earlier priority
        covers: list[dict] = []
        seen_cover_sig: set[tuple[str, int]] = set()
        for group_id, group_label, img in raw_covers:
            st = img.stat()
            sig = (img.name, st.st_size)
            if sig in seen_cover_sig:
                continue
            seen_cover_sig.add(sig)
            w, h = probe_image_size(img)
            aspect = format_aspect_ratio(w, h)
            notes = self.load_notes(img)
            short_label = f"{group_label} {aspect}".strip() if aspect else group_label
            covers.append(
                {
                    "rel": img.relative_to(self.projects_root).as_posix(),
                    "name": img.name,
                    "group": group_id,
                    "group_label": group_label,
                    "short_label": short_label,
                    "width": w,
                    "height": h,
                    "aspect": aspect,
                    "size_bytes": st.st_size,
                    "size_kib": round(st.st_size / 1024, 1),
                    "mtime": int(st.st_mtime),
                    "mtime_iso": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    "notes_count": len(notes),
                }
            )
        # Sort covers: release first, then newest mtime, then filename
        covers.sort(key=lambda c: (0 if c["group"] == "release" else 1, -c["mtime"], c["name"]))

        videos: list[dict] = []
        for ver_id, ver_label, vp in video_candidates:
            st = vp.stat()
            rel = vp.relative_to(self.projects_root).as_posix()
            meta = self.quick_probe_video(vp)
            vdir = vp.parent

            qc_images = []
            qc_dir = vdir / "qc"
            if qc_dir.is_dir():
                for img in sorted(qc_dir.iterdir()):
                    if img.is_file() and img.suffix.lower() in IMAGE_EXTS and not img.name.startswith("."):
                        qc_images.append(
                            {
                                "name": img.name,
                                "rel": img.relative_to(self.projects_root).as_posix(),
                            }
                        )
            # Also check project-level qc/ for single-folder projects
            proj_qc = proj_dir / "qc"
            if proj_qc.is_dir() and proj_qc != qc_dir:
                for img in sorted(proj_qc.iterdir()):
                    if img.is_file() and img.suffix.lower() in IMAGE_EXTS and not img.name.startswith("."):
                        qc_images.append(
                            {
                                "name": img.name,
                                "rel": img.relative_to(self.projects_root).as_posix(),
                            }
                        )

            docs = {}
            for dname in ("edl.md", "report.md", "specs.md", "publish_copy.md", "README.md"):
                dp = vdir / dname
                if dp.is_file():
                    docs[dname] = dp.relative_to(self.projects_root).as_posix()

            p_file = self.proxy_path_for(vp)
            proxy_ready = p_file.exists() and p_file.stat().st_size > 1024
            notes = self.load_notes(vp)

            videos.append(
                {
                    "rel": rel,
                    "name": vp.name,
                    "version_id": ver_id,
                    "version_label": ver_label,
                    "size_bytes": st.st_size,
                    "size_mib": round(st.st_size / (1024 * 1024), 2),
                    "mtime": int(st.st_mtime),
                    "mtime_iso": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    "duration_s": meta["duration_s"],
                    "width": meta["width"],
                    "height": meta["height"],
                    "fps": meta["fps"],
                    "video_mbps": meta["video_mbps"],
                    "loudness": meta["loudness"],
                    "true_peak": meta["true_peak"],
                    "decode_ok": meta["decode_ok"],
                    "qc_images": qc_images,
                    "docs": docs,
                    "proxy_ready": proxy_ready,
                    "proxy_size_mib": round(p_file.stat().st_size / (1024 * 1024), 2) if proxy_ready else None,
                    "notes_count": len(notes),
                }
            )

        videos.sort(key=lambda x: x["mtime"], reverse=True)
        mtimes = [v["mtime"] for v in videos] + [c["mtime"] for c in covers]
        latest_mtime = max(mtimes) if mtimes else int(proj_dir.stat().st_mtime)
        return {
            "id": proj_id,
            "latest_mtime": latest_mtime,
            "latest_mtime_iso": datetime.fromtimestamp(latest_mtime).strftime("%Y-%m-%d %H:%M"),
            "videos": videos,
            "covers": covers,
        }

    def scan_projects(self) -> list[dict]:
        projects: list[dict] = []
        if not self.projects_root.exists():
            return projects

        # Check for direct top-level files inside projects_root (standalone folder mode)
        top_media = [
            f
            for f in self.projects_root.iterdir()
            if f.is_file() and f.suffix.lower() in MEDIA_EXTS and not f.name.startswith(".")
        ]
        if top_media:
            root_proj = self._scan_project_dir(self.projects_root.name, self.projects_root)
            if root_proj:
                projects.append(root_proj)

        for proj_dir in sorted(self.projects_root.iterdir()):
            if not proj_dir.is_dir() or proj_dir.name.startswith(".") or proj_dir.name in BLOCKED_DIR_NAMES:
                continue
            proj = self._scan_project_dir(proj_dir.name, proj_dir)
            if proj:
                projects.append(proj)

        projects.sort(key=lambda p: p["latest_mtime"], reverse=True)
        return projects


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

    def _send_json(self, obj, status=HTTPStatus.OK):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_error_json(self, status, msg: str):
        self._send_json({"error": msg}, status=status)

    def _read_json_body(self) -> dict | None:
        clen = int(self.headers.get("Content-Length", "0") or "0")
        body_raw = self.rfile.read(min(clen, 1 << 20)) if clen > 0 else b"{}"
        try:
            data = json.loads(body_raw.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _serve_file_range(
        self,
        fp: Path,
        *,
        head_only: bool = False,
        download: bool = False,
        cache_control: str | None = None,
    ):
        if not fp.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "File not found")
            return

        st = fp.stat()
        file_size = st.st_size
        ctype, _ = mimetypes.guess_type(str(fp))
        ext = fp.suffix.lower()
        if ext == ".mp4":
            ctype = "video/mp4"
        elif ext == ".mov":
            ctype = "video/quicktime"
        elif ext == ".webp":
            ctype = "image/webp"
        elif ext == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif ext == ".css":
            ctype = "text/css; charset=utf-8"
        elif ext == ".html":
            ctype = "text/html; charset=utf-8"
        elif not ctype:
            ctype = "application/octet-stream"

        etag = f'"{st.st_ino}-{file_size}-{int(st.st_mtime)}"'
        range_hdr = self.headers.get("Range")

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
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{file_size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                end = min(end, file_size - 1)
                status = HTTPStatus.PARTIAL_CONTENT
            except ValueError:
                pass

        length = 0 if file_size == 0 else (end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("ETag", etag)
        if cache_control is not None:
            self.send_header("Cache-Control", cache_control)
        else:
            self.send_header("Cache-Control", "public, max-age=60" if ctype.startswith("image/") else "no-cache")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        if download:
            fn = quote(fp.name)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{fn}")
        self.end_headers()

        if head_only or length == 0:
            return

        chunk_size = 256 * 1024
        try:
            with fp.open("rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    buf = f.read(min(chunk_size, remaining))
                    if not buf:
                        break
                    self.wfile.write(buf)
                    remaining -= len(buf)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def do_HEAD(self):
        self._handle_get(head_only=True)

    def do_GET(self):
        self._handle_get(head_only=False)

    def _handle_get(self, head_only: bool = False):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if not self._check_auth(parsed):
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "Unauthorized")
            return

        if path in ("/", "/index.html"):
            self._serve_file_range(self.app.static_dir / "index.html", head_only=head_only, cache_control="no-cache")
            return
        if path.startswith("/static/"):
            rel = path.removeprefix("/static/")
            fp = (self.app.static_dir / rel).resolve()
            if fp.is_relative_to(self.app.static_dir) and fp.is_file():
                self._serve_file_range(fp, head_only=head_only, cache_control="no-cache")
                return
            self._send_error_json(HTTPStatus.NOT_FOUND, "Static asset not found")
            return

        if path == "/api/info":
            net = get_local_addresses()
            self._send_json(
                {
                    "service": "video-review-tool",
                    "version": "2.0.0",
                    "port": int(self.server.server_port),
                    "projects_root": str(self.app.projects_root),
                    "uptime_s": round(time.time() - self.app.start_time, 1),
                    "local_hostname": net["local_hostname"],
                    "addresses": net["addresses"],
                }
            )
            return

        if path == "/api/projects":
            self._send_json({"projects": self.app.scan_projects()})
            return

        if path == "/api/doc":
            rel = (qs.get("path") or [""])[0]
            fp = self.app.safe_resolve_project_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in DOC_EXTS:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Document not found")
                return
            self._send_json({"path": rel, "name": fp.name, "content": fp.read_text(encoding="utf-8", errors="replace")})
            return

        if path == "/api/notes":
            rel = (qs.get("path") or [""])[0]
            fp = self.app.safe_resolve_project_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Media not found")
                return
            self._send_json(
                {
                    "path": rel,
                    "kind": "image" if fp.suffix.lower() in IMAGE_EXTS else "video",
                    "notes": self.app.load_notes(fp),
                }
            )
            return

        if path == "/api/proxy":
            rel = (qs.get("path") or [""])[0]
            fp = self.app.safe_resolve_project_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in VIDEO_EXTS:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Video not found")
                return
            dst = self.app.proxy_path_for(fp)
            pkey = self.app.proxy_key_for(fp)
            if dst.exists() and dst.stat().st_size > 1024:
                self._send_json(
                    {"status": "ready", "key": pkey, "size_mib": round(dst.stat().st_size / (1024 * 1024), 2)}
                )
                return
            with self.app.proxy_lock:
                job = self.app.proxy_jobs.get(pkey)
            self._send_json(dict(job) if job else {"status": "none", "key": pkey})
            return

        if path.startswith("/media/"):
            rel = path.removeprefix("/media/")
            fp = self.app.safe_resolve_project_path(rel)
            if not fp or not fp.is_file():
                self._send_error_json(HTTPStatus.NOT_FOUND, "Media not found")
                return
            want_proxy = (qs.get("proxy") or ["0"])[0] == "1"
            download = (qs.get("download") or ["0"])[0] == "1"
            if want_proxy and fp.suffix.lower() in VIDEO_EXTS:
                p_fp = self.app.proxy_path_for(fp)
                if p_fp.exists() and p_fp.stat().st_size > 1024:
                    self._serve_file_range(p_fp, head_only=head_only, download=download)
                    return
                self._send_error_json(HTTPStatus.CONFLICT, "Proxy not ready yet")
                return
            self._serve_file_range(fp, head_only=head_only, download=download)
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self):
        parsed = urlparse(self.path)
        if not self._check_auth(parsed):
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "Unauthorized")
            return

        body = self._read_json_body()
        if body is None:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "Invalid JSON")
            return

        if parsed.path == "/api/notes":
            rel = str(body.get("path", ""))
            text = str(body.get("text", "")).strip()
            device = str(body.get("device", "")).strip()[:40]
            fp = self.app.safe_resolve_project_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Media not found")
                return
            if not text:
                self._send_error_json(HTTPStatus.BAD_REQUEST, "Empty note")
                return

            is_image = fp.suffix.lower() in IMAGE_EXTS
            mw, mh = self.app.probe_media_dimensions(fp)
            pin = sanitize_pin(body.get("pin"), mw, mh)

            note: dict = {
                "id": uuid.uuid4().hex[:10],
                "kind": "image" if is_image else "video",
                "text": text[:1500],
                "device": device,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            if not is_image:
                try:
                    time_s = max(0.0, float(body.get("time_s", 0.0)))
                except (TypeError, ValueError):
                    time_s = 0.0
                m, s = divmod(time_s, 60)
                note["time_s"] = round(time_s, 2)
                note["timecode"] = f"{int(m):02d}:{s:04.1f}"
            if pin is not None:
                note["pin"] = pin

            notes = self.app.load_notes(fp)
            notes.append(note)
            saved = self.app.save_notes(fp, notes)
            self._send_json({"ok": True, "note": note, "notes": saved}, status=HTTPStatus.CREATED)
            return

        if parsed.path == "/api/proxy":
            rel = str(body.get("path", ""))
            fp = self.app.safe_resolve_project_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in VIDEO_EXTS:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Video not found")
                return
            status = self.app.ensure_proxy(fp)
            self._send_json(status)
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")

    def do_PATCH(self):
        parsed = urlparse(self.path)
        if not self._check_auth(parsed):
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "Unauthorized")
            return

        body = self._read_json_body()
        if body is None:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "Invalid JSON")
            return

        if parsed.path == "/api/notes":
            rel = str(body.get("path", ""))
            nid = str(body.get("id", ""))
            fp = self.app.safe_resolve_project_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Media not found")
                return
            notes = self.app.load_notes(fp)
            target = next((n for n in notes if n.get("id") == nid), None)
            if not target:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Note not found")
                return

            if "text" in body:
                new_text = str(body["text"]).strip()
                if not new_text:
                    self._send_error_json(HTTPStatus.BAD_REQUEST, "Empty note")
                    return
                target["text"] = new_text[:1500]
            if "resolved" in body:
                target["resolved"] = bool(body["resolved"])
            if "pin" in body:
                if body["pin"] is None:
                    target.pop("pin", None)
                else:
                    mw, mh = self.app.probe_media_dimensions(fp)
                    pin = sanitize_pin(body["pin"], mw, mh)
                    if pin is not None:
                        target["pin"] = pin

            saved = self.app.save_notes(fp, notes)
            self._send_json({"ok": True, "note": target, "notes": saved})
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")

    def do_DELETE(self):
        parsed = urlparse(self.path)
        if not self._check_auth(parsed):
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "Unauthorized")
            return
        qs = parse_qs(parsed.query)
        if parsed.path == "/api/notes":
            rel = (qs.get("path") or [""])[0]
            nid = (qs.get("id") or [""])[0]
            fp = self.app.safe_resolve_project_path(rel)
            if not fp or not fp.is_file() or fp.suffix.lower() not in MEDIA_EXTS:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Media not found")
                return
            notes = [n for n in self.app.load_notes(fp) if n.get("id") != nid]
            saved = self.app.save_notes(fp, notes)
            self._send_json({"ok": True, "notes": saved})
            return
        self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, handler_cls, app: ReviewApp, *, quiet: bool = False):
        self.app = app
        self.quiet = quiet
        super().__init__(server_address, handler_cls)


def load_config(args: argparse.Namespace) -> dict:
    cfg = {
        "host": "0.0.0.0",
        "port": 8765,
        "projects_root": str(Path.cwd()),
        "proxy_cache_dir": str(HERE / ".proxy_cache"),
        "proxy_max_height": 1080,
        "proxy_video_bitrate": "5M",
        "auth_token": "",
    }
    cfg_path_raw = args.config or os.environ.get("REVIEW_CONFIG") or ""
    cfg_path = Path(cfg_path_raw).expanduser() if cfg_path_raw else (HERE / "config.json")
    if cfg_path.is_file():
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            # Resolve relative paths in config relative to config file directory
            for path_key in ("projects_root", "proxy_cache_dir"):
                if path_key in loaded and loaded[path_key]:
                    p = Path(str(loaded[path_key])).expanduser()
                    if not p.is_absolute():
                        loaded[path_key] = str((cfg_path.parent / p).resolve())
            cfg.update(loaded)

    # Environment variable overrides
    if os.environ.get("REVIEW_HOST"):
        cfg["host"] = os.environ["REVIEW_HOST"]
    if os.environ.get("REVIEW_PORT"):
        cfg["port"] = int(os.environ["REVIEW_PORT"])
    if os.environ.get("REVIEW_PROJECTS_ROOT"):
        cfg["projects_root"] = str(Path(os.environ["REVIEW_PROJECTS_ROOT"]).expanduser().resolve())
    if os.environ.get("REVIEW_CACHE_DIR"):
        cfg["proxy_cache_dir"] = str(Path(os.environ["REVIEW_CACHE_DIR"]).expanduser().resolve())
    if os.environ.get("REVIEW_AUTH_TOKEN") is not None:
        cfg["auth_token"] = os.environ["REVIEW_AUTH_TOKEN"]

    # CLI argument overrides
    if args.host is not None:
        cfg["host"] = args.host
    if args.port is not None:
        cfg["port"] = int(args.port)
    if args.root is not None:
        cfg["projects_root"] = str(Path(args.root).expanduser().resolve())
    if args.cache_dir is not None:
        cfg["proxy_cache_dir"] = str(Path(args.cache_dir).expanduser().resolve())
    if args.token is not None:
        cfg["auth_token"] = args.token
    return cfg


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="video-review-tool: Local & LAN Video + Cover Review Server with Figma-style Spatial Pins"
    )
    ap.add_argument("--config", default=None, help="Path to JSON config file (default: ./config.json if present)")
    ap.add_argument("--root", default=None, help="Root folder containing video/cover projects")
    ap.add_argument("--host", default=None, help="Bind host (default: 0.0.0.0)")
    ap.add_argument("--port", type=int, default=None, help="Bind port (default: 8765)")
    ap.add_argument("--cache-dir", default=None, help="Directory for 1080p proxy cache")
    ap.add_argument("--token", default=None, help="Optional auth token for remote access")
    return ap


def main():
    args = build_arg_parser().parse_args()
    cfg = load_config(args)
    app = ReviewApp(
        projects_root=Path(cfg["projects_root"]),
        proxy_cache_dir=Path(cfg["proxy_cache_dir"]),
        proxy_max_height=int(cfg.get("proxy_max_height", 1080)),
        proxy_video_bitrate=str(cfg.get("proxy_video_bitrate", "5M")),
        auth_token=str(cfg.get("auth_token", "")),
    )

    srv = ReusableThreadingHTTPServer((cfg["host"], int(cfg["port"])), ReviewHandler, app)
    net = get_local_addresses()
    print(f"video-review-tool listening on http://{cfg['host']}:{cfg['port']}", flush=True)
    print(f"  Bonjour LAN: http://{net['local_hostname']}:{cfg['port']}", flush=True)
    for a in net["addresses"]:
        print(f"  {a['kind'].upper()} ({a['interface']}): http://{a['ip']}:{cfg['port']}", flush=True)
    print(f"  Projects root: {app.projects_root}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()

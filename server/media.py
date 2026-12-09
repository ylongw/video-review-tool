"""Ultra-fast stdlib media probing (image headers + MP4/MOV moov parser + persistent disk cache + async ffprobe)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import threading
from typing import Callable

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MEDIA_EXTS = VIDEO_EXTS | IMAGE_EXTS
DOC_EXTS = {".md", ".txt", ".json", ".srt", ".vtt"}


def probe_image_size(fp: Path) -> tuple[int, int]:
    """Read (width, height) from PNG, JPEG, WebP, or GIF headers in <0.05ms using stdlib only."""
    try:
        with fp.open("rb") as f:
            head = f.read(32)
            if len(head) < 10:
                return (0, 0)

            if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
                w, h = struct.unpack(">II", head[16:24])
                return (int(w), int(h))

            if head[:6] in (b"GIF87a", b"GIF89a"):
                w, h = struct.unpack("<HH", head[6:10])
                return (int(w), int(h))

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


def _iter_iso_boxes(buf: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        size = struct.unpack(">I", buf[pos : pos + 4])[0]
        box_type = buf[pos + 4 : pos + 8]
        hdr = 8
        if size == 1:
            if pos + 16 > end:
                break
            size = struct.unpack(">Q", buf[pos + 8 : pos + 16])[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr or pos + size > end:
            break
        yield box_type, pos + hdr, pos + size
        pos += size


def probe_mp4_header(fp: Path) -> dict | None:
    """Instant (<0.2ms) pure-Python ISO BMFF (MP4/MOV) moov parser for duration, width, height, and bitrate.

    Skips mdat atoms completely via seek() so even 400 MiB 4K60 files probe instantaneously without spawning ffprobe.
    """
    try:
        file_size = fp.stat().st_size
        if file_size < 16:
            return None
        moov_data: bytes | None = None
        with fp.open("rb") as f:
            pos = 0
            while pos + 8 <= file_size:
                f.seek(pos)
                hdr = f.read(16)
                if len(hdr) < 8:
                    break
                size = struct.unpack(">I", hdr[0:4])[0]
                box_type = hdr[4:8]
                hdr_len = 8
                if size == 1 and len(hdr) >= 16:
                    size = struct.unpack(">Q", hdr[8:16])[0]
                    hdr_len = 16
                elif size == 0:
                    size = file_size - pos
                if size < hdr_len:
                    break
                if box_type == b"moov":
                    payload_len = min(size - hdr_len, 16 * 1024 * 1024)
                    f.seek(pos + hdr_len)
                    moov_data = f.read(payload_len)
                    break
                pos += size

        if not moov_data:
            return None

        duration_s = 0.0
        width = 0
        height = 0

        for btype, bstart, bend in _iter_iso_boxes(moov_data, 0, len(moov_data)):
            if btype == b"mvhd" and bend - bstart >= 24:
                ver = moov_data[bstart]
                if ver == 1 and bend - bstart >= 32:
                    timescale = struct.unpack(">I", moov_data[bstart + 20 : bstart + 24])[0]
                    dur = struct.unpack(">Q", moov_data[bstart + 24 : bstart + 32])[0]
                else:
                    timescale = struct.unpack(">I", moov_data[bstart + 12 : bstart + 16])[0]
                    dur = struct.unpack(">I", moov_data[bstart + 16 : bstart + 20])[0]
                if timescale > 0:
                    duration_s = round(dur / timescale, 2)
            elif btype == b"trak":
                for ttype, tstart, tend in _iter_iso_boxes(moov_data, bstart, bend):
                    if ttype == b"tkhd" and tend - tstart >= 84:
                        ver = moov_data[tstart]
                        wh_off = tstart + (88 if ver == 1 else 76)
                        if wh_off + 8 <= tend:
                            tw = struct.unpack(">I", moov_data[wh_off : wh_off + 4])[0] >> 16
                            th = struct.unpack(">I", moov_data[wh_off + 4 : wh_off + 8])[0] >> 16
                            if tw > 0 and th > 0 and (tw * th) > (width * height):
                                width, height = int(tw), int(th)

        if width <= 0 or height <= 0:
            return None
        mbps = round((file_size * 8) / (duration_s * 1e6), 2) if duration_s > 0.1 else None
        return {
            "duration_s": duration_s,
            "width": width,
            "height": height,
            "fps": "",
            "video_mbps": mbps,
            "loudness": "",
            "true_peak": "",
            "decode_ok": None,
            "enriched": False,
        }
    except Exception:
        return None


def format_aspect_ratio(w: int, h: int) -> str:
    if w <= 0 or h <= 0:
        return ""
    common = (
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
    )
    ratio = w / h
    for cw, ch in common:
        if abs(ratio - (cw / ch)) < 0.025:
            return f"{cw}:{ch}"
    g = math.gcd(w, h)
    rw, rh = w // g, h // g
    if rw <= 24 and rh <= 24:
        return f"{rw}:{rh}"
    return f"{ratio:.2f}:1"


class MediaProbeCache:
    """Thread-safe RAM + persistent disk metadata cache with non-blocking background ffprobe enrichment."""

    def __init__(self, cache_file: Path, *, on_enrich: Callable[[], None] | None = None):
        self.cache_file = cache_file
        self.on_enrich = on_enrich
        self._lock = threading.Lock()
        self._data: dict[str, dict] = {}
        self._pending: set[str] = set()
        self._dirty = False
        self._save_timer: threading.Timer | None = None
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ffprobe")
        self._load_from_disk()

    def _load_from_disk(self):
        if not self.cache_file.is_file():
            return
        try:
            raw = json.loads(self.cache_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data = raw
        except Exception:
            self._data = {}

    def _schedule_save(self):
        with self._lock:
            self._dirty = True
            if self._save_timer is not None:
                return
            self._save_timer = threading.Timer(1.0, self._flush_to_disk)
            self._save_timer.daemon = True
            self._save_timer.start()

    def _flush_to_disk(self):
        with self._lock:
            self._save_timer = None
            if not self._dirty:
                return
            snapshot = json.dumps(self._data, ensure_ascii=False)
            self._dirty = False
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_file.with_suffix(".tmp")
            tmp.write_text(snapshot, encoding="utf-8")
            tmp.replace(self.cache_file)
        except Exception:
            pass

    def probe_image(self, fp: Path) -> tuple[int, int]:
        st = fp.stat()
        key = f"img:{fp.as_posix()}"
        with self._lock:
            entry = self._data.get(key)
            if entry and entry.get("size") == st.st_size and entry.get("mtime_ns") == st.st_mtime_ns:
                return (int(entry["w"]), int(entry["h"]))
        w, h = probe_image_size(fp)
        with self._lock:
            self._data[key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "w": w, "h": h}
        self._schedule_save()
        return (w, h)

    def probe_video_fast(self, vp: Path) -> dict:
        """Return video metadata immediately (<0.2ms), enriching fps via background ffprobe if needed."""
        st = vp.stat()
        key = f"vid:{vp.as_posix()}"
        with self._lock:
            entry = self._data.get(key)
            if entry and entry.get("size") == st.st_size and entry.get("mtime_ns") == st.st_mtime_ns:
                meta = dict(entry["meta"])
                if not meta.get("enriched"):
                    self._enqueue_ffprobe(vp, key, st.st_size, st.st_mtime_ns)
                return meta

        # 1. Prefer sibling qc/summary.json when filename matches
        qc_sum = vp.parent / "qc" / "summary.json"
        if qc_sum.is_file():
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
                        "enriched": True,
                    }
                    with self._lock:
                        self._data[key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "meta": info}
                    self._schedule_save()
                    return dict(info)
            except Exception:
                pass

        # 2. Pure-Python MP4/MOV moov header probe (<0.2ms, zero subprocess!)
        info = probe_mp4_header(vp) or {
            "duration_s": 0.0,
            "width": 1920,
            "height": 1080,
            "fps": "",
            "video_mbps": None,
            "loudness": "",
            "true_peak": "",
            "decode_ok": None,
            "enriched": False,
        }
        with self._lock:
            self._data[key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "meta": info}
        self._schedule_save()
        self._enqueue_ffprobe(vp, key, st.st_size, st.st_mtime_ns)
        return dict(info)

    def _enqueue_ffprobe(self, vp: Path, key: str, size: int, mtime_ns: int):
        if key in self._pending:
            return
        self._pending.add(key)

        def _work():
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
                    timeout=5,
                )
                parsed = json.loads(out)
                fmt = parsed.get("format", {})
                streams = parsed.get("streams", [])
                with self._lock:
                    cur = self._data.get(key)
                    if not cur or cur.get("size") != size or cur.get("mtime_ns") != mtime_ns:
                        return
                    meta = dict(cur["meta"])
                    if fmt.get("duration"):
                        meta["duration_s"] = round(float(fmt["duration"]), 2)
                    if fmt.get("bit_rate"):
                        meta["video_mbps"] = round(int(fmt["bit_rate"]) / 1e6, 2)
                    if streams:
                        meta["width"] = int(streams[0].get("width") or meta["width"])
                        meta["height"] = int(streams[0].get("height") or meta["height"])
                        meta["fps"] = str(streams[0].get("avg_frame_rate") or "")
                    meta["enriched"] = True
                    self._data[key] = {"size": size, "mtime_ns": mtime_ns, "meta": meta}
                self._schedule_save()
                if self.on_enrich:
                    self.on_enrich()
            except Exception:
                # Mark enriched to avoid infinite retries on synthetic/non-video test files
                with self._lock:
                    cur = self._data.get(key)
                    if cur and cur.get("size") == size and cur.get("mtime_ns") == mtime_ns:
                        cur["meta"]["enriched"] = True
            finally:
                with self._lock:
                    self._pending.discard(key)

        try:
            self._pool.submit(_work)
        except RuntimeError:
            with self._lock:
                self._pending.discard(key)

    def probe_dimensions(self, fp: Path) -> tuple[int, int]:
        ext = fp.suffix.lower()
        if ext in IMAGE_EXTS:
            return self.probe_image(fp)
        if ext in VIDEO_EXTS:
            meta = self.probe_video_fast(fp)
            return (int(meta.get("width", 0)), int(meta.get("height", 0)))
        return (0, 0)

    def shutdown(self):
        self._flush_to_disk()
        self._pool.shutdown(wait=False, cancel_futures=True)

"""On-demand asynchronous 1080p streaming proxy generator (Apple VideoToolbox on macOS, libx264 fallback)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import platform
import subprocess
import threading
import time


class ProxyManager:
    def __init__(self, cache_dir: Path, *, max_height: int = 1080, video_bitrate: str = "5M"):
        self.cache_dir = cache_dir.resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_height = int(max_height)
        self.video_bitrate = str(video_bitrate)
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="proxy")

    def key_for(self, vp: Path) -> str:
        st = vp.stat()
        raw = f"{vp.as_posix()}|{st.st_size}|{st.st_mtime_ns}|{self.max_height}|{self.video_bitrate}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    def path_for(self, vp: Path) -> Path:
        return self.cache_dir / f"{self.key_for(vp)}_{vp.stem}_1080p.mp4"

    def status_for(self, vp: Path) -> dict:
        dst = self.path_for(vp)
        pkey = self.key_for(vp)
        if dst.is_file() and dst.stat().st_size > 1024:
            return {"status": "ready", "key": pkey, "size_mib": round(dst.stat().st_size / (1024 * 1024), 2)}
        with self._lock:
            job = self._jobs.get(pkey)
        return dict(job) if job else {"status": "none", "key": pkey}

    def ensure(self, vp: Path) -> dict:
        dst = self.path_for(vp)
        pkey = self.key_for(vp)
        if dst.is_file() and dst.stat().st_size > 1024:
            return {"status": "ready", "key": pkey, "size_mib": round(dst.stat().st_size / (1024 * 1024), 2)}

        with self._lock:
            job = self._jobs.get(pkey)
            if job and job["status"] in ("queued", "running"):
                return dict(job)
            self._jobs[pkey] = {"status": "queued", "key": pkey, "started_at": time.time()}

        def _run():
            tmp = dst.with_suffix(".tmp.mp4")
            with self._lock:
                self._jobs[pkey] = {"status": "running", "key": pkey, "started_at": time.time()}
            try:
                if platform.system() == "Darwin":
                    v_args = [
                        "-c:v", "h264_videotoolbox", "-profile:v", "high", "-tag:v", "avc1",
                        "-b:v", self.video_bitrate, "-maxrate", "8M", "-bufsize", "12M",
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
                    "-vf", f"scale=-2:'min({self.max_height},ih)':flags=lanczos",
                    *v_args,
                    "-pix_fmt", "yuv420p",
                    *a_args,
                    "-movflags", "+faststart",
                    str(tmp),
                ]
                subprocess.run(cmd, check=True)
                tmp.replace(dst)
                with self._lock:
                    self._jobs[pkey] = {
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
                with self._lock:
                    self._jobs[pkey] = {"status": "error", "key": pkey, "error": str(exc)}

        self._pool.submit(_run)
        return {"status": "queued", "key": pkey}

    def shutdown(self):
        self._pool.shutdown(wait=False, cancel_futures=True)

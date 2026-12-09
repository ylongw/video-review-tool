"""Fast cached project/video/cover discovery with TTL, ETag generation, and instant invalidation."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import threading
import time

from .media import IMAGE_EXTS, MEDIA_EXTS, VIDEO_EXTS, MediaProbeCache, format_aspect_ratio
from .notes import NoteStore
from .proxy import ProxyManager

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


def is_ignored_cover_file(fp: Path) -> bool:
    name_low = fp.name.lower()
    if fp.name.startswith("."):
        return True
    if name_low.startswith(SKIP_COVER_PREFIXES):
        return True
    if "_candidates." in name_low or "contact_sheet" in name_low:
        return True
    return False


class ProjectScanner:
    """Scans projects_root into structured video & cover metadata with sub-millisecond warm cache hits."""

    def __init__(
        self,
        projects_root: Path,
        *,
        probes: MediaProbeCache,
        notes: NoteStore,
        proxies: ProxyManager,
        ttl_s: float = 5.0,
    ):
        self.projects_root = projects_root.resolve()
        self.probes = probes
        self.notes = notes
        self.proxies = proxies
        self.ttl_s = max(0.0, float(ttl_s))

        self._lock = threading.Lock()
        self._cached_at = 0.0
        self._snapshot: list[dict] | None = None
        self._etag = ""

    def invalidate(self):
        with self._lock:
            self._cached_at = 0.0

    def warm_async(self):
        t = threading.Thread(target=lambda: self.get_snapshot(force=True), daemon=True, name="scanner-warm")
        t.start()

    def get_snapshot(self, *, force: bool = False) -> tuple[list[dict], str]:
        now = time.monotonic()
        with self._lock:
            if not force and self._snapshot is not None and (now - self._cached_at) < self.ttl_s:
                return self._snapshot, self._etag

        projects = self._scan_all()
        digest = hashlib.sha1(json.dumps(projects, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        etag = f'W/"{digest}"'
        with self._lock:
            self._snapshot = projects
            self._etag = etag
            self._cached_at = time.monotonic()
        return projects, etag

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

        for f in sorted(proj_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in VIDEO_EXTS and not f.name.startswith("."):
                add_video("root", f.stem[:20], f)

        # Cover discovery: release/ > covers/ > covers/<ver>/ > output/cover* > flat root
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

        for f in sorted(proj_dir.iterdir()):
            if f.is_file() and f.suffix.lower() in IMAGE_EXTS and not is_ignored_cover_file(f):
                raw_covers.append(("root", "封面", f))

        if not video_candidates and not raw_covers:
            return None

        covers: list[dict] = []
        seen_cover_sig: set[tuple[str, int]] = set()
        for group_id, group_label, img in raw_covers:
            st = img.stat()
            sig = (img.name, st.st_size)
            if sig in seen_cover_sig:
                continue
            seen_cover_sig.add(sig)
            w, h = self.probes.probe_image(img)
            aspect = format_aspect_ratio(w, h)
            img_notes = self.notes.load(img)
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
                    "notes_count": len(img_notes),
                }
            )
        covers.sort(key=lambda c: (0 if c["group"] == "release" else 1, -c["mtime"], c["name"]))

        videos: list[dict] = []
        for ver_id, ver_label, vp in video_candidates:
            st = vp.stat()
            rel = vp.relative_to(self.projects_root).as_posix()
            meta = self.probes.probe_video_fast(vp)
            vdir = vp.parent

            qc_images = []
            for qc_dir in (vdir / "qc", proj_dir / "qc"):
                if qc_dir.is_dir():
                    for img in sorted(qc_dir.iterdir()):
                        if img.is_file() and img.suffix.lower() in IMAGE_EXTS and not img.name.startswith("."):
                            qc_rel = img.relative_to(self.projects_root).as_posix()
                            if not any(x["rel"] == qc_rel for x in qc_images):
                                qc_images.append({"name": img.name, "rel": qc_rel})

            docs = {}
            for dname in ("edl.md", "report.md", "specs.md", "publish_copy.md", "README.md"):
                dp = vdir / dname
                if dp.is_file():
                    docs[dname] = dp.relative_to(self.projects_root).as_posix()

            p_file = self.proxies.path_for(vp)
            proxy_ready = p_file.is_file() and p_file.stat().st_size > 1024
            vid_notes = self.notes.load(vp)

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
                    "notes_count": len(vid_notes),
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

    def _scan_all(self) -> list[dict]:
        projects: list[dict] = []
        if not self.projects_root.is_dir():
            return projects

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

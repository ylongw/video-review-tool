"""Thread-safe persistent multi-file review notes & spatial pin annotation store."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import threading
from typing import Callable
import uuid

from .media import IMAGE_EXTS, VIDEO_EXTS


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


class NoteStore:
    """Multi-file safe `review_notes.json` manager (v2 schema, 100% backward compatible with v1)."""

    def __init__(self, *, on_change: Callable[[], None] | None = None):
        self._lock = threading.Lock()
        self.on_change = on_change

    @staticmethod
    def _notes_file(fp: Path) -> Path:
        return fp.parent / "review_notes.json"

    @staticmethod
    def _read_store(nf: Path) -> dict[str, list[dict]]:
        if not nf.is_file():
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

    def load(self, fp: Path) -> list[dict]:
        nf = self._notes_file(fp)
        store = self._read_store(nf)
        if fp.name in store:
            return list(store[fp.name])
        if "*" in store and fp.suffix.lower() in VIDEO_EXTS:
            return list(store["*"])
        return []

    def save(self, fp: Path, notes: list[dict]) -> list[dict]:
        is_video = fp.suffix.lower() in VIDEO_EXTS
        ordered = (
            sorted(notes, key=lambda n: (float(n.get("time_s") or 0.0), str(n.get("created_at") or "")))
            if is_video
            else list(notes)
        )
        nf = self._notes_file(fp)
        with self._lock:
            store = self._read_store(nf)
            if "*" in store and is_video:
                store.pop("*", None)
            store[fp.name] = ordered
            clean_files = {k: v for k, v in store.items() if v}
            payload: dict = {
                "schema_version": 2,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "files": clean_files,
            }
            if len(clean_files) == 1 and fp.name in clean_files and is_video:
                payload["video"] = fp.name
                payload["notes"] = ordered
            tmp = nf.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(nf)
        if self.on_change:
            self.on_change()
        return ordered

    def create(
        self,
        fp: Path,
        *,
        text: str,
        device: str = "",
        time_s: float | None = None,
        raw_pin=None,
        media_dims: tuple[int, int] = (0, 0),
    ) -> tuple[dict, list[dict]]:
        is_image = fp.suffix.lower() in IMAGE_EXTS
        mw, mh = media_dims
        pin = sanitize_pin(raw_pin, mw, mh)
        note: dict = {
            "id": uuid.uuid4().hex[:10],
            "kind": "image" if is_image else "video",
            "text": text.strip()[:1500],
            "device": device.strip()[:40],
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        if not is_image:
            ts = max(0.0, float(time_s or 0.0))
            m, s = divmod(ts, 60)
            note["time_s"] = round(ts, 2)
            note["timecode"] = f"{int(m):02d}:{s:04.1f}"
        if pin is not None:
            note["pin"] = pin

        notes = self.load(fp)
        notes.append(note)
        saved = self.save(fp, notes)
        return note, saved

    def update(
        self,
        fp: Path,
        note_id: str,
        *,
        text: str | None = None,
        resolved: bool | None = None,
        pin_present: bool = False,
        raw_pin=None,
        media_dims: tuple[int, int] = (0, 0),
    ) -> tuple[dict | None, list[dict]]:
        notes = self.load(fp)
        target = next((n for n in notes if n.get("id") == note_id), None)
        if not target:
            return None, notes
        if text is not None:
            target["text"] = text.strip()[:1500]
        if resolved is not None:
            target["resolved"] = bool(resolved)
        if pin_present:
            if raw_pin is None:
                target.pop("pin", None)
            else:
                pin = sanitize_pin(raw_pin, media_dims[0], media_dims[1])
                if pin is not None:
                    target["pin"] = pin
        saved = self.save(fp, notes)
        return target, saved

    def delete(self, fp: Path, note_id: str) -> list[dict]:
        notes = [n for n in self.load(fp) if n.get("id") != note_id]
        return self.save(fp, notes)

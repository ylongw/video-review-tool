"""Unit tests for spatial pin sanitization and multi-file review_notes.json persistence."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from server.notes import NoteStore, compute_region_label, sanitize_pin


class NoteStoreTests(unittest.TestCase):
    def test_region_and_pin_sanitization(self):
        self.assertEqual(compute_region_label(10.0, 10.0), "左上")
        self.assertEqual(compute_region_label(50.0, 50.0), "画面中央")
        self.assertEqual(compute_region_label(92.0, 88.0), "右下")

        pin = sanitize_pin({"x_pct": 74.24, "y_pct": 18.51}, 3840, 2160)
        assert pin is not None
        self.assertEqual((pin["x_pct"], pin["y_pct"]), (74.2, 18.5))
        self.assertEqual(pin["px_x"], round(0.742 * 3840))
        self.assertEqual(pin["px_y"], round(0.185 * 2160))
        self.assertEqual(pin["region"], "右上")

        clamped = sanitize_pin({"x_pct": 150, "y_pct": -10}, 1600, 1200)
        assert clamped is not None
        self.assertEqual((clamped["x_pct"], clamped["y_pct"]), (100.0, 0.0))
        self.assertEqual((clamped["px_x"], clamped["px_y"]), (1600, 0))

    def test_legacy_v1_compat_and_multifile_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            vid = folder / "demo.mp4"
            cov = folder / "cover_4x3.jpg"
            vid.write_bytes(b"fake")
            cov.write_bytes(b"fake")

            (folder / "review_notes.json").write_text(
                json.dumps(
                    {
                        "video": "demo.mp4",
                        "notes": [{"id": "old1", "time_s": 5.0, "timecode": "00:05.0", "text": "历史批注"}],
                    }
                ),
                encoding="utf-8",
            )

            changes = []
            store = NoteStore(on_change=lambda: changes.append(1))
            self.assertEqual(len(store.load(vid)), 1)
            self.assertEqual(len(store.load(cov)), 0)

            cov_note, _ = store.create(
                cov,
                text="封面标题加粗",
                raw_pin={"x_pct": 50.0, "y_pct": 15.0},
                media_dims=(1600, 1200),
            )
            self.assertEqual((cov_note["pin"]["px_x"], cov_note["pin"]["px_y"]), (800, 180))
            self.assertEqual(len(store.load(vid)), 1)
            self.assertEqual(len(store.load(cov)), 1)
            self.assertEqual(len(changes), 1)


if __name__ == "__main__":
    unittest.main()

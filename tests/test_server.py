"""Unit and integration tests for video-review-tool (stdlib only)."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
import zlib

import review_server as rs


def make_minimal_png(width: int, height: int) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF)
    iend = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
    return sig + ihdr + iend


def make_minimal_jpeg(width: int, height: int) -> bytes:
    # Minimal SOI + SOF0 header + EOI sufficient for header dimension probing
    sof0_payload = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload
    return b"\xff\xd8" + sof0 + b"\xff\xd9"


class HelperUnitTests(unittest.TestCase):
    def test_probe_image_sizes(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            png_file = p / "cover_4x3.png"
            jpg_file = p / "cover_3x4.jpg"
            png_file.write_bytes(make_minimal_png(1600, 1200))
            jpg_file.write_bytes(make_minimal_jpeg(1200, 1600))

            self.assertEqual(rs.probe_image_size(png_file), (1600, 1200))
            self.assertEqual(rs.probe_image_size(jpg_file), (1200, 1600))
            self.assertEqual(rs.format_aspect_ratio(1600, 1200), "4:3")
            self.assertEqual(rs.format_aspect_ratio(1200, 1600), "3:4")
            self.assertEqual(rs.format_aspect_ratio(3840, 2160), "16:9")

    def test_region_and_pin_sanitization(self):
        self.assertEqual(rs.compute_region_label(10.0, 10.0), "左上")
        self.assertEqual(rs.compute_region_label(50.0, 50.0), "画面中央")
        self.assertEqual(rs.compute_region_label(92.0, 88.0), "右下")

        pin = rs.sanitize_pin({"x_pct": 74.24, "y_pct": 18.51}, 3840, 2160)
        self.assertIsNotNone(pin)
        assert pin is not None
        self.assertEqual(pin["x_pct"], 74.2)
        self.assertEqual(pin["y_pct"], 18.5)
        self.assertEqual(pin["px_x"], round(0.742 * 3840))
        self.assertEqual(pin["px_y"], round(0.185 * 2160))
        self.assertEqual(pin["media_w"], 3840)
        self.assertEqual(pin["media_h"], 2160)
        self.assertEqual(pin["region"], "右上")

        # Out-of-range coordinates clamp safely
        clamped = rs.sanitize_pin({"x_pct": 150, "y_pct": -10}, 1600, 1200)
        assert clamped is not None
        self.assertEqual((clamped["x_pct"], clamped["y_pct"]), (100.0, 0.0))
        self.assertEqual((clamped["px_x"], clamped["px_y"]), (1600, 0))


class ReviewServerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "projects"
        self.cache = Path(self.tmp.name) / "cache"
        self.root.mkdir(parents=True)

        # Build a realistic project directory
        proj = self.root / "2026-12_Demo_Project"
        (proj / "release").mkdir(parents=True)
        (proj / "edit" / "v1").mkdir(parents=True)
        (proj / "covers" / "assets").mkdir(parents=True)
        (proj / "covers" / "v1").mkdir(parents=True)
        (proj / "footage").mkdir(parents=True)

        # Fake video bytes (sufficient for range streaming & notes)
        (proj / "release" / "final_4k.mp4").write_bytes(b"0123456789" * 100)
        (proj / "edit" / "v1" / "draft_v1.mp4").write_bytes(b"abcdefghij" * 50)
        (proj / "footage" / "raw_cam.mp4").write_bytes(b"SECRET_RAW")

        # Legacy v1 review_notes.json inside edit/v1/
        legacy_notes = {
            "video": "draft_v1.mp4",
            "updated_at": "2026-12-09T00:00:00Z",
            "notes": [{"id": "leg001", "time_s": 12.5, "timecode": "00:12.5", "text": "旧版批注"}],
        }
        (proj / "edit" / "v1" / "review_notes.json").write_text(json.dumps(legacy_notes), encoding="utf-8")

        # Covers: release 4x3 + duplicate in covers/ + distinct v1 3x4 + ignored asset still
        cover_4x3 = make_minimal_png(1600, 1200)
        cover_3x4 = make_minimal_jpeg(1200, 1600)
        (proj / "release" / "demo_cover_4x3.png").write_bytes(cover_4x3)
        (proj / "covers" / "demo_cover_4x3.png").write_bytes(cover_4x3)  # exact duplicate -> deduped
        (proj / "covers" / "v1" / "demo_cover_v1_3x4.jpg").write_bytes(cover_3x4)
        (proj / "covers" / "assets" / "still_helper.png").write_bytes(cover_4x3)  # must be skipped

        self.app = rs.ReviewApp(projects_root=self.root, proxy_cache_dir=self.cache)
        self.srv = rs.ReusableThreadingHTTPServer(("127.0.0.1", 0), rs.ReviewHandler, self.app, quiet=True)
        self.port = self.srv.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def _req_json(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = Request(self.base + path, data=data, headers=headers, method=method)
        with urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_scan_projects_covers_dedup_and_asset_filter(self):
        status, data = self._req_json("GET", "/api/projects")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["projects"]), 1)
        proj = data["projects"][0]
        self.assertEqual(proj["id"], "2026-12_Demo_Project")
        self.assertEqual(len(proj["videos"]), 2)

        # Should find release 4x3 + covers/v1 3x4, skip covers/assets and deduplicate covers/demo_cover_4x3.png
        cover_rels = [c["rel"] for c in proj["covers"]]
        self.assertEqual(len(cover_rels), 2)
        self.assertIn("2026-12_Demo_Project/release/demo_cover_4x3.png", cover_rels)
        self.assertIn("2026-12_Demo_Project/covers/v1/demo_cover_v1_3x4.jpg", cover_rels)
        self.assertTrue(all("assets" not in r for r in cover_rels))

        c43 = next(c for c in proj["covers"] if c["rel"].endswith("demo_cover_4x3.png"))
        self.assertEqual((c43["width"], c43["height"], c43["aspect"]), (1600, 1200, "4:3"))

    def test_legacy_notes_and_multifile_spatial_pins(self):
        # 1. Legacy v1 note loads cleanly
        v1_rel = "2026-12_Demo_Project/edit/v1/draft_v1.mp4"
        _, res = self._req_json("GET", f"/api/notes?path={quote(v1_rel)}")
        self.assertEqual(len(res["notes"]), 1)
        self.assertEqual(res["notes"][0]["text"], "旧版批注")

        # 2. Add spatial pin note to release video AND separate spatial pin note to release cover in SAME folder!
        vid_rel = "2026-12_Demo_Project/release/final_4k.mp4"
        cov_rel = "2026-12_Demo_Project/release/demo_cover_4x3.png"

        st, vid_created = self._req_json(
            "POST",
            "/api/notes",
            {
                "path": vid_rel,
                "time_s": 53.8,
                "text": "右上角参数条去掉底边",
                "device": "iPad",
                "pin": {"x_pct": 74.2, "y_pct": 18.5, "media_w": 3840, "media_h": 2160},
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(vid_created["note"]["pin"]["region"], "右上")

        st, cov_created = self._req_json(
            "POST",
            "/api/notes",
            {
                "path": cov_rel,
                "text": "封面标题字重再加粗一点",
                "device": "Mac/Web",
                "pin": {"x_pct": 50.0, "y_pct": 15.0},
            },
        )
        self.assertEqual(st, 201)
        cov_pin = cov_created["note"]["pin"]
        self.assertEqual((cov_pin["px_x"], cov_pin["px_y"]), (800, 180))
        self.assertEqual((cov_pin["media_w"], cov_pin["media_h"]), (1600, 1200))
        self.assertEqual(cov_pin["region"], "顶部居中")
        self.assertNotIn("time_s", cov_created["note"])

        # Verify video and cover notes in release/review_notes.json do NOT collide!
        _, vid_notes = self._req_json("GET", f"/api/notes?path={quote(vid_rel)}")
        _, cov_notes = self._req_json("GET", f"/api/notes?path={quote(cov_rel)}")
        self.assertEqual(len(vid_notes["notes"]), 1)
        self.assertEqual(len(cov_notes["notes"]), 1)
        self.assertEqual(vid_notes["notes"][0]["text"], "右上角参数条去掉底边")
        self.assertEqual(cov_notes["notes"][0]["text"], "封面标题字重再加粗一点")

        # PATCH note text + DELETE note
        cov_id = cov_created["note"]["id"]
        _, patched = self._req_json(
            "PATCH",
            "/api/notes",
            {"path": cov_rel, "id": cov_id, "text": "封面标题下移 20px"},
        )
        self.assertEqual(patched["note"]["text"], "封面标题下移 20px")

        _, deleted = self._req_json("DELETE", f"/api/notes?path={quote(cov_rel)}&id={quote(cov_id)}")
        self.assertEqual(deleted["notes"], [])
        # Video note must still be intact!
        _, vid_after = self._req_json("GET", f"/api/notes?path={quote(vid_rel)}")
        self.assertEqual(len(vid_after["notes"]), 1)

    def test_security_path_jail_and_range_streaming(self):
        # Block path traversal and raw footage directory
        for bad in (
            "/media/../../etc/passwd",
            "/media/2026-12_Demo_Project/footage/raw_cam.mp4",
        ):
            with self.assertRaises(HTTPError) as ctx:
                urlopen(self.base + bad, timeout=5)
            self.assertEqual(ctx.exception.code, 404)
            ctx.exception.close()

        # HTTP 206 Partial Content byte-range streaming
        req = Request(self.base + "/media/2026-12_Demo_Project/release/final_4k.mp4", headers={"Range": "bytes=10-19"})
        with urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(resp.headers.get("Content-Range"), "bytes 10-19/1000")
            self.assertEqual(resp.read(), b"0123456789")

        # Invalid range returns 416
        bad_req = Request(
            self.base + "/media/2026-12_Demo_Project/release/final_4k.mp4", headers={"Range": "bytes=5000-6000"}
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(bad_req, timeout=5)
        self.assertEqual(ctx.exception.code, 416)
        ctx.exception.close()

    def test_auth_token_enforcement(self):
        self.app.auth_token = "secret-test-token"
        try:
            with self.assertRaises(HTTPError) as ctx:
                urlopen(self.base + "/api/projects", timeout=5)
            self.assertEqual(ctx.exception.code, 401)
            ctx.exception.close()

            req = Request(self.base + "/api/projects", headers={"Authorization": "Bearer secret-test-token"})
            with urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            self.app.auth_token = ""


if __name__ == "__main__":
    unittest.main()

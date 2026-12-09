"""End-to-end integration tests for video-review-tool HTTP API, SPA routes, caching, gzip, and security."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from server.app import ReusableThreadingHTTPServer, ReviewApp, ReviewHandler
from server.config import ServerConfig
from tests.test_media import make_minimal_jpeg, make_minimal_mp4, make_minimal_png


class ReviewServerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "projects"
        self.cache = Path(self.tmp.name) / "cache"
        self.root.mkdir(parents=True)

        proj = self.root / "2026-12_Demo_Project"
        (proj / "release").mkdir(parents=True)
        (proj / "edit" / "v1").mkdir(parents=True)
        (proj / "covers" / "assets").mkdir(parents=True)
        (proj / "covers" / "v1").mkdir(parents=True)
        (proj / "footage").mkdir(parents=True)

        (proj / "release" / "final_4k.mp4").write_bytes(make_minimal_mp4(3840, 2160, 95.0))
        (proj / "edit" / "v1" / "draft_v1.mp4").write_bytes(make_minimal_mp4(1920, 1080, 90.0))
        (proj / "footage" / "raw_cam.mp4").write_bytes(b"SECRET_RAW")

        (proj / "edit" / "v1" / "review_notes.json").write_text(
            json.dumps({"video": "draft_v1.mp4", "notes": [{"id": "leg001", "time_s": 12.5, "timecode": "00:12.5", "text": "旧版批注"}]}),
            encoding="utf-8",
        )

        cover_4x3 = make_minimal_png(1600, 1200)
        cover_3x4 = make_minimal_jpeg(1200, 1600)
        (proj / "release" / "demo_cover_4x3.png").write_bytes(cover_4x3)
        (proj / "covers" / "demo_cover_4x3.png").write_bytes(cover_4x3)
        (proj / "covers" / "v1" / "demo_cover_v1_3x4.jpg").write_bytes(cover_3x4)
        (proj / "covers" / "assets" / "still_helper.png").write_bytes(cover_4x3)

        cfg = ServerConfig(projects_root=self.root, proxy_cache_dir=self.cache, scan_ttl_s=10.0)
        self.app = ReviewApp(cfg)
        self.srv = ReusableThreadingHTTPServer(("127.0.0.1", 0), ReviewHandler, self.app, quiet=True)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.app.shutdown()
        self.tmp.cleanup()

    def _req_json(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        hdrs = dict(headers or {})
        if data is not None:
            hdrs["Content-Type"] = "application/json"
        req = Request(self.base + path, data=data, headers=hdrs, method=method)
        with urlopen(req, timeout=5) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return resp.status, dict(resp.headers), json.loads(raw.decode("utf-8"))

    def test_spa_routes_and_gzip(self):
        st_info, _, info = self._req_json("GET", "/api/info")
        self.assertEqual(st_info, 200)
        self.assertEqual(info["service"], "video-review-tool")
        self.assertIn("local_hostname", info)

        for route in ("/", "/covers", "/covers/"):
            req = Request(self.base + route, headers={"Accept-Encoding": "gzip"})
            with urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Content-Encoding"), "gzip")
                html = gzip.decompress(resp.read()).decode("utf-8")
                self.assertIn('id="videoPage"', html)
                self.assertIn('id="coverPage"', html)

    def test_projects_etag_304_dedup_and_speed(self):
        t0 = time.perf_counter()
        status, hdrs, data = self._req_json("GET", "/api/projects", headers={"Accept-Encoding": "gzip"})
        elapsed_ms = (time.perf_counter() - t0) * 1000
        self.assertEqual(status, 200)
        self.assertLess(elapsed_ms, 500.0)
        etag = hdrs.get("ETag")
        self.assertTrue(etag)

        # Conditional GET returns 304 Not Modified immediately
        req_304 = Request(self.base + "/api/projects", headers={"If-None-Match": etag})
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req_304, timeout=5)
        self.assertEqual(ctx.exception.code, 304)
        ctx.exception.close()

        proj = data["projects"][0]
        self.assertEqual(len(proj["videos"]), 2)
        self.assertEqual(len(proj["covers"]), 2)
        self.assertTrue(all("assets" not in c["rel"] for c in proj["covers"]))
        v4k = next(v for v in proj["videos"] if v["name"] == "final_4k.mp4")
        self.assertEqual((v4k["width"], v4k["height"]), (3840, 2160))

    def test_multifile_spatial_notes_and_cache_invalidation(self):
        vid_rel = "2026-12_Demo_Project/release/final_4k.mp4"
        cov_rel = "2026-12_Demo_Project/release/demo_cover_4x3.png"

        _, hdr1, _ = self._req_json("GET", "/api/projects")
        etag1 = hdr1["ETag"]

        st, _, vid_created = self._req_json(
            "POST",
            "/api/notes",
            {
                "path": vid_rel,
                "time_s": 53.8,
                "text": "右上角参数条去掉底边",
                "device": "iPad",
                "pin": {"x_pct": 74.2, "y_pct": 18.5},
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual((vid_created["note"]["pin"]["media_w"], vid_created["note"]["pin"]["media_h"]), (3840, 2160))

        # Scanner cache must have been invalidated immediately so ETag changes
        _, hdr2, proj_after = self._req_json("GET", "/api/projects")
        self.assertNotEqual(etag1, hdr2["ETag"])
        v4k = next(v for v in proj_after["projects"][0]["videos"] if v["rel"] == vid_rel)
        self.assertEqual(v4k["notes_count"], 1)

        # Cover note in the same release/ folder stays isolated
        st, _, cov_created = self._req_json(
            "POST",
            "/api/notes",
            {"path": cov_rel, "text": "主标题加粗", "pin": {"x_pct": 50.0, "y_pct": 15.0}},
        )
        self.assertEqual(st, 201)
        self.assertEqual((cov_created["note"]["pin"]["px_x"], cov_created["note"]["pin"]["px_y"]), (800, 180))

        cid = cov_created["note"]["id"]
        _, _, patched = self._req_json("PATCH", "/api/notes", {"path": cov_rel, "id": cid, "text": "主标题下移 20px"})
        self.assertEqual(patched["note"]["text"], "主标题下移 20px")

        _, _, deleted = self._req_json("DELETE", f"/api/notes?path={quote(cov_rel)}&id={quote(cid)}")
        self.assertEqual(deleted["notes"], [])
        _, _, vid_notes = self._req_json("GET", f"/api/notes?path={quote(vid_rel)}")
        self.assertEqual(len(vid_notes["notes"]), 1)

    def test_security_range_and_auth(self):
        for bad in ("/media/../../etc/passwd", "/media/2026-12_Demo_Project/footage/raw_cam.mp4"):
            with self.assertRaises(HTTPError) as ctx:
                urlopen(self.base + bad, timeout=5)
            self.assertEqual(ctx.exception.code, 404)
            ctx.exception.close()

        req = Request(self.base + "/media/2026-12_Demo_Project/release/final_4k.mp4", headers={"Range": "bytes=0-15"})
        with urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(len(resp.read()), 16)

        bad_rng = Request(
            self.base + "/media/2026-12_Demo_Project/release/final_4k.mp4", headers={"Range": "bytes=999999-1000000"}
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(bad_rng, timeout=5)
        self.assertEqual(ctx.exception.code, 416)
        ctx.exception.close()

        self.app.auth_token = "secret-test-token"
        try:
            with self.assertRaises(HTTPError) as ctx:
                urlopen(self.base + "/api/projects", timeout=5)
            self.assertEqual(ctx.exception.code, 401)
            ctx.exception.close()

            req_ok = Request(self.base + "/api/projects", headers={"Authorization": "Bearer secret-test-token"})
            with urlopen(req_ok, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            self.app.auth_token = ""


if __name__ == "__main__":
    unittest.main()

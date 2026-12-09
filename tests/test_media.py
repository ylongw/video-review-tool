"""Unit tests for pure-stdlib image & MP4 header probing and aspect-ratio formatting."""
from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from server.media import format_aspect_ratio, probe_image_size, probe_mp4_header


def make_minimal_png(width: int, height: int) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr_data) & 0xFFFFFFFF)
    iend = struct.pack(">I", 0) + b"IEND" + struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
    return sig + ihdr + iend


def make_minimal_jpeg(width: int, height: int) -> bytes:
    sof0_payload = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload
    return b"\xff\xd8" + sof0 + b"\xff\xd9"


def make_minimal_mp4(width: int, height: int, duration_s: float) -> bytes:
    """Build a valid ISO BMFF ftyp + moov (mvhd + trak/tkhd) + mdat container for header probing."""
    def box(btype: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", 8 + len(payload)) + btype + payload

    timescale = 1000
    dur_units = int(round(duration_s * timescale))
    # mvhd version 0: 4B flags + 4B create + 4B mod + 4B timescale + 4B duration + 80B rest
    mvhd_payload = struct.pack(">IIIII", 0, 0, 0, timescale, dur_units) + (b"\x00" * 80)
    # tkhd version 0: 76B header/matrix + 4B width (16.16 fixed) + 4B height (16.16 fixed)
    tkhd_payload = (b"\x00" * 76) + struct.pack(">II", width << 16, height << 16)
    trak = box(b"trak", box(b"tkhd", tkhd_payload))
    moov = box(b"moov", box(b"mvhd", mvhd_payload) + trak)
    ftyp = box(b"ftyp", b"isom\x00\x00\x02\x00isommp41")
    mdat = box(b"mdat", b"\x00" * 1024)
    return ftyp + mdat + moov


class MediaProbeTests(unittest.TestCase):
    def test_probe_png_and_jpeg_and_aspect_ratio(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            png_f = p / "cover_4x3.png"
            jpg_f = p / "cover_3x4.jpg"
            png_f.write_bytes(make_minimal_png(1600, 1200))
            jpg_f.write_bytes(make_minimal_jpeg(1200, 1600))

            self.assertEqual(probe_image_size(png_f), (1600, 1200))
            self.assertEqual(probe_image_size(jpg_f), (1200, 1600))
            self.assertEqual(format_aspect_ratio(1600, 1200), "4:3")
            self.assertEqual(format_aspect_ratio(1200, 1600), "3:4")
            self.assertEqual(format_aspect_ratio(3840, 2160), "16:9")

    def test_probe_mp4_header_without_ffprobe(self):
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "clip.mp4"
            mp4.write_bytes(make_minimal_mp4(3840, 2160, 101.5))
            meta = probe_mp4_header(mp4)
            self.assertIsNotNone(meta)
            assert meta is not None
            self.assertEqual(meta["width"], 3840)
            self.assertEqual(meta["height"], 2160)
            self.assertAlmostEqual(meta["duration_s"], 101.5, places=1)


if __name__ == "__main__":
    unittest.main()

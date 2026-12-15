"""Synthetic pixel fixtures, no real product baselines or browser needed."""

import json
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "plugins/vibecode-harness/tools/visual.py"


def png(pixels, compression=6, *, height=1):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    header = struct.pack(">IIBBBBB", len(pixels), height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress((b"\0" + pixels) * height, compression))
        + chunk(b"IEND", b"")
    )


class Visual(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.screen = self.root / "screen.png"
        self.screen.write_bytes(png(b"\0\xff"))

    def run_tool(self, *args, code=0):
        proc = subprocess.run(
            [sys.executable, "-B", TOOL, *args],
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def test_owner_baseline_preserved(self):
        args = ["approve", "product-390", "screen.png", "--keep", "photo", "--avoid", "badges"]
        self.run_tool(*args, code=2)
        self.assertFalse((self.root / "docs").exists())
        self.run_tool(*args, "--owner-approved")
        self.assertEqual(self.run_tool("list")["product-390"]["keep"], "photo")
        self.screen.write_bytes(png(b"\0\xff", 0))
        self.assertEqual(self.run_tool("compare", "product-390", self.screen)["changed_pixels"], 0)
        shots = self.root / "current"
        shots.mkdir()
        self.run_tool("suite", shots, code=2)
        (shots / "product-390.png").write_bytes(self.screen.read_bytes())
        self.assertTrue(self.run_tool("suite", shots)["match"])
        self.screen.write_bytes(png(b"\0\xfe"))
        (shots / "product-390.png").write_bytes(self.screen.read_bytes())
        self.assertFalse(self.run_tool("suite", shots, code=1)["match"])
        diff = self.run_tool("compare", "product-390", self.screen, code=1)
        self.assertEqual(diff["changed_pixels"], 1)
        self.assertEqual(diff["bounds"], [1, 0, 1, 0])
        self.run_tool(*args, "--owner-approved", code=2)
        self.screen.write_bytes(png(b"\0"))
        self.assertEqual(
            self.run_tool("compare", "product-390", self.screen, code=1)["reason"], "size mismatch"
        )
        saved = self.root / "docs/ui-baselines/product-390/screen.png"
        saved.write_bytes(self.screen.read_bytes())
        self.run_tool("compare", "product-390", self.screen, code=2)

    def test_missing_bad_and_unapproved_inputs(self):
        self.run_tool("compare", "unknown", self.screen, code=2)
        self.run_tool("compare", "../escape", self.screen, code=2)
        self.run_tool("diff", self.screen, self.screen)
        self.assertFalse((self.root / "docs").exists())
        self.screen.write_bytes(b"not a PNG")
        self.run_tool("diff", self.screen, self.screen, code=2)
        self.screen.write_bytes(b"\xff\xd8\xff")
        self.assertIn("JPEG", self.run_tool("diff", self.screen, self.screen, code=2)["error"])

    def test_corrupt_or_missing_final_chunk_is_invalid(self):
        data = self.screen.read_bytes()
        for damaged in (data[:-12], data[:-1] + bytes([data[-1] ^ 1])):
            with self.subTest(length=len(damaged)):
                other = self.root / "invalid.png"
                other.write_bytes(damaged)
                self.assertIn("error", self.run_tool("diff", self.screen, other, code=2))

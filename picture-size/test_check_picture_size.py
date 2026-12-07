import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_picture_size as cps


def png(colour_type, pad=0):
    """A minimal PNG of the given colour type whose total size is at least `pad` bytes (extra text chunk)."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    body = cps.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, colour_type, 0, 0, 0))
    if pad:
        body += chunk(b"tEXt", b"k\0" + b"x" * pad)
    return body + chunk(b"IDAT", zlib.compress(b"\0\0\0\0\0")) + chunk(b"IEND", b"")


class Repo(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.root = self.d.name
        self.git("init", "-q")
        self.baseline = os.path.join(self.root, ".github", "picture-size-baseline.json")

    def tearDown(self):
        self.d.cleanup()

    def git(self, *args):
        subprocess.run(["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@t"] + list(args), check=True, capture_output=True)

    def add(self, rel, data):
        fp = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        with open(fp, "wb") as fh:
            fh.write(data)
        self.git("add", "-f", rel)

    def run_check(self, **kw):
        return cps.check(self.root, self.baseline, **kw)


class Rules(Repo):
    def test_clean_repo(self):
        self.add("a.png", png(3))
        self.add("code.py", b"x")
        self.assertEqual(self.run_check(), ([], 0))

    def test_small_full_colour_png_passes(self):
        self.add("a.png", png(6))
        self.assertEqual(self.run_check()[0], [])

    def test_large_full_colour_png_fails(self):
        self.add("icons/a.png", png(6, 70_000))
        bad, _ = self.run_check()
        self.assertEqual(len(bad), 1)
        self.assertIn("icons/a.png: a full-colour PNG", bad[0])

    def test_large_palette_png_passes_until_the_cap(self):
        self.add("a.png", png(3, 100_000))
        self.assertEqual(self.run_check()[0], [])
        self.add("b.png", png(3, 310_000))
        self.assertIn("b.png: ", self.run_check()[0][0])
        self.assertIn("over 300000", self.run_check()[0][0])

    def test_truecolour_type_2_counts_as_full_colour(self):
        self.add("a.png", png(2, 70_000))
        self.assertIn("full-colour", self.run_check()[0][0])

    def test_not_a_png(self):
        self.add("a.png", b"\xff\xd8\xff not really")
        self.assertIn("not a PNG", self.run_check()[0][0])

    def test_bmp_and_big_jpg_webp(self):
        self.add("a.bmp", b"BM")
        self.add("b.jpg", b"j" * 400_000)
        self.add("c.webp", b"w" * 400_000)
        self.add("d.jpeg", b"j" * 1000)
        bad, _ = self.run_check()
        self.assertEqual(sorted(x.split(":")[0] for x in bad), ["a.bmp", "b.jpg", "c.webp"])

    def test_untracked_file_is_ignored(self):
        self.add("a.png", png(3))
        with open(os.path.join(self.root, "big.png"), "wb") as fh:
            fh.write(png(6, 90_000))
        self.assertEqual(self.run_check()[0], [])

    def test_extension_case_is_ignored(self):
        self.add("A.PNG", png(6, 90_000))
        self.assertEqual(len(self.run_check()[0]), 1)

    def test_custom_limits(self):
        self.add("a.png", png(3, 5_000))
        self.assertEqual(len(self.run_check(max_bytes=1000)[0]), 1)


class Baseline(Repo):
    def test_write_then_check_is_clean(self):
        self.add("a.png", png(6, 90_000))
        self.assertEqual(cps.write_baseline(self.root, self.baseline, 300_000, 65_536), 1)
        self.assertEqual(self.run_check(), ([], 1))

    def test_changed_file_is_not_waived(self):
        self.add("a.png", png(6, 90_000))
        cps.write_baseline(self.root, self.baseline, 300_000, 65_536)
        self.add("a.png", png(6, 95_000))
        bad, waived = self.run_check()
        self.assertEqual(waived, 0)
        self.assertIn("older version", bad[0])

    def test_fixed_file_leaves_a_stale_entry(self):
        self.add("a.png", png(6, 90_000))
        cps.write_baseline(self.root, self.baseline, 300_000, 65_536)
        self.add("a.png", png(3, 90_000))
        bad, _ = self.run_check()
        self.assertEqual(len(bad), 1)
        self.assertIn("stale baseline entry", bad[0])

    def test_removed_file_leaves_a_stale_entry(self):
        self.add("a.png", png(6, 90_000))
        cps.write_baseline(self.root, self.baseline, 300_000, 65_536)
        self.git("rm", "-q", "-f", "a.png")
        self.assertIn("stale", self.run_check()[0][0])

    def test_entry_without_reason_fails(self):
        self.add("a.png", png(6, 90_000))
        cps.write_baseline(self.root, self.baseline, 300_000, 65_536)
        data = json.load(open(self.baseline))
        data["entries"][0]["reason"] = " "
        json.dump(data, open(self.baseline, "w"))
        self.assertIn("no reason", self.run_check()[0][0])

    def test_rewrite_keeps_a_written_reason_and_drops_fixed(self):
        self.add("a.png", png(6, 90_000))
        self.add("b.png", png(6, 91_000))
        cps.write_baseline(self.root, self.baseline, 300_000, 65_536)
        data = json.load(open(self.baseline))
        data["entries"][0]["reason"] = "decided 2026-12-07: full-screen banner"
        json.dump(data, open(self.baseline, "w"))
        self.add("b.png", png(3, 91_000))
        self.assertEqual(cps.write_baseline(self.root, self.baseline, 300_000, 65_536), 1)
        self.assertEqual(json.load(open(self.baseline))["entries"][0]["reason"], "decided 2026-12-07: full-screen banner")

    def test_unreadable_baseline_stops_the_check(self):
        os.makedirs(os.path.dirname(self.baseline))
        open(self.baseline, "w").write("{not json")
        with self.assertRaises(SystemExit):
            self.run_check()

    def test_not_a_git_checkout_stops_the_check(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit):
                cps.check(d, os.path.join(d, "b.json"))


class Cli(Repo):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "check_picture_size.py"), "--root", self.root] + list(args), capture_output=True, text=True)

    def test_exit_codes(self):
        self.add("a.png", png(3))
        self.assertEqual(self.run_cli().returncode, 0)
        self.add("b.png", png(6, 90_000))
        r = self.run_cli()
        self.assertEqual(r.returncode, 1)
        self.assertIn("b.png", r.stdout)
        self.assertEqual(self.run_cli("--write-baseline").returncode, 0)
        self.assertEqual(self.run_cli().returncode, 0)


if __name__ == "__main__":
    unittest.main()

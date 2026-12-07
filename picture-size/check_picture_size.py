#!/usr/bin/env python3
"""Picture size guard: fail a repository that carries a picture that is too big for what it shows.

Pictures add to a repository, and to the size of every tool built from it, far faster than code does. This check reads the files git
tracks (`git ls-files`) and fails on:

* a picture over --max-bytes (default 300,000);
* a full-colour PNG (colour type 2 or 6) over --full-colour-bytes (default 65,536): write it as a 256-colour palette PNG instead;
* a .png file that is not a PNG, and a .bmp file (uncompressed).

Pictures are .png .jpg .jpeg .gif .webp .bmp. Stdlib only; PNGs are judged from the header, nothing is decoded.

A picture that is already in the repository when the guard is added goes on the baseline (--write-baseline): its path and the sha256 of
its bytes, with a reason. A baseline entry waives exactly that file; if the file changes, or no longer has a problem, or is gone, the entry
is stale and the check fails until it is removed, so the baseline only ever shrinks.

Exit codes: 0 clean, 1 problems found, 2 the check could not run (not a git checkout, unreadable baseline).
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys

PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
FULL_COLOUR = (2, 6)
DEFAULT_MAX_BYTES = 300_000
DEFAULT_FULL_COLOUR_BYTES = 65_536
DEFAULT_REASON = "present when the picture-size guard was added; shrink it or record the decision"


def tracked(root):
    p = subprocess.run(["git", "-C", root, "ls-files", "-z"], capture_output=True)
    if p.returncode != 0:
        raise SystemExit("check_picture_size: %s is not a git checkout (%s)" % (root, p.stderr.decode(errors="replace").strip()))
    return [x.decode("utf-8", "surrogateescape") for x in p.stdout.split(b"\0") if x]


def png_colour_type(path):
    with open(path, "rb") as fh:
        head = fh.read(26)
    if len(head) < 26 or head[:8] != PNG_SIGNATURE:
        return None
    return head[25]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def problem(path, size, max_bytes, full_colour_bytes):
    """Why this picture fails, or None. `path` is a real file."""
    low = path.lower()
    if low.endswith(".bmp"):
        return "a BMP is uncompressed: save it as a PNG or WebP"
    if low.endswith(".png"):
        kind = png_colour_type(path)
        if kind is None:
            return "named .png but not a PNG file"
        if kind in FULL_COLOUR and size > full_colour_bytes:
            return "a full-colour PNG of %d bytes (over %d): write it as a 256-colour palette PNG" % (size, full_colour_bytes)
    if size > max_bytes:
        return "%d bytes (over %d)" % (size, max_bytes)
    return None


def find(root, max_bytes, full_colour_bytes):
    """[(relative path, size, sha256, why)] for every tracked picture that fails."""
    out = []
    for rel in sorted(tracked(root)):
        if not rel.lower().endswith(PICTURES):
            continue
        fp = os.path.join(root, rel)
        if not os.path.isfile(fp) or os.path.islink(fp):
            continue
        size = os.path.getsize(fp)
        why = problem(fp, size, max_bytes, full_colour_bytes)
        if why:
            out.append((rel.replace(os.sep, "/"), size, sha256(fp), why))
    return out


def load_baseline(path):
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        entries = data["entries"]
        return {e["path"]: e for e in entries}
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise SystemExit("check_picture_size: the baseline %s cannot be read: %s" % (path, e))


def check(root, baseline, max_bytes=DEFAULT_MAX_BYTES, full_colour_bytes=DEFAULT_FULL_COLOUR_BYTES):
    """The list of failure lines (empty when the repository is clean) and the number of waived pictures."""
    waived = load_baseline(baseline)
    bad = []
    seen = set()
    nwaived = 0
    for rel, size, digest, why in find(root, max_bytes, full_colour_bytes):
        entry = waived.get(rel)
        if entry and entry.get("sha256") == digest:
            seen.add(rel)
            nwaived += 1
            continue
        bad.append("%s: %s%s" % (rel, why, " (the baseline entry is for an older version of this file)" if entry else ""))
    for rel, entry in sorted(waived.items()):
        if not str(entry.get("reason", "")).strip():
            bad.append("%s: baseline entry has no reason" % rel)
        if rel in seen:
            continue
        if not any(b.startswith(rel + ":") for b in bad):
            bad.append("%s: stale baseline entry (the file is gone, has no problem now, or was never a problem): remove the entry" % rel)
    return bad, nwaived


def write_baseline(root, baseline, max_bytes, full_colour_bytes):
    old = load_baseline(baseline)
    entries = []
    for rel, size, digest, why in find(root, max_bytes, full_colour_bytes):
        keep = old.get(rel)
        reason = keep["reason"] if keep and keep.get("sha256") == digest and str(keep.get("reason", "")).strip() else DEFAULT_REASON
        entries.append({"path": rel, "sha256": digest, "bytes": size, "reason": reason})
    os.makedirs(os.path.dirname(os.path.abspath(baseline)), exist_ok=True)
    with open(baseline, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"version": 1, "entries": entries}, fh, indent=2)
        fh.write("\n")
    return len(entries)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=".", help="the git checkout to check")
    ap.add_argument("--baseline", default=".github/picture-size-baseline.json", help="baseline file, relative to --root unless absolute")
    ap.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    ap.add_argument("--full-colour-bytes", type=int, default=DEFAULT_FULL_COLOUR_BYTES)
    ap.add_argument("--write-baseline", action="store_true", help="write the baseline from the pictures that fail now (keeps reasons of unchanged entries)")
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    baseline = a.baseline if os.path.isabs(a.baseline) else os.path.join(root, a.baseline)
    if a.write_baseline:
        n = write_baseline(root, baseline, a.max_bytes, a.full_colour_bytes)
        print("check_picture_size: wrote %d baseline entr%s to %s" % (n, "y" if n == 1 else "ies", baseline))
        return 0
    bad, waived = check(root, baseline, a.max_bytes, a.full_colour_bytes)
    for line in bad:
        print("picture-size: " + line)
    print("picture-size: %d problem(s), %d picture(s) on the baseline" % (len(bad), waived))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

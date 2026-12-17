#!/usr/bin/env python3
"""Reconstruct the exact Phase30 A source inventory from a local FFmpeg Git clone."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

from build import HERE, LOCK, inventory

UPSTREAM = "140fd653aed8cad774f991ba083e2d01e86420c7"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg-git", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    a = parser.parse_args()
    root = HERE.parents[1]
    out = a.output.resolve()
    out.mkdir(parents=True)
    with subprocess.Popen(["git", "-C", str(a.ffmpeg_git), "archive", UPSTREAM], stdout=subprocess.PIPE) as git:
        subprocess.run(["tar", "-xf", "-", "-C", str(out)], stdin=git.stdout, check=True)
        if git.wait():
            raise SystemExit("无法读取固定 FFmpeg 上游提交")
    subprocess.run(["patch", "-p1", "-i", root / "phase28/source/ffmpeg.patch"], cwd=out, check=True)
    overlay = root / "phase30-consumer-handoff/ffmpeg-input/source/libavcodec"
    for name in ("ohdec.c", "ohcodec_diagnostic.h"):
        shutil.copyfile(overlay / name, out / "libavcodec" / name)
    rows = inventory(out)
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if len(rows) != LOCK["sourceFileCount"] or digest != LOCK["sourceInventorySHA256"]:
        raise SystemExit("重建后的 Phase30 A 固定源码摘要不匹配")
    print(f"{out}: {len(rows)} files, SHA-256 {digest}")


if __name__ == "__main__":
    main()

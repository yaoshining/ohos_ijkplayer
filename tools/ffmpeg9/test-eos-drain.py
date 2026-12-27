#!/usr/bin/env python3
"""Exact OHCodec EOS source regression against platform doubles, including red baseline."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PREVIOUS = "a119940d4899bedcbc0fe2307d573252e74caed1cb4e0e2cb997cfc30e20000a"
EXTRACT = HERE.parent / "ffmpeg8/phase30-close-recovery/tests/extract.py"
COMMON = [
    "static OHCodecDecRef *oh_decode_ref(",
    "static uint64_t oh_decode_generation(",
    "static void oh_decode_invalidate_outputs(",
    "static bool oh_decode_admit(",
    "static void oh_decode_end(",
    "static void oh_decode_report_error(",
    "static void oh_decode_on_need_input(",
    "static void oh_decode_on_output(",
    "static int oh_decode_send_pkt(",
    "static int oh_decode_cond_wait(",
]
TAIL = ["static int oh_decode_receive_frame(", "static void oh_decode_flush("]
NEW = ["static int oh_decode_wait_drain(", "static int oh_decode_receive_frame_inner("]


def extract(text, old):
    spec = importlib.util.spec_from_file_location("legacy_extractor", EXTRACT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    markers = COMMON + ([] if old else NEW) + TAIL
    chunks = []
    if not old:
        for key in ("OH_DRAIN_WAIT_SLICE_US", "OH_DRAIN_TOTAL_WAIT_US"):
            line = [line for line in text.splitlines() if line.startswith("#define " + key + " ")]
            assert len(line) == 1
            chunks.append(line[0])
    for marker in markers:
        start, end = module.find_body(text, marker)
        chunks.append(text[start:end])
    return "\n\n".join(chunks) + "\n"


def run(source):
    current = (source / "libavcodec/ohdec.c").read_text()
    old = current
    for edit in reversed(json.loads((HERE / "eos-drain-edits.json").read_text())):
        assert edit["path"] == "libavcodec/ohdec.c"
        assert old.count(edit["after"]) == 1, edit["note"]
        old = old.replace(edit["after"], edit["before"], 1)
    assert hashlib.sha256(old.encode()).hexdigest() == PREVIOUS, "red baseline differs from actual pre-fix candidate"
    print("exact baseline/result SHA256:", PREVIOUS, hashlib.sha256(current.encode()).hexdigest(), flush=True)
    with tempfile.TemporaryDirectory() as d:
        for previous, text, cases in [(True, old, ["old-repro"]),
                (False, current, ["drain", "delayed-input", "pre-eos-output", "timeout", "fault", "flush"])]:
            root = Path(d) / ("before" if previous else "after")
            root.mkdir()
            (root / "actual-ohdec.inc").write_text(extract(text, previous))
            exe = root / "smoke"
            subprocess.run(["clang", "-std=c11", "-g", "-fsanitize=address,undefined",
                            *(["-DOLD_SOURCE"] if previous else []), "-I", str(root),
                            str(HERE / "eos-drain-smoke.c"), "-pthread", "-o", str(exe)], check=True)
            for case in cases:
                subprocess.run([str(exe), case], check=True, timeout=15)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    run(p.parse_args().source.resolve())

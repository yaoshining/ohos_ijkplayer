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
SYNC = "4a4075dd60c1a59eca6f45104fa91ff4f630d21463f82b3a1a776459a960ec2c"
COOP = "d4324f9837343ca7d1253f0902a2afaa5dd814330db00b198d9f22476a3ffdd6"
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


def extract(text, old, cooperative=False, perf=False):
    spec = importlib.util.spec_from_file_location("legacy_extractor", EXTRACT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    progress = ["static int64_t oh_decode_wait_slice(", "static int oh_decode_wait_progress(", "static bool oh_decode_output_ready("]
    markers = COMMON + ([] if old else ((progress if cooperative else []) + NEW)) + TAIL
    chunks = []
    if perf:
        chunks.append(text[text.index('/* OHCodec perf v1:'):text.index('static void oh_decode_release(void *opaque')])
        markers.insert(markers.index('static int oh_decode_send_pkt('), 'static int oh_decode_output_frame(')
    if not old:
        for key in ("OH_DRAIN_WAIT_SLICE_US", "OH_DRAIN_TOTAL_WAIT_US") + (("OH_ASYNC_WAIT_US",) if cooperative else ()):
            line = [line for line in text.splitlines() if line.startswith("#define " + key + " ")]
            assert len(line) == 1
            chunks.append(line[0])
    for marker in markers:
        start, end = module.find_body(text, marker)
        chunks.append(text[start:end])
    return "\n\n".join(chunks) + "\n"


def run(source):
    decode = (source / "libavcodec/decode.c").read_text()
    # Pinned RECEIVE_FRAME wrapper propagates EAGAIN; only EOF latches end.
    assert "if (ret == AVERROR_EOF)\n        avci->draining_done = 1;\n\n    return ret;" in decode
    current = (source / "libavcodec/ohdec.c").read_text()
    coop = current
    for edit in reversed(json.loads((HERE / "perf-eof-edits.json").read_text())):
        assert edit['path'] == 'libavcodec/ohdec.c'
        assert coop.count(edit['after']) == 1, edit['note']
        coop = coop.replace(edit['after'], edit['before'], 1)
    assert hashlib.sha256(coop.encode()).hexdigest() == COOP, 'prior scoped source differs'
    sync = coop
    for edit in reversed(json.loads((HERE / "cooperative-receive-edits.json").read_text())):
        assert edit["path"] == "libavcodec/ohdec.c"
        assert sync.count(edit["after"]) == 1, edit["note"]
        sync = sync.replace(edit["after"], edit["before"], 1)
    assert hashlib.sha256(sync.encode()).hexdigest() == SYNC, "prior synchronous candidate differs"
    old = sync
    for edit in reversed(json.loads((HERE / "eos-drain-edits.json").read_text())):
        assert edit["path"] == "libavcodec/ohdec.c"
        assert old.count(edit["after"]) == 1, edit["note"]
        old = old.replace(edit["after"], edit["before"], 1)
    assert hashlib.sha256(old.encode()).hexdigest() == PREVIOUS, "red baseline differs from actual pre-fix candidate"
    print("exact baseline/result SHA256:", PREVIOUS, hashlib.sha256(current.encode()).hexdigest(), flush=True)
    with tempfile.TemporaryDirectory() as d:
        for previous, cooperative, perf, text, cases in [(True, False, False, old, ["old-repro"]),
                (False, False, False, sync, ["sync-backpressure-red", "sync-output-wake-red"]),
                (False, True, False, coop, ["legacy-eof-backpressure-red"]),
                (False, True, True, current, ["drain", "delayed-input", "pre-eos-output", "timeout", "fault", "flush", "async-backpressure", "async-timeout", "async-feed-timeout", "async-retry-status", "async-flush", "output-wake", "eof-only-backpressure", "eof-only-timeout", "eof-only-ordinary", "perf-observation", "perf-fragment"])]:
            root = Path(d) / ("before" if previous else "after" if perf else "coop" if cooperative else "sync")
            root.mkdir()
            (root / "actual-ohdec.inc").write_text(extract(text, previous, cooperative, perf))
            if perf:
                (root / "perf-type.inc").write_text(text[text.index("#define OH_PERF_FIELDS"):text.index("typedef struct OHCodecDecContext")])
            exe = root / "smoke"
            subprocess.run(["clang", "-std=c11", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined",
                            *(["-DOLD_SOURCE"] if previous else []), *(["-DSCHED_SOURCE"] if cooperative else []), *(["-DPERF_SOURCE"] if perf else []), "-I", str(root),
                            str(HERE / "eos-drain-smoke.c"), "-pthread", "-o", str(exe)], check=True)
            for case in cases:
                subprocess.run([str(exe), case], check=True, timeout=15)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    run(p.parse_args().source.resolve())

"""Test migrated FFmpeg 9.1 exact lifecycle bodies using archived platform doubles."""
import argparse
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
LEGACY = HERE.parent / "ffmpeg8/phase30-close-recovery"
TEST = LEGACY / "tests"


def get_definition(text, marker):
    spec = importlib.util.spec_from_file_location("legacy_extract", TEST / "extract.py")
    extractor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extractor)
    start, end = extractor.find_body(text, marker)
    return text[start:end]


def run(work, root):
    unit = root / "libavcodec/ohdec.c"
    work.mkdir()
    out = work / "slices"
    env = dict(os.environ, PHASE28_FFMPEG_ROOT=str(root))
    subprocess.run([sys.executable, "-B", str(TEST / "extract.py"), "--source", "phase28",
                    "--kind", "ffmpeg", "--out", str(out)], env=env, check=True)

    code = unit.read_text()
    binding = json.loads((out / "source-binding.json").read_text())
    if binding["sources"][0]["sha256"] != hashlib.sha256(unit.read_bytes()).hexdigest():
        raise ValueError("migrated source binding mismatch")
    print("migrated ohdec.c SHA256:", binding["sources"][0]["sha256"], flush=True)
    harness = (TEST / "harness.c").read_text()
    harness = harness.replace("#include <stdint.h>", "#include <stdint.h>\n#include <stddef.h>")
    harness = harness.replace("    bool eof_sent;", "    bool input_eof;\n    bool eof_sent;\n    int drain_error;\n    int64_t drain_remaining_us;\n    int async_receive, retry_pending;\n    int64_t feed_remaining_us;\n    bool drain_error_reported;\n    uint64_t wait_calls, wait_total_us, wait_max_us;\n    uint64_t retry_input, retry_output, output_wakes;")
    # Use the exact ref layout and reservation helpers, including the registry.
    start = "typedef struct OHCodecDecRef"
    end = "typedef struct OHCodecDecContext"
    window_doubles = """
struct test_window { uint64_t id; int refs; };
static struct test_window old_window = {17}, alias_window = {17}, new_window = {18};
static int OH_NativeWindow_GetSurfaceId(void *w, uint64_t *id) {
    *id = ((struct test_window *)w)->id; return 0;
}
static int OH_NativeWindow_NativeObjectReference(void *w) {
    ((struct test_window *)w)->refs++; return 0;
}
static int OH_NativeWindow_NativeObjectUnreference(void *w) {
    ((struct test_window *)w)->refs--; return 0;
}
#define AV_MUTEX_INITIALIZER { PTHREAD_MUTEX_INITIALIZER }
"""
    left = harness.index("static int OH_NativeWindow_GetSurfaceId")
    right = harness.index("#ifdef MP_OHCODEC_DIAGNOSTIC", left)
    harness = harness[:left] + harness[right:]
    harness = (harness[:harness.index(start)] + window_doubles +
               code[code.index(start):code.index(end)] + harness[harness.index(end):])
    harness = harness.replace("static int stop_result", "static void (*on_injected_error)(void);\nstatic int stop_result")
    for api in ("stop", "destroy"):
        harness = harness.replace(f"return {api}_result;",
                                  f"if ({api}_result && on_injected_error) on_injected_error(); return {api}_result;")
    helper = "static OH_AVErrCode OH_VideoDecoder_RenderOutputBuffer"
    harness = harness.replace(helper, "static OH_AVCodec *last_render_dec;\n"
                              "static uint32_t last_render_index;\n" + helper)
    harness = harness.replace("ev(EV_RENDER_BEGIN);", "last_render_dec = dec; last_render_index = index; ev(EV_RENDER_BEGIN);")
    harness = harness.replace("if (oh_decode_create(e->s, &e->avctx) < 0)\n"
                              "        return -1;",
                              "int create_rc = oh_decode_create(e->s, &e->avctx);\n"
                              "    if (create_rc < 0) return create_rc;")
    # Replace obsolete expectations. Keep the six other lifecycle cases.
    harness = harness[:harness.index("static int mode_consumer_handoff")] + (LEGACY / "recovery-case.c").read_text() + harness[harness.index("int main("):]
    harness = harness.replace('if (!strcmp(argv[1], "consumer-handoff")) return mode_consumer_handoff();', '')
    for kind in ("stop", "destroy"):
        harness = harness.replace("return mode_" + kind + "_fail();",
                                  f"return test_recovery({int(kind == 'destroy')}, 0);")
    # Use the real helper, wrapping only its actual libc calls for injection/counting.
    header = (unit.parent / "pthread_internal.h").read_text()
    definitions = header[header.index("#define THREAD_SENTINEL"):header.index("#endif // AVCODEC_PTHREAD_INTERNAL_H")]
    pthread = (unit.parent / "pthread.c").read_text()
    free = get_definition(pthread, "av_cold void ff_pthread_free(")
    init = get_definition(pthread, "av_cold int ff_pthread_init(")
    offset_start = code.index("#define OFFSET(x)")
    code_offsets = code[offset_start:code.index("struct AVOHCodecBuffer", offset_start)]
    adapters = """
static int inject_at = -1, init_call;
static int tracked_mutex_init(pthread_mutex_t *m, const pthread_mutexattr_t *a) {
    if (init_call++ == inject_at) return EAGAIN;
    return pthread_mutex_init(m, a);
}
static int tracked_cond_init(pthread_cond_t *c, const pthread_condattr_t *a) {
    if (init_call++ == inject_at) return EAGAIN;
    return pthread_cond_init(c, a);
}
static int tracked_mutex_destroy(pthread_mutex_t *m) {
    mutex_destroy_calls++;
    return pthread_mutex_destroy(m);
}
static int tracked_cond_destroy(pthread_cond_t *c) {
    cond_destroy_calls++;
    return pthread_cond_destroy(c);
}
#define pthread_mutex_init tracked_mutex_init
#define pthread_cond_init tracked_cond_init
#define pthread_mutex_destroy tracked_mutex_destroy
#define pthread_cond_destroy tracked_cond_destroy
"""
    restore = """
#undef pthread_mutex_init
#undef pthread_cond_init
#undef pthread_mutex_destroy
#undef pthread_cond_destroy
"""
    harness = harness.replace("    bool locks_initialized;", "    bool locks_initialized;\n    unsigned mutex_cond_cnt;")
    # Bind exact aggregate helper types/body for the migrated callback/token
    # functions. Existing lifecycle tests leave the new option disabled.
    # The exact ref-to-context slice above already includes OHCodecPerf.
    harness = harness.replace("    int async_receive, retry_pending;", "    int async_receive, retry_pending;\n    int async_eof, perf_observation;\n    OHCodecPerf perf;")
    harness = harness.replace("static void av_fifo_reset2(", "static size_t av_fifo_can_read(AVFifo *f) { return f ? f->count : 0; }\nstatic void av_fifo_reset2(")
    perf_helpers = code[code.index("/* OHCodec perf v1:"):code.index("static void oh_decode_release(void *opaque")]

    marker = '#include "actual-ohdec.inc"'
    assert harness.count(marker) == 1
    harness = harness.replace(marker, definitions + code_offsets + adapters + free + "\n" + init + restore + perf_helpers + marker)
    old_setup = """    ff_mutex_init(&e->s->input_mutex, NULL);
    ff_cond_init(&e->s->input_cond, NULL);
    ff_mutex_init(&e->s->output_mutex, NULL);
    ff_cond_init(&e->s->output_cond, NULL);"""
    assert harness.count(old_setup) == 1
    harness = harness.replace(old_setup, "    if (ff_pthread_init(e->s, mutex_cond_offsets) < 0) return -1;")
    code_test = """
static int mode_perf_token_counts(void) {
    struct env e;
    if (env_start(&e, true) < 0) return 1;
    e.s->perf_observation = 1;
    oh_perf_reset(e.s, oh_decode_generation(e.s));
    if (av_ohcodec_release_buffer(e.token, 1) || av_ohcodec_release_buffer(e.token, 1) != AVERROR(EALREADY))
        return 1;
    if (atomic_load(&e.s->perf.render_ok) != 1 || atomic_load(&e.s->perf.free_ok) || atomic_load(&e.s->perf.release_errors))
        return 1;
    oh_decode_close(&e.avctx);
    env_release_token(&e);
    if (env_start(&e, true) < 0) return 1;
    e.s->perf_observation = 1;
    oh_perf_reset(e.s, oh_decode_generation(e.s));
    oh_decode_flush(&e.avctx);
    if (av_ohcodec_release_buffer(e.token, 1) != AVERROR(ESTALE))
        return 1;
    if (atomic_load(&e.s->perf.render_ok) || atomic_load(&e.s->perf.free_ok) || atomic_load(&e.s->perf.release_errors))
        return 1;
    oh_decode_close(&e.avctx);
    env_release_token(&e);
    puts("PASS exact token aggregate counts once and rejects retired token without stale instrumentation");
    return 0;
}

static int mode_partial_pthread_init(void) {
    for (int n = 0; n <= 4; n++) {
        OHCodecDecContext context = {0};
        inject_at = n;
        init_call = 0;
        mutex_destroy_calls = cond_destroy_calls = 0;
        int r = ff_pthread_init(&context, mutex_cond_offsets);
        if ((n < 4 ? r != AVERROR(EAGAIN) : r != 0) || context.mutex_cond_cnt != (unsigned)n)
            return 1;
        context.locks_initialized = r == 0;
        AVCodecContext avctx = {.priv_data = &context};
        if (oh_decode_close(&avctx)) return 1;
        if (context.mutex_cond_cnt || mutex_destroy_calls != (n < 2 ? n : 2)
            || cond_destroy_calls != (n < 2 ? 0 : n - 2))
            return 1;
        if (oh_decode_close(&avctx)) return 1;
        if (mutex_destroy_calls != (n < 2 ? n : 2)
            || cond_destroy_calls != (n < 2 ? 0 : n - 2))
            return 1;
    }
    puts("partial pthread initialization and duplicate free passed (5 cases)");
    return 0;
}
"""
    harness = harness.replace("int main(", code_test + "\nint main(")
    harness = harness.replace("    if (argc != 2) return 64;", '    if (argc != 2) return 64;\n    if (!strcmp(argv[1], "partial-pthread-init")) return mode_partial_pthread_init();\n    if (!strcmp(argv[1], "perf-token-counts")) return mode_perf_token_counts();')
    c = work / "test.c"
    c.write_text(harness)
    exe = work / "test"
    subprocess.run(["clang", "-std=c11", "-g", "-fsanitize=address,undefined", "-DPHASE28",
                    "-I", str(out), str(c), "-pthread", "-o", str(exe)], check=True)
    for case in ("perf-token-counts", "partial-pthread-init", "stop-fail", "destroy-fail", "token-close-race", "callback-inflight-close",
                 "callback-after-close", "duplicate-close", "prepare-fail", "close-held-frame"):
        subprocess.run([str(exe), case], check=True, timeout=15,
                       env=dict(os.environ, ASAN_OPTIONS="detect_leaks=0",
                                UBSAN_OPTIONS="halt_on_error=1"))

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp) / "candidate", args.source.resolve())

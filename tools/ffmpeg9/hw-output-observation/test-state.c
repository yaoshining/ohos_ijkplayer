#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include "hw-output-state.h"

#define COMMON (MP_HW_OUTPUT_NONEMPTY_SINGLE | MP_HW_OUTPUT_RENDERED | MP_HW_OUTPUT_SUBMITTED)
#define HW (COMMON | MP_HW_OUTPUT_OHCODEC_ACQUIRED)
#define SW (COMMON | MP_HW_OUTPUT_SOFTWARE_UPLOADED)
static unsigned state(const struct mp_hw_output_state *s) { return mp_hw_output_snapshot(s).state; }

static void test_identity_and_evidence(void)
{
    struct mp_hw_output_state s = {0};
    assert(state(&s) == MP_HW_OUTPUT_UNKNOWN);
    assert(!mp_hw_output_bind(&s, 0, 1, 1, true));
    assert(!mp_hw_output_bind(&s, 11, 1, 0, true));
    assert(mp_hw_output_bind(&s, 11, 0, 1, true));
    assert(state(&s) == MP_HW_OUTPUT_UNKNOWN);
    assert(!mp_hw_output_admit(&s, 11, 0).admission_serial);
    assert(mp_hw_output_bind(&s, 11, 2, 1, true));
    assert(state(&s) == MP_HW_OUTPUT_PENDING);
    uint64_t epoch = s.observation_epoch;
    assert(mp_hw_output_bind(&s, 11, 2, 1, true));
    assert(s.observation_epoch == epoch);
    assert(!mp_hw_output_admit(&s, 12, 2).admission_serial);
    assert(!mp_hw_output_admit(&s, 11, 1).admission_serial);
    assert(!mp_hw_output_admit(&s, 11, 0).admission_serial);
    struct mp_hw_output_token t = mp_hw_output_admit(&s, 11, 2);
    assert(t.admission_serial && t.observation_epoch == epoch);
    // Map/acquire, missing submit, missing render, empty/mixed, unknown mode,
    // or conflicting HW+SW must never claim actual successful output.
    const unsigned negatives[] = {
        0, MP_HW_OUTPUT_OHCODEC_ACQUIRED, HW & ~MP_HW_OUTPUT_SUBMITTED,
        HW & ~MP_HW_OUTPUT_RENDERED, HW & ~MP_HW_OUTPUT_NONEMPTY_SINGLE,
        COMMON, HW | MP_HW_OUTPUT_SOFTWARE_UPLOADED, HW | (1u << 15),
        SW & ~MP_HW_OUTPUT_SUBMITTED,
    };
    for (unsigned i=0; i<sizeof(negatives)/sizeof(negatives[0]); ++i) {
        assert(!mp_hw_output_commit(&s, t, negatives[i]));
        assert(state(&s) == MP_HW_OUTPUT_PENDING && !s.submit_serial);
    }
    assert(mp_hw_output_commit(&s, t, HW));
    assert(state(&s) == MP_HW_OUTPUT_HARDWARE && s.submit_serial == 1);
    assert(!mp_hw_output_commit(&s, t, HW)); // repeated cached redraw/duplicate
    assert(!mp_hw_output_unclassified(&s, t)); // same frame cannot erase proof
    assert(state(&s) == MP_HW_OUTPUT_HARDWARE);
    struct mp_hw_output_token old = mp_hw_output_admit(&s, 11, 2);
    struct mp_hw_output_token newest = mp_hw_output_admit(&s, 11, 2);
    assert(mp_hw_output_commit(&s, newest, SW));
    assert(state(&s) == MP_HW_OUTPUT_SOFTWARE && s.submit_serial == 2);
    assert(!mp_hw_output_commit(&s, old, HW)); // late output cannot supersede
    assert(!mp_hw_output_unclassified(&s, old));
    struct mp_hw_output_token unknown = mp_hw_output_admit(&s, 11, 2);
    assert(mp_hw_output_unclassified(&s, unknown));
    assert(state(&s) == MP_HW_OUTPUT_PENDING && s.submit_serial == 2);
    assert(!mp_hw_output_commit(&s, unknown, HW));
    struct mp_hw_output_token good = mp_hw_output_admit(&s, 11, 2);
    struct mp_hw_output_token wrong = good; wrong.surface_generation++;
    assert(!mp_hw_output_commit(&s, wrong, HW));
    wrong = good; wrong.session_id++; assert(!mp_hw_output_commit(&s, wrong, HW));
    wrong = good; wrong.load_generation++; assert(!mp_hw_output_commit(&s, wrong, HW));
    wrong = good; wrong.observation_epoch++; assert(!mp_hw_output_commit(&s, wrong, HW));
    wrong = good; wrong.admission_serial = UINT64_MAX;
    assert(!mp_hw_output_commit(&s, wrong, HW));
    assert(mp_hw_output_commit(&s, good, HW));
    struct mp_hw_output_snapshot snapshot = mp_hw_output_snapshot(&s);
    assert(snapshot.size == 56 && snapshot.abi_version == 0x10000 &&
           snapshot.session_id == 11 && snapshot.load_generation == 2 &&
           snapshot.surface_generation == 1 && snapshot.reserved == 0 &&
           snapshot.state == MP_HW_OUTPUT_HARDWARE && snapshot.submit_serial == 3);
}
static void test_invalidation(void)
{
    struct mp_hw_output_state s = {0};
    assert(mp_hw_output_bind(&s, 11, 2, 3, true));
    struct mp_hw_output_token old = mp_hw_output_admit(&s, 11, 2);
    assert(mp_hw_output_commit(&s, old, HW));
    struct mp_hw_output_token delayed = mp_hw_output_admit(&s, 11, 2);
    assert(mp_hw_output_invalidate(&s)); // same-load seek/reconfig/fault
    assert(state(&s) == MP_HW_OUTPUT_PENDING);
    assert(!mp_hw_output_commit(&s, delayed, HW));
    assert(!mp_hw_output_unclassified(&s, delayed));
    struct mp_hw_output_token seeked = mp_hw_output_admit(&s, 11, 2);
    assert(mp_hw_output_commit(&s, seeked, HW));
    assert(mp_hw_output_bind(&s, 11, 3, 3, true)); // new load same Surface
    assert(!mp_hw_output_commit(&s, seeked, HW));
    assert(!mp_hw_output_admit(&s, 11, 2).admission_serial);
    assert(!mp_hw_output_bind(&s, 11, 2, 3, true));
    assert(!mp_hw_output_bind(&s, 12, 3, 3, true));
    struct mp_hw_output_token before_detach = mp_hw_output_admit(&s, 11, 3);
    assert(mp_hw_output_bind(&s, 11, 3, 3, false)); // close exact current generation
    uint64_t detached_epoch=s.observation_epoch;
    assert(mp_hw_output_bind(&s, 11, 3, 3, false)); // idempotent detach
    assert(s.observation_epoch==detached_epoch);
    assert(!mp_hw_output_bind(&s, 11, 3, 3, true)); // no same-generation reattach
    assert(mp_hw_output_bind(&s, 11, 3, 4, false));
    assert(state(&s) == MP_HW_OUTPUT_UNKNOWN);
    assert(!mp_hw_output_commit(&s, before_detach, HW));
    assert(!mp_hw_output_admit(&s, 11, 3).admission_serial);
    assert(!mp_hw_output_bind(&s, 11, 3, 3, true)); // stale attach
    assert(!mp_hw_output_bind(&s, 11, 3, 4, true)); // stale same generation
    assert(mp_hw_output_bind(&s, 11, 3, 5, true));
    assert(state(&s) == MP_HW_OUTPUT_PENDING);
    assert(!mp_hw_output_commit(&s, before_detach, HW));
    struct mp_hw_output_token attached = mp_hw_output_admit(&s, 11, 3);
    assert(mp_hw_output_commit(&s, attached, HW));
    mp_hw_output_close(&s);
    assert(state(&s) == MP_HW_OUTPUT_UNKNOWN);
    assert(!mp_hw_output_bind(&s, 11, 3, 6, true));
    assert(!mp_hw_output_commit(&s, attached, HW));
    assert(!mp_hw_output_invalidate(&s));
}
static void test_saturation(void)
{
    struct mp_hw_output_state s = {0};
    assert(mp_hw_output_bind(&s, 1, 1, 1, true));
    s.observation_epoch = UINT64_MAX;
    assert(!mp_hw_output_invalidate(&s) && state(&s) == MP_HW_OUTPUT_UNKNOWN);
    s = (struct mp_hw_output_state){0};
    assert(mp_hw_output_bind(&s, 1, 1, 1, true));
    s.next_admission = UINT64_MAX;
    assert(!mp_hw_output_admit(&s, 1, 1).admission_serial &&
           state(&s) == MP_HW_OUTPUT_UNKNOWN);
    s = (struct mp_hw_output_state){0};
    assert(mp_hw_output_bind(&s, 1, 1, 1, true));
    struct mp_hw_output_token t = mp_hw_output_admit(&s, 1, 1);
    s.submit_serial = UINT64_MAX;
    assert(!mp_hw_output_commit(&s, t, HW) && state(&s) == MP_HW_OUTPUT_UNKNOWN);
}
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t cond = PTHREAD_COND_INITIALIZER;
static struct mp_hw_output_state shared;
static int phase;
static void *late_submit(void *unused)
{
    (void)unused;
    pthread_mutex_lock(&lock);
    struct mp_hw_output_token delayed = mp_hw_output_admit(&shared, 7, 9);
    phase = 1; pthread_cond_signal(&cond);
    while (phase != 2) pthread_cond_wait(&cond, &lock);
    assert(!mp_hw_output_commit(&shared, delayed, HW));
    assert(state(&shared) == MP_HW_OUTPUT_HARDWARE);
    pthread_mutex_unlock(&lock);
    return NULL;
}
static void test_threaded_late_submit(void)
{
    pthread_t thread;
    assert(mp_hw_output_bind(&shared, 7, 9, 1, true));
    assert(!pthread_create(&thread, NULL, late_submit, NULL));
    pthread_mutex_lock(&lock);
    while (phase != 1) pthread_cond_wait(&cond, &lock);
    assert(mp_hw_output_invalidate(&shared));
    struct mp_hw_output_token next = mp_hw_output_admit(&shared, 7, 9);
    assert(mp_hw_output_commit(&shared, next, HW));
    phase = 2; pthread_cond_signal(&cond);
    pthread_mutex_unlock(&lock);
    assert(!pthread_join(thread, NULL));
}
int main(void)
{
    test_identity_and_evidence();
    test_invalidation();
    test_saturation();
    test_threaded_late_submit();
    puts("hw-output-state: ABI, actual-evidence gates, stale tuple/seek/surface/close, cached redraw, software/unknown, saturation, serialized late submit PASS");
    return 0;
}

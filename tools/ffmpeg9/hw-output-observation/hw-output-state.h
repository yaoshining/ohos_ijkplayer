/* Internal source-port observation primitive. No exported symbols.
 * All operations, including snapshot copies and token admission/commit, must
 * be serialized by the same owner lock. The caller supplies real draw facts;
 * this state machine cannot infer GPU work from format/configuration.
 * An all-zero initialized state is valid. No pointers or media PTS escape.
 */
#ifndef MP_HW_OUTPUT_STATE_H
#define MP_HW_OUTPUT_STATE_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define MP_HW_OUTPUT_ABI_VERSION UINT32_C(0x00010000)
enum mp_hw_output_kind {
    MP_HW_OUTPUT_UNKNOWN = 0,
    MP_HW_OUTPUT_PENDING = 1,
    MP_HW_OUTPUT_HARDWARE = 2,
    MP_HW_OUTPUT_SOFTWARE = 3,
};
enum mp_hw_output_evidence {
    MP_HW_OUTPUT_NONEMPTY_SINGLE = 1u << 0,
    MP_HW_OUTPUT_RENDERED = 1u << 1,
    MP_HW_OUTPUT_SUBMITTED = 1u << 2,
    MP_HW_OUTPUT_OHCODEC_ACQUIRED = 1u << 3,
    MP_HW_OUTPUT_SOFTWARE_UPLOADED = 1u << 4,
};
/* Fixed-width POD. The ABI wrapper may expose this layout or a typed map.
 * submit_serial is a lifetime monotonic observation sequence, never FPS.
 */
struct mp_hw_output_snapshot {
    uint32_t size, abi_version;
    uint64_t session_id, load_generation, surface_generation;
    uint64_t observation_epoch, submit_serial;
    uint32_t state, reserved;
};
#if defined(__cplusplus)
static_assert(sizeof(struct mp_hw_output_snapshot) == 56, "hw output snapshot size");
static_assert(offsetof(struct mp_hw_output_snapshot, state) == 48, "hw output state offset");
#else
_Static_assert(sizeof(struct mp_hw_output_snapshot) == 56, "hw output snapshot size");
_Static_assert(offsetof(struct mp_hw_output_snapshot, state) == 48, "hw output state offset");
#endif
struct mp_hw_output_token {
    uint64_t session_id, load_generation, surface_generation;
    uint64_t observation_epoch, admission_serial;
};
struct mp_hw_output_state {
    uint64_t session_id, load_generation, surface_generation;
    uint64_t observation_epoch, submit_serial, next_admission, last_admission;
    enum mp_hw_output_kind state;
    bool attached, closed;
};
static inline enum mp_hw_output_kind mp_hw_output_pending(const struct mp_hw_output_state *s)
{
    return !s->closed && s->attached && s->session_id && s->load_generation &&
           s->surface_generation ? MP_HW_OUTPUT_PENDING : MP_HW_OUTPUT_UNKNOWN;
}
static inline void mp_hw_output_close(struct mp_hw_output_state *s)
{
    s->closed = true;
    s->attached = false;
    s->state = MP_HW_OUTPUT_UNKNOWN;
    s->last_admission = 0;
}
static inline bool mp_hw_output_invalidate(struct mp_hw_output_state *s)
{
    if (s->closed)
        return false;
    if (s->observation_epoch == UINT64_MAX) {
        mp_hw_output_close(s);
        return false;
    }
    ++s->observation_epoch;
    s->last_admission = 0;
    s->state = mp_hw_output_pending(s);
    return true;
}
/* Detach may close the current generation; attach always requires a NEW
 * generation after detach. Zero load is legal
 * only before the first nonzero load; cannot roll it back to accept stale work.
 * Binding must precede asynchronous load/detach work, and be idempotent for
 * an exact tuple. A failed/stale binding never changes a valid newer state.
 */
static inline bool mp_hw_output_bind(struct mp_hw_output_state *s,
                                    uint64_t session, uint64_t load,
                                    uint64_t surface, bool attached)
{
    if (s->closed || !session || !surface ||
        (s->session_id && session != s->session_id) ||
        load < s->load_generation || surface < s->surface_generation ||
        (s->surface_generation && surface == s->surface_generation &&
         attached && !s->attached))
        return false;
    if (session == s->session_id && load == s->load_generation &&
        surface == s->surface_generation && attached == s->attached)
        return true;
    s->session_id = session;
    s->load_generation = load;
    s->surface_generation = surface;
    s->attached = attached;
    return mp_hw_output_invalidate(s);
}
/* The caller may admit only a NEW source frame, not an old redraw/requeue.
 * Pass its real preserve-host tags, never stamp an old image with current tags.
 */
static inline struct mp_hw_output_token
mp_hw_output_admit(struct mp_hw_output_state *s, uint64_t frame_session,
                   uint64_t frame_load)
{
    struct mp_hw_output_token t = {0};
    if (mp_hw_output_pending(s) != MP_HW_OUTPUT_PENDING ||
        frame_session != s->session_id || frame_load != s->load_generation ||
        !s->observation_epoch)
        return t;
    if (s->next_admission == UINT64_MAX) {
        mp_hw_output_close(s);
        return t;
    }
    t.session_id = frame_session;
    t.load_generation = frame_load;
    t.surface_generation = s->surface_generation;
    t.observation_epoch = s->observation_epoch;
    t.admission_serial = ++s->next_admission;
    return t;
}
static inline bool mp_hw_output_token_current(const struct mp_hw_output_state *s,
                                             struct mp_hw_output_token t)
{
    return mp_hw_output_pending(s) == MP_HW_OUTPUT_PENDING &&
           t.session_id == s->session_id &&
           t.load_generation == s->load_generation &&
           t.surface_generation == s->surface_generation &&
           t.observation_epoch == s->observation_epoch &&
           t.admission_serial && t.admission_serial <= s->next_admission &&
           t.admission_serial > s->last_admission;
}
/* This may be called ONLY for a new actual submission, not for mere map,
 * frame queue, drop, failed render, or same-frame cached redraw. On new
 * unclassified actual output, clear old positive evidence without claiming
 * software output. Old epoch/older-frame operations never affect new state.
 */
static inline bool mp_hw_output_unclassified(struct mp_hw_output_state *s,
                                              struct mp_hw_output_token t)
{
    if (!mp_hw_output_token_current(s, t))
        return false;
    s->last_admission = t.admission_serial;
    s->state = MP_HW_OUTPUT_PENDING;
    return true;
}
/* The evidence must be obtained in the same renderer attempt: actual sole
 * source mix, actual OHCodec acquire OR actual software upload, valid render,
 * successful swapchain submit. Cached/mixed/ambiguous evidence cannot confirm.
 * The caller invokes invalidate for render/submit errors synchronously.
 */
static inline bool mp_hw_output_commit(struct mp_hw_output_state *s,
                                       struct mp_hw_output_token t,
                                       unsigned evidence)
{
    const unsigned common = MP_HW_OUTPUT_NONEMPTY_SINGLE |
                            MP_HW_OUTPUT_RENDERED | MP_HW_OUTPUT_SUBMITTED;
    if (!mp_hw_output_token_current(s, t))
        return false;
    enum mp_hw_output_kind kind;
    if (evidence == (common | MP_HW_OUTPUT_OHCODEC_ACQUIRED))
        kind = MP_HW_OUTPUT_HARDWARE;
    else if (evidence == (common | MP_HW_OUTPUT_SOFTWARE_UPLOADED))
        kind = MP_HW_OUTPUT_SOFTWARE;
    else
        return false;
    if (s->submit_serial == UINT64_MAX) {
        mp_hw_output_close(s);
        return false;
    }
    s->last_admission = t.admission_serial;
    ++s->submit_serial;
    s->state = kind;
    return true;
}
static inline struct mp_hw_output_snapshot
mp_hw_output_snapshot(const struct mp_hw_output_state *s)
{
    return (struct mp_hw_output_snapshot){
        .size = sizeof(struct mp_hw_output_snapshot),
        .abi_version = MP_HW_OUTPUT_ABI_VERSION,
        .session_id = s->session_id,
        .load_generation = s->load_generation,
        .surface_generation = s->surface_generation,
        .observation_epoch = s->observation_epoch,
        .submit_serial = s->submit_serial,
        .state = s->closed ? MP_HW_OUTPUT_UNKNOWN : s->state,
        .reserved = 0,
    };
}
#endif

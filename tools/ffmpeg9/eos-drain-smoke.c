/* Platform-double regression: compile exact migrated ohdec.c functions.
 * No device/HW decoding claim: callbacks, packets and native API are mocks.
 */
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <inttypes.h>

#define AVERROR(e) (-(e))
#define AVERROR_EOF (-541478725)
#define AVERROR_EXIT (-1414092869)
#define AVERROR_EXTERNAL (-101)
#define AV_NOPTS_VALUE INT64_MIN
#define AV_TIME_BASE_Q 1
#define AV_PKT_FLAG_KEY 1
#define AVCODEC_BUFFER_FLAGS_EOS 1
#define AVCODEC_BUFFER_FLAGS_SYNC_FRAME 2
#define AV_ERR_OK 0
#define AV_ERR_INVALID_VAL 8
#define AV_ERR_UNKNOWN 9
#define AV_ERR_NO_MEMORY 12
#define FFMIN(a,b) ((a)<(b)?(a):(b))
#ifdef PERF_SOURCE
#include <stdarg.h>
#define AV_LOG_INFO 1
#define AV_LOG_DEBUG 2
#define AV_LOG_WARNING 3
#define AV_LOG_ERROR 4
#define AV_FRAME_FLAG_DISCARD 4
static const char *av_err2str(int err) { (void)err;return "mock codec error"; }
static unsigned perf_reports;
static char last_perf[4096];
static void av_log(void *ctx,int level,const char *fmt,...) {
    (void)ctx;(void)level;
    if(strncmp(fmt,"OHCodec perf v1",15))return;
    va_list a;va_start(a,fmt);vsnprintf(last_perf,sizeof(last_perf),fmt,a);va_end(a);
    perf_reports++;
}
#else
#define av_log(...) ((void)0)
#endif
typedef pthread_mutex_t AVMutex;
typedef pthread_cond_t AVCond;
#define ff_mutex_lock pthread_mutex_lock
#define ff_mutex_unlock pthread_mutex_unlock
#define ff_cond_signal pthread_cond_signal
#define ff_cond_broadcast pthread_cond_broadcast
#define ff_cond_wait pthread_cond_wait
#define ff_cond_timedwait pthread_cond_timedwait

typedef int OH_AVErrCode;
typedef struct { int size, offset; int64_t pts; unsigned flags; } OH_AVCodecBufferAttr;
typedef struct { OH_AVCodecBufferAttr attr; uint8_t data[256]; } OH_AVBuffer;
typedef struct { OH_AVBuffer input[16]; } OH_AVCodec;
typedef struct { uint32_t index; OH_AVBuffer *buffer; uint64_t generation; } OHCodecDecQueueItem;
typedef struct { OHCodecDecQueueItem item[64]; unsigned head, count; } AVFifo;
static int av_fifo_read(AVFifo *fifo, OHCodecDecQueueItem *item, int count) {
    assert(count == 1); if (!fifo->count) return -1;
    *item = fifo->item[fifo->head++ % 64]; fifo->count--; return 0;
}
static int av_fifo_write(AVFifo *fifo, OHCodecDecQueueItem *item, int count) {
    assert(count == 1); if (fifo->count == 64) return -1;
    fifo->item[(fifo->head + fifo->count++) % 64] = *item; return 0;
}
static unsigned av_fifo_can_read(AVFifo *fifo) { return fifo->count; }
static void av_fifo_reset2(AVFifo *fifo) { fifo->head = fifo->count = 0; }
typedef struct { uint8_t *data; int size, flags; int64_t pts; } AVPacket;
typedef struct { int64_t pts; unsigned flags; } AVFrame;
static void av_frame_unref(AVFrame *frame) { memset(frame,0,sizeof(*frame)); }
typedef struct AVCodecContext AVCodecContext;
typedef struct { void *data; } AVBufferRef;
typedef struct OHCodecDecRef {
    pthread_mutex_t gate; pthread_cond_t gate_cond;
    bool gate_initialized, detached, paused;
    unsigned active;
    atomic_uint_fast64_t generation;
    AVCodecContext *attached;
} OHCodecDecRef;
#ifdef PERF_SOURCE
#include "perf-type.inc"
#endif
typedef struct OHCodecDecContext {
    OH_AVCodec *dec; AVBufferRef *dec_ref;
    AVMutex input_mutex, output_mutex;
    AVCond input_cond, output_cond;
    AVFifo *input_queue, *output_queue;
    AVPacket pkt;
    int hdr, dovi_ctx;
    int decode_status;
    bool input_eof, eof_sent, locks_initialized, queues_initialized;
    int drain_error; int64_t drain_remaining_us;
    int async_receive, retry_pending;
#ifdef PERF_SOURCE
    int async_eof, perf_observation;
    OHCodecPerf perf;
    bool got_stream_info, output_to_window;
#endif
    int64_t feed_remaining_us;
    bool drain_error_reported;
    uint64_t wait_calls, wait_total_us, wait_max_us;
    uint64_t retry_input, retry_output, output_wakes;
} OHCodecDecContext;
struct AVCodecContext { OHCodecDecContext *priv_data; int pkt_timebase; };
static atomic_int packet_fetches, normal_pushes, eos_pushes, zero_pushes, output_eos;
static atomic_int packet_cursor;
static atomic_bool platform_eos;
static int32_t mock_capacity=256;
static uint8_t packet_data[8] = {1,2,3,4,5,6,7,8};

static int ff_oh_err_to_ff_err(OH_AVErrCode err) { return err == AV_ERR_OK ? 0 : AVERROR(EINVAL); }
static int64_t p27_monotonic_us(void) {
    struct timespec t; assert(clock_gettime(CLOCK_MONOTONIC, &t) == 0);
    return (int64_t)t.tv_sec * 1000000 + t.tv_nsec / 1000;
}
static void sleep_ms(unsigned ms) {
    struct timespec t = {ms / 1000, (ms % 1000) * 1000000L};
    while (nanosleep(&t, &t) < 0) assert(errno == EINTR);
}
static void av_packet_unref(AVPacket *pkt) { memset(pkt,0,sizeof(*pkt)); }
static int64_t av_rescale_q(int64_t value, int a, int b) { (void)a; (void)b; return value; }
static void ff_oh_hdr_commit(void *hdr) { (void)hdr; }
static void ff_oh_hdr_finish(void *hdr) { (void)hdr; }
static void ff_oh_hdr_reset(void *hdr) { (void)hdr; }
static void ff_dovi_ctx_flush(void *ctx) { (void)ctx; }
static void oh_decode_clear_dovi(OHCodecDecContext *s) { (void)s; }
static int ff_oh_hdr_prepare(void *hdr, AVCodecContext *a, const uint8_t *d, int n, int64_t pts, uint64_t gen) {
    (void)hdr;(void)a;(void)d;(void)n;(void)pts;(void)gen;return 0;
}
static int oh_decode_parse_dovi(AVCodecContext *a, const AVPacket *pkt) { (void)a;(void)pkt;return 0; }
static int ff_decode_get_packet(AVCodecContext *a, AVPacket *pkt) {
    (void)a; atomic_fetch_add(&packet_fetches,1);
    if (atomic_load(&packet_cursor)<0) return AVERROR(EAGAIN);
    if (atomic_fetch_add(&packet_cursor,1) == 0) {
        *pkt = (AVPacket){packet_data, sizeof(packet_data), AV_PKT_FLAG_KEY, 100}; return 0;
    }
    // Give the old test an addressable zero-length payload so the regression
    // isolates the illegal ordinary submission rather than memcpy(NULL,0).
    av_packet_unref(pkt); pkt->data=packet_data; return AVERROR_EOF;
}
static OH_AVErrCode OH_AVBuffer_SetBufferAttr(OH_AVBuffer *b, OH_AVCodecBufferAttr *a) { b->attr=*a;return 0; }
static uint8_t *OH_AVBuffer_GetAddr(OH_AVBuffer *b) { return b->data; }
static int32_t OH_AVBuffer_GetCapacity(OH_AVBuffer *b) { (void)b;return mock_capacity; }
static OH_AVErrCode OH_VideoDecoder_PushInputBuffer(OH_AVCodec *d, uint32_t index) {
    assert(index<16);
    OH_AVCodecBufferAttr a=d->input[index].attr;
    if (a.flags & AVCODEC_BUFFER_FLAGS_EOS) {
        assert(a.size==0);
        if (atomic_exchange(&platform_eos,true)) return AV_ERR_INVALID_VAL;
        atomic_fetch_add(&eos_pushes,1); return 0;
    }
    if (!a.size) { atomic_fetch_add(&zero_pushes,1); return AV_ERR_INVALID_VAL; }
    if (atomic_load(&platform_eos)) return AV_ERR_INVALID_VAL;
    atomic_fetch_add(&normal_pushes,1);return 0;
}
static OH_AVErrCode OH_VideoDecoder_Flush(OH_AVCodec *d) {
    (void)d;atomic_store(&platform_eos,false);atomic_store(&packet_cursor,0);return 0;
}
static OH_AVErrCode OH_VideoDecoder_Start(OH_AVCodec *d) { (void)d;return 0; }
#ifdef PERF_SOURCE
typedef int OH_AVFormat;
static int OH_AVBuffer_GetBufferAttr(OH_AVBuffer *b, OH_AVCodecBufferAttr *attr) { *attr=b->attr;return 0; }
static int OH_VideoDecoder_FreeOutputBuffer(OH_AVCodec *d, unsigned i) { (void)d;(void)i;atomic_fetch_add(&output_eos,1);return 0; }
static OH_AVFormat *OH_VideoDecoder_GetOutputDescription(OH_AVCodec *d) { (void)d;static OH_AVFormat format;return &format; }
static void OH_AVFormat_Destroy(OH_AVFormat *f) { (void)f; }
static int oh_decode_apply_stream_changed(OHCodecDecContext *s,AVCodecContext *a,OH_AVFormat *f) { (void)a;(void)f;s->got_stream_info=true;return 0; }
static int oh_decode_wrap_hw_buffer(AVCodecContext *a,AVFrame *frame,OHCodecDecQueueItem *o,const OH_AVCodecBufferAttr *attr) {
    (void)a;(void)o;frame->pts=attr->pts;frame->flags=attr->flags & AV_FRAME_FLAG_DISCARD;return 0;
}
static int oh_decode_wrap_sw_buffer(AVCodecContext *a,AVFrame *frame,OHCodecDecQueueItem *o,const OH_AVCodecBufferAttr *attr) { return oh_decode_wrap_hw_buffer(a,frame,o,attr); }
static int ff_oh_hdr_attach(void *h,AVCodecContext *a,AVFrame *f,uint64_t gen,int64_t pts) { (void)h;(void)a;(void)f;(void)gen;(void)pts;return 0; }
#else
static int oh_decode_output_frame(AVCodecContext *a, AVFrame *frame, OHCodecDecQueueItem *output) {
    (void)a;
    if (output->buffer->attr.flags & AVCODEC_BUFFER_FLAGS_EOS) {
        atomic_fetch_add(&output_eos,1);return AVERROR_EOF;
    }
    frame->pts=output->buffer->attr.pts;return 0;
}
#endif
#include "actual-ohdec.inc"

struct fixture {
    OH_AVCodec dec; OHCodecDecContext ctx; OHCodecDecRef ref; AVCodecContext av;
    AVBufferRef buffer; AVFifo input, output; OH_AVBuffer frames[16];
};
static void setup(struct fixture *f) {
    memset(f,0,sizeof(*f));
    f->buffer.data=&f->ref; f->ctx.dec_ref=&f->buffer;
    f->ctx.dec=&f->dec; f->ctx.input_queue=&f->input; f->ctx.output_queue=&f->output;
    f->ctx.locks_initialized=f->ctx.queues_initialized=true;
#ifdef PERF_SOURCE
    f->ctx.got_stream_info=f->ctx.output_to_window=true;
#endif
    f->av.priv_data=&f->ctx;f->av.pkt_timebase=1;
    f->ref.attached=&f->av;f->ref.gate_initialized=true;
    atomic_init(&f->ref.generation,1);
    assert(!pthread_mutex_init(&f->ref.gate,NULL)); assert(!pthread_cond_init(&f->ref.gate_cond,NULL));
    assert(!pthread_mutex_init(&f->ctx.input_mutex,NULL));assert(!pthread_cond_init(&f->ctx.input_cond,NULL));
    assert(!pthread_mutex_init(&f->ctx.output_mutex,NULL));assert(!pthread_cond_init(&f->ctx.output_cond,NULL));
    atomic_store(&packet_fetches,0);atomic_store(&normal_pushes,0);atomic_store(&eos_pushes,0);
    atomic_store(&zero_pushes,0);atomic_store(&output_eos,0);atomic_store(&packet_cursor,0);atomic_store(&platform_eos,false);
}
static void teardown(struct fixture *f) {
    assert(f->ref.active==0);
    pthread_cond_destroy(&f->ctx.output_cond);pthread_mutex_destroy(&f->ctx.output_mutex);
    pthread_cond_destroy(&f->ctx.input_cond);pthread_mutex_destroy(&f->ctx.input_mutex);
    pthread_cond_destroy(&f->ref.gate_cond);pthread_mutex_destroy(&f->ref.gate);
}
static void inputs(struct fixture *f, unsigned n) {
    for(unsigned i=0;i<n;i++)oh_decode_on_need_input(&f->dec,i,&f->dec.input[i],&f->ref);
}
static void wait_eos(int count) {
    for (int i=0;i<1000&&atomic_load(&eos_pushes)<count;i++)sleep_ms(1);
    assert(atomic_load(&eos_pushes)==count);
}
struct async_case { struct fixture *f; bool delayed_input; int epoch; bool early_output; };
static void *frames(void *arg) {
    struct async_case *c=arg;struct fixture *f=c->f;
    if(c->early_output){
        // A full output pool may be what prevents the final input index.
        sleep_ms(130);f->frames[0].attr=(OH_AVCodecBufferAttr){.pts=10};
        oh_decode_on_output(&f->dec,0,&f->frames[0],&f->ref);
        sleep_ms(150);oh_decode_on_need_input(&f->dec,8,&f->dec.input[8],&f->ref);
    } else if(c->delayed_input){sleep_ms(180);oh_decode_on_need_input(&f->dec,8,&f->dec.input[8],&f->ref);}
    wait_eos(c->epoch);
    // More input callbacks including a potentially stale backlog after EOS.
    for(unsigned i=9;i<12;i++)oh_decode_on_need_input(&f->dec,i,&f->dec.input[i],&f->ref);
    sleep_ms(180);
    for(unsigned i=c->early_output?1:0;i<4;i++){
        f->frames[i].attr=(OH_AVCodecBufferAttr){.pts=(int64_t)i+10,.flags=i==3?AVCODEC_BUFFER_FLAGS_EOS:0};
        oh_decode_on_output(&f->dec,i,&f->frames[i],&f->ref);
        if(i<3)sleep_ms(130);
    }
    return NULL;
}
static void valid_epoch(struct fixture *f, bool delayed_input, int epoch, bool early_output) {
    inputs(f,(delayed_input||early_output)?1:4);
    pthread_t thread;struct async_case c={f,delayed_input,epoch,early_output};assert(!pthread_create(&thread,NULL,frames,&c));
    AVFrame frame;
    for(int i=0;i<3;i++){assert(oh_decode_receive_frame(&f->av,&frame)==0);assert(frame.pts==i+10);}
    assert(oh_decode_receive_frame(&f->av,&frame)==AVERROR_EOF);
    assert(!pthread_join(thread,NULL));
    assert(atomic_load(&normal_pushes)==epoch && atomic_load(&eos_pushes)==epoch);
    assert(atomic_load(&packet_fetches)==epoch*2 && atomic_load(&zero_pushes)==0 && atomic_load(&output_eos)==epoch);
#ifndef OLD_SOURCE
    OHCodecDecQueueItem item={15,&f->dec.input[15],atomic_load(&f->ref.generation)};
    assert(oh_decode_send_pkt(&f->av,&item)==AVERROR(EINVAL));
    assert(atomic_load(&zero_pushes)==0);
    assert(f->input.count==0);
#endif
}
static void *fault(void *arg) {
    struct fixture *f=arg;wait_eos(1);sleep_ms(180);oh_decode_report_error(&f->ctx,AV_ERR_INVALID_VAL);return NULL;
}
static void *flush(void *arg) {
    struct fixture *f=arg;wait_eos(1);sleep_ms(180);oh_decode_flush(&f->av);return NULL;
}
static void emit(struct fixture *f, unsigned i, unsigned flags) {
    f->frames[i].attr=(OH_AVCodecBufferAttr){.pts=10+i,.flags=flags};
    oh_decode_on_output(&f->dec,i,&f->frames[i],&f->ref);
}
static void *early_frame(void *arg) {
    struct fixture *f=arg;sleep_ms(20);emit(f,0,0);return NULL;
}
int main(int argc,char **argv) {
    assert(argc==2);struct fixture f;setup(&f);
    if(!strcmp(argv[1],"old-repro")){
        inputs(&f,4);
        // Deliberately withhold output >100ms, leaving an input callback queued.
        AVFrame frame;
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EINVAL));
        assert(atomic_load(&normal_pushes)==1&&atomic_load(&eos_pushes)==1&&atomic_load(&zero_pushes)==1);
        assert(atomic_load(&packet_fetches)>2);
        puts("OLD reproduced: post-EOS empty ordinary input pushed after 100ms");
    } else if(!strcmp(argv[1],"drain")){
        valid_epoch(&f,false,1,false);puts("PASS delayed 3 frames/EOS with accumulated input callbacks");
    } else if(!strcmp(argv[1],"delayed-input")){
        valid_epoch(&f,true,1,false);puts("PASS EOF input callback delay >100ms without EAGAIN");
    } else if(!strcmp(argv[1],"pre-eos-output")){
        valid_epoch(&f,true,1,true);puts("PASS output before final input callback can drain without EAGAIN");
    } else if(!strcmp(argv[1],"timeout")){
        inputs(&f,4);AVFrame frame;int64_t started=p27_monotonic_us();
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(ETIMEDOUT));
        int64_t elapsed=p27_monotonic_us()-started;
        assert(elapsed>=4900000 && elapsed<8000000);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(ETIMEDOUT));
        assert(atomic_load(&eos_pushes)==1&&atomic_load(&zero_pushes)==0);
        puts("PASS bounded total drain timeout is explicit error, never fake EOF/EAGAIN");
    } else if(!strcmp(argv[1],"fault")){
        inputs(&f,4);pthread_t t;assert(!pthread_create(&t,NULL,fault,&f));AVFrame frame;
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EINVAL));assert(!pthread_join(t,NULL));
        assert(atomic_load(&eos_pushes)==1&&atomic_load(&zero_pushes)==0);puts("PASS platform fault wakes drain");
    } else if(!strcmp(argv[1],"flush")){
        inputs(&f,4);pthread_t t;assert(!pthread_create(&t,NULL,flush,&f));AVFrame frame;
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR_EXIT);assert(!pthread_join(t,NULL));
        assert(!f.ctx.eof_sent&&!f.ctx.input_eof&&!f.ctx.drain_error&&f.ctx.drain_remaining_us==0);
        // Prior epoch submitted data + EOS but no output; reset counters for new epoch.
        atomic_store(&packet_fetches,0);atomic_store(&normal_pushes,0);atomic_store(&eos_pushes,0);
        valid_epoch(&f,false,1,false);puts("PASS flush cancels in-flight drain and restarts fresh epoch");
#if !defined(OLD_SOURCE) && !defined(SCHED_SOURCE)
    } else if(!strcmp(argv[1],"sync-backpressure-red")){
        // Same graph owns the first frame, so only the caller can release it
        // and cause further native callbacks. Blocking on receive deadlocks.
        inputs(&f,4);AVFrame frame;
        for(unsigned i=0;i<8;i++)emit(&f,i,0);
        for(unsigned i=0;i<8;i++)assert(oh_decode_receive_frame(&f.av,&frame)==0 && frame.pts==10+i);
        int64_t start=p27_monotonic_us();
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(ETIMEDOUT));
        assert(p27_monotonic_us()-start>=4900000);
        puts("RED prior synchronous drain starves same-thread release until timeout");
    } else if(!strcmp(argv[1],"sync-output-wake-red")){
        // Output arrives while waiting for a native input callback.
        pthread_t t; assert(!pthread_create(&t,NULL,early_frame,&f));
        AVFrame frame;
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN));
        assert(!pthread_join(t,NULL));
        assert(f.output.count==1);
        puts("RED prior ordinary input wait ignores ready output for 100ms");
#endif
#ifdef SCHED_SOURCE
    } else if(!strcmp(argv[1],"legacy-eof-backpressure-red")){
        // Exact scoped candidate normal path, no terminal-only handshake.
        inputs(&f,4);AVFrame frame;
        for(unsigned i=0;i<8;i++)emit(&f,i,0);
        for(unsigned i=0;i<8;i++)assert(oh_decode_receive_frame(&f.av,&frame)==0);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(ETIMEDOUT));
        puts("RED exact scoped single-layer synchronous EOF starves same-thread owner");
    } else if(!strcmp(argv[1],"output-wake")){
        pthread_t t;assert(!pthread_create(&t,NULL,early_frame,&f));AVFrame frame;
        assert(oh_decode_receive_frame(&f.av,&frame)==0 && frame.pts==10);
        assert(!pthread_join(t,NULL));
        assert(f.ctx.output_wakes==1 && f.ctx.wait_calls==1);
        assert(f.ctx.wait_max_us<95000);
        puts("PASS normal wait wakes on output while input queue remains empty");
    } else if(!strcmp(argv[1],"async-backpressure")
#ifdef PERF_SOURCE
              || !strcmp(argv[1],"eof-only-backpressure")
#endif
    ){
#ifdef PERF_SOURCE
        f.ctx.async_eof = !strcmp(argv[1],"eof-only-backpressure");
        f.ctx.async_receive = !f.ctx.async_eof;
#else
        f.ctx.async_receive=1;
#endif
        inputs(&f,4);AVFrame frame;
        for(unsigned i=0;i<8;i++)emit(&f,i,0);
        for(unsigned i=0;i<8;i++)assert(oh_decode_receive_frame(&f.av,&frame)==0 && frame.pts==10+i);
        // Emulate same-thread graph holding 8 frames, releasing a token only when the
        // decoder yields; native publishes the next frame exactly then.
        for(unsigned i=8;i<=240;i++){
            int64_t start=p27_monotonic_us();
            assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN));
            assert(f.ctx.retry_pending && p27_monotonic_us()-start<100000);
            unsigned slot=i%16;
            f.frames[slot].attr=(OH_AVCodecBufferAttr){.pts=10+i,.flags=i==240?AVCODEC_BUFFER_FLAGS_EOS:0};
            oh_decode_on_output(&f.dec,slot,&f.frames[slot],&f.ref);
            assert(oh_decode_receive_frame(&f.av,&frame)==(i==240?AVERROR_EOF:0));
            if(i<240)assert(frame.pts==10+i);
            assert(!f.ctx.retry_pending);
        }
        assert(atomic_load(&normal_pushes)==1&&atomic_load(&eos_pushes)==1&&atomic_load(&zero_pushes)==0);
        assert(atomic_load(&packet_fetches)==2 && atomic_load(&output_eos)==1);
        assert(f.ctx.retry_output==233 && f.ctx.retry_input==0);
        assert(f.ctx.wait_total_us<2000000 && f.ctx.wait_calls==233);
        puts("PASS cooperative receive yields to same-thread owner: all 240 frames and native EOS");
    } else if(!strcmp(argv[1],"async-retry-status")){
        f.ctx.async_receive=1;AVFrame frame;
        atomic_store(&packet_cursor,-1);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN) && !f.ctx.retry_pending);
        atomic_store(&packet_cursor,0);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN) && f.ctx.retry_pending);
        assert(f.ctx.pkt.size==sizeof(packet_data) && atomic_load(&normal_pushes)==0);
        inputs(&f,1);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN) && f.ctx.retry_pending && f.ctx.input_eof);
        assert(atomic_load(&normal_pushes)==1 && atomic_load(&eos_pushes)==0);
        inputs(&f,1);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN) && f.ctx.eof_sent);
        assert(atomic_load(&eos_pushes)==1 && atomic_load(&zero_pushes)==0);
        emit(&f,0,AVCODEC_BUFFER_FLAGS_EOS);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR_EOF && !f.ctx.retry_pending);
        puts("PASS demux EAGAIN versus hardware input/output retry; no repeated NULL/EOS");
    } else if(!strcmp(argv[1],"async-timeout")
#ifdef PERF_SOURCE
              || !strcmp(argv[1],"eof-only-timeout")
#endif
    ){
#ifdef PERF_SOURCE
        f.ctx.async_eof = !strcmp(argv[1],"eof-only-timeout");
        f.ctx.async_receive = !f.ctx.async_eof;
#else
        f.ctx.async_receive=1;
#endif
        inputs(&f,4);AVFrame frame;
        int64_t start=p27_monotonic_us();int ret;unsigned retries=0;
        while((ret=oh_decode_receive_frame(&f.av,&frame))==AVERROR(EAGAIN)){
            assert(f.ctx.retry_pending);retries++;
        }
        assert(ret==AVERROR(ETIMEDOUT));
        assert(p27_monotonic_us()-start>=4900000 && retries>100);
        assert(f.ctx.drain_remaining_us==0 && f.ctx.wait_total_us>=4900000);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(ETIMEDOUT) && !f.ctx.retry_pending);
        assert(atomic_load(&eos_pushes)==1 && atomic_load(&zero_pushes)==0);
        puts("PASS cooperative retries preserve 5-second active wait budget and explicit timeout");
    } else if(!strcmp(argv[1],"async-feed-timeout")){
        f.ctx.async_receive=1;AVFrame frame;
        int64_t start=p27_monotonic_us();int ret;unsigned retries=0;
        while((ret=oh_decode_receive_frame(&f.av,&frame))==AVERROR(EAGAIN)){
            assert(f.ctx.retry_pending);retries++;
        }
        assert(ret==AVERROR(ETIMEDOUT) && !f.ctx.retry_pending);
        assert(p27_monotonic_us()-start>=4900000 && retries>100);
        assert(f.ctx.feed_remaining_us==0 && !f.ctx.input_eof && !f.ctx.eof_sent);
        assert(f.ctx.pkt.size==sizeof(packet_data));
        assert(atomic_load(&packet_fetches)==1 && atomic_load(&normal_pushes)==0 && atomic_load(&eos_pushes)==0);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(ETIMEDOUT));
        puts("PASS retained ordinary packet hardware no-progress timeout, no false demux or EOS");
#ifdef PERF_SOURCE
    } else if(!strcmp(argv[1],"eof-only-ordinary")){
        f.ctx.async_eof=1;AVFrame frame;
        atomic_store(&packet_cursor,-1);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN) && !f.ctx.retry_pending);
        atomic_store(&packet_cursor,0);
        int64_t start=p27_monotonic_us();
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN) && !f.ctx.retry_pending);
        assert(p27_monotonic_us()-start>=90000 && f.ctx.pkt.size==sizeof(packet_data) && !f.ctx.input_eof);
        inputs(&f,1);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN) && f.ctx.input_eof && f.ctx.retry_pending);
        assert(!f.ctx.eof_sent && atomic_load(&eos_pushes)==0);
        inputs(&f,1);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN) && f.ctx.eof_sent && f.ctx.retry_pending);
        emit(&f,0,AVCODEC_BUFFER_FLAGS_EOS);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR_EOF);
        assert(atomic_load(&eos_pushes)==1 && atomic_load(&zero_pushes)==0);
        oh_decode_flush(&f.av);assert(f.ctx.async_eof==1 && !f.ctx.retry_pending && !f.ctx.eof_sent);
        puts("PASS terminal-only ordinary EAGAIN unchanged, delayed EOF input/output cooperates and cancels");
    } else if(!strcmp(argv[1],"perf-fragment")){
        f.ctx.perf_observation=1;f.ctx.async_receive=1;oh_perf_reset(&f.ctx,1);
        mock_capacity=4;inputs(&f,4);AVFrame frame;
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN));
        assert(atomic_load(&normal_pushes)==2 && atomic_load(&eos_pushes)==1);
        assert(atomic_load(&f.ctx.perf.packet_fetch)==1 && atomic_load(&f.ctx.perf.au_accepted)==1);
        assert(atomic_load(&f.ctx.perf.push_calls)==2 && atomic_load(&f.ctx.perf.push_ok)==2 && atomic_load(&f.ctx.perf.push_bytes)==8);
        emit(&f,0,AVCODEC_BUFFER_FLAGS_EOS);assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR_EOF);
        puts("PASS complete AU counter differs from successful native fragment pushes");
    } else if(!strcmp(argv[1],"perf-observation")){
        // Default off must emit nothing and must not initialize counters.
        oh_perf_reset(&f.ctx,1);oh_perf_report(&f.av,"off");
        assert(!f.ctx.perf.initialized && perf_reports==0 && oh_perf_begin(&f.ctx)<0);
        f.ctx.perf_observation=1;oh_perf_reset(&f.ctx,1);
        valid_epoch(&f,false,1,false);
#define N(name) atomic_load(&f.ctx.perf.name)
        assert(N(packet_fetch)==1 && N(au_accepted)==1 && N(push_calls)==1 && N(push_ok)==1 && N(push_bytes)==8);
        assert(N(eos_push)==1 && N(input_callbacks)==7 && N(input_enqueued)==4 && N(input_highwater)==4);
        assert(N(output_callbacks)==4 && N(output_enqueued)==4 && N(output_frames)==3 && N(output_eos)==1 && N(prepared)==3);
        assert(N(parse_calls)==1 && !N(parse_errors) && !N(prepare_errors) && !N(prepared_discard));
        assert(f.ctx.perf.pts_valid==3 && f.ctx.perf.pts_max-f.ctx.perf.pts_min==2 && !perf_reports);
        // Exact source helper emits only at 128 count, tracks marked-discard
        // and PTS anomalies without logging any individual PTS.
        for(unsigned i=0;i<123;i++)oh_perf_prepared(&f.av,12+i,false);
        oh_perf_prepared(&f.av,100,true);
        oh_perf_prepared(&f.av,AV_NOPTS_VALUE,false);
        assert(N(prepared)==128 && N(prepared_discard)==1 && f.ctx.perf.pts_equal==1 && f.ctx.perf.pts_backward==1);
        assert(perf_reports==1 && strstr(last_perf,"reason=checkpoint") && strstr(last_perf,"prepared=128"));
        oh_decode_flush(&f.av);
        assert(perf_reports==2 && strstr(last_perf,"reason=flush") && strstr(last_perf,"epoch=1"));
        assert(f.ctx.perf.epoch==2 && N(prepared)==0 && N(push_ok)==0 && f.ctx.perf.pts_valid==0);
#undef N
        puts("PASS opt-in exact aggregate callbacks/AU/prepared/EOS counters, 128 cadence and epoch reset");
#endif
    } else if(!strcmp(argv[1],"async-flush")){
        f.ctx.async_receive=1;inputs(&f,4);AVFrame frame;
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN) && f.ctx.retry_pending);
        oh_decode_flush(&f.av);
        assert(!f.ctx.retry_pending && !f.ctx.input_eof && !f.ctx.eof_sent && !f.ctx.drain_remaining_us);
        assert(!f.ctx.wait_calls && !f.ctx.retry_output && f.ctx.async_receive==1);
        inputs(&f,4);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR(EAGAIN));
        emit(&f,0,AVCODEC_BUFFER_FLAGS_EOS);
        assert(oh_decode_receive_frame(&f.av,&frame)==AVERROR_EOF);
        assert(atomic_load(&eos_pushes)==2 && atomic_load(&zero_pushes)==0);
        puts("PASS cooperative generation reset clears retries and restores fresh EOS");
#endif
    } else { assert(0); }
    teardown(&f);return 0;
}

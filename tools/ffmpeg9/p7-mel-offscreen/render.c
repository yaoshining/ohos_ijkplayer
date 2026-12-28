/* Offscreen libplacebo P7 semantic regression. Original synthetic arrays:
 * no media payload, hardware/OS/display or FPS claim. The same real renderer
 * built from exact locked producer sources receives a valid DV representation.
 */
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <libplacebo/log.h>
#include <libplacebo/vulkan.h>
#include <libplacebo/renderer.h>
#include <libplacebo/shaders/colorspace.h>

#define W 64
#define H 64
#define EW 32
#define EH 32
#define N (W*H*4)
#define REQUIRE(x) do { if (!(x)) { fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x); return false; } } while (0)
struct metrics {
    int el_acquired, el_released, reshape, fel;
    struct pl_hdr_metadata hdr;
    float pixels[N];
};
static bool acquire_el(pl_gpu gpu, struct pl_frame *frame)
{
    (void) gpu;
    struct metrics *m = frame->user_data;
    ++m->el_acquired;
    return true;
}
static void release_el(pl_gpu gpu, struct pl_frame *frame)
{
    (void) gpu;
    struct metrics *m = frame->user_data;
    ++m->el_released;
}
static void observe(void *priv, const struct pl_render_info *info)
{
    struct metrics *m = priv;
    if (info->stage != PL_RENDER_STAGE_FRAME || !info->pass || !info->pass->shader)
        return;
    for (int i=0; i<info->pass->shader->num_steps; ++i) {
        const char *step = info->pass->shader->steps[i];
        if (!step) continue;
        if (!strcmp(step, "vidall-dovi-reshape")) ++m->reshape;
        if (!strcmp(step, "vidall-dovi-fel-nlq")) ++m->fel;
    }
}
static struct pl_dovi_metadata dovi(bool fel)
{
    // Identity polynomial reshaping across full normalized 10-bit code range.
    // Use inverse of renderer's documented LMS-to-RGB matrix so positive
    // residual remains measurable without arbitrary saturated output.
    pl_matrix3x3 rgb_to_lms = {{
        { 3.06441879f, -2.16597676f,  0.10155818f},
        {-0.65612108f,  1.78554118f, -0.12943749f},
        { 0.01736321f, -0.04725154f,  1.03004253f},
    }};
    pl_matrix3x3_invert(&rgb_to_lms);
    struct pl_dovi_metadata d = {
        .linear = rgb_to_lms,
        .nonlinear = pl_matrix3x3_identity,
        .nlq_active = fel,
    };
    for (int i=0; i<3; ++i) {
        d.comp[i].num_pivots=2;
        d.comp[i].pivots[0]=0.0f;
        d.comp[i].pivots[1]=1023.0f/1024.0f;
        d.comp[i].method[0]=0;
        d.comp[i].poly_coeffs[0][1]=1.0f;
        d.nlq[i] = (struct pl_dovi_nlq_data){
            .offset=512.0f, .deadzone_slope=0.0005f,
            .deadzone_threshold=0.001f, .hdr_in_max=0.08f,
        };
    }
    return d;
}
static bool render_case(pl_log log, pl_gpu gpu, pl_tex bl, pl_tex el,
                        pl_fmt fbo_fmt, bool active, bool attached,
                        struct metrics *m)
{
    struct pl_dovi_metadata md = dovi(active);
    pl_tex fbo = pl_tex_create(gpu, pl_tex_params(
        .format=fbo_fmt, .w=W, .h=H, .renderable=true,
        .host_readable=true, .blit_dst=true, .storable=true));
    REQUIRE(fbo);
    pl_renderer rr = pl_renderer_create(log, gpu);
    REQUIRE(rr);
    struct pl_frame enhancement = {
        .num_planes=1, .planes={{.texture=el, .components=3, .component_mapping={0,1,2}}},
        .repr = {.sys=PL_COLOR_SYSTEM_BT_2020_NC, .levels=PL_COLOR_LEVELS_FULL,
                 .bits={.sample_depth=16,.color_depth=10,.bit_shift=6}},
        .color=pl_color_space_hdr10,
        .user_data=m, .acquire=acquire_el, .release=release_el,
    };
    struct pl_frame image = {
        .num_planes=1, .planes={{.texture=bl,.components=3,.component_mapping={0,1,2}}},
        .repr={.sys=PL_COLOR_SYSTEM_DOLBYVISION,.levels=PL_COLOR_LEVELS_FULL,
               .bits={.sample_depth=16,.color_depth=10,.bit_shift=6},.dovi=&md},
        .color=pl_color_space_hdr10,
        .enhancement_layer=attached ? &enhancement : NULL,
    };
    struct pl_frame target = {
        .num_planes=1, .planes={{.texture=fbo,.components=4,.component_mapping={0,1,2,3}}},
        .repr={.sys=PL_COLOR_SYSTEM_RGB,.levels=PL_COLOR_LEVELS_FULL,
               .bits={.sample_depth=32,.color_depth=32}},
        .color=pl_color_space_srgb,
    };
    // Each case has fresh renderer/cache and synchronous peak detection. Mix
    // matches gpu-next path and deliberately uses one source frame.
    struct pl_peak_detect_params peak = pl_peak_detect_default_params;
    peak.allow_delayed=false;
    struct pl_render_params params=pl_render_default_params;
    params.peak_detect_params=&peak;
    params.info_callback=observe;
    params.info_priv=m;
    params.frame_mixer=NULL;
    params.dither_params=NULL;
    params.skip_caching_single_frame=true;
    params.background=PL_CLEAR_COLOR;
    const struct pl_frame *frames[]={&image};
    const double times[]={0.0};
    uint64_t signature=1;
    struct pl_frame_mix mix={
        .num_frames=1,.frames=frames,.signatures=&signature,
        .timestamps=times,.vsync_duration=1.0,
    };
    // Two fresh signatures, to force a genuine HDR detection/readback
    // before comparison even on implementations requiring a prior sample.
    for (unsigned i=0;i<2;i++) {
        signature=i+1;
        REQUIRE(pl_render_image_mix(rr,&mix,&target,&params));
        REQUIRE(pl_renderer_get_errors(rr).errors==PL_RENDER_ERR_NONE);
        pl_gpu_finish(gpu);
    }
    REQUIRE(pl_renderer_get_hdr_metadata(rr,&m->hdr));
    REQUIRE(isfinite(m->hdr.max_pq_y) && m->hdr.max_pq_y>0.0f);
    REQUIRE(isfinite(m->hdr.avg_pq_y) && m->hdr.avg_pq_y>0.0f);
    REQUIRE(pl_tex_download(gpu,pl_tex_transfer_params(.tex=fbo,.ptr=m->pixels)));
    for (unsigned i=0;i<N;i++) REQUIRE(isfinite(m->pixels[i]));
    REQUIRE(m->reshape>0);
    pl_renderer_destroy(&rr);
    pl_tex_destroy(gpu,&fbo);
    return true;
}
static bool run(pl_log log, pl_gpu gpu)
{
    pl_fmt src_fmt=pl_find_fmt(gpu,PL_FMT_UNORM,4,16,16,PL_FMT_CAP_SAMPLEABLE);
    pl_fmt fbo_fmt=pl_find_fmt(gpu,PL_FMT_FLOAT,4,32,32,PL_FMT_CAP_RENDERABLE|
                               PL_FMT_CAP_HOST_READABLE|PL_FMT_CAP_STORABLE);
    REQUIRE(src_fmt && fbo_fmt);
    uint16_t bl_data[N],el_data[EW*EH*4];
    for (int y=0;y<H;y++) for (int x=0;x<W;x++) {
        int i=4*(y*W+x);
        bl_data[i+0]=(uint16_t)((380+(x*3+y)%190)<<6);
        bl_data[i+1]=(uint16_t)((420+(x+y*2)%120)<<6);
        bl_data[i+2]=(uint16_t)((430+(x*2+y)%120)<<6);
        bl_data[i+3]=UINT16_MAX;
    }
    for (int y=0;y<EH;y++) for (int x=0;x<EW;x++) {
        int i=4*(y*EW+x);
        // Positive residual in center half, neutral outside; never a zero-
        // residual positive control. Same EL supplied to MEL and FEL cases.
        bool center=x>=EW/4 && x<3*EW/4 && y>=EH/4 && y<3*EH/4;
        for (int c=0;c<3;c++) el_data[i+c]=(uint16_t)((center?640:512)<<6);
        el_data[i+3]=UINT16_MAX;
    }
    pl_tex bl=pl_tex_create(gpu,pl_tex_params(.format=src_fmt,.w=W,.h=H,
                      .sampleable=true,.initial_data=bl_data));
    pl_tex el=pl_tex_create(gpu,pl_tex_params(.format=src_fmt,.w=EW,.h=EH,
                      .sampleable=true,.initial_data=el_data));
    REQUIRE(bl && el);
    struct metrics mel_with={0},mel_without={0},fel_with={0},fel_without={0};
    REQUIRE(render_case(log,gpu,bl,el,fbo_fmt,false,true,&mel_with));
    REQUIRE(render_case(log,gpu,bl,el,fbo_fmt,false,false,&mel_without));
    REQUIRE(!mel_with.el_acquired && !mel_with.el_released &&
            !mel_without.el_acquired && !mel_without.el_released &&
            !mel_with.fel && !mel_without.fel);
    REQUIRE(!memcmp(mel_with.pixels,mel_without.pixels,sizeof mel_with.pixels));
    REQUIRE(pl_hdr_metadata_equal(&mel_with.hdr,&mel_without.hdr));
    REQUIRE(!memcmp(&mel_with.hdr.max_pq_y,&mel_without.hdr.max_pq_y,sizeof(float)));
    REQUIRE(!memcmp(&mel_with.hdr.avg_pq_y,&mel_without.hdr.avg_pq_y,sizeof(float)));
    printf("MEL actual renderer bit-exact pixels=%u peak=%.9g avg=%.9g reshape=%d/%d EL acquire=0/0 NLQ=0/0\n",
           N,mel_with.hdr.max_pq_y,mel_with.hdr.avg_pq_y,mel_with.reshape,mel_without.reshape);
    REQUIRE(render_case(log,gpu,bl,el,fbo_fmt,true,true,&fel_with));
    REQUIRE(render_case(log,gpu,bl,el,fbo_fmt,true,false,&fel_without));
    REQUIRE(fel_with.el_acquired>0 && fel_with.el_released==fel_with.el_acquired &&
            fel_with.fel>0 && !fel_without.fel && !fel_without.el_acquired);
    unsigned changed=0;
    float max_diff=0;
    for (unsigned i=0;i<N;i++) {
        float diff=fabsf(fel_with.pixels[i]-fel_without.pixels[i]);
        if (diff>1e-5f) ++changed;
        if (diff>max_diff) max_diff=diff;
    }
    REQUIRE(changed>0 && max_diff>0.001f);
    printf("FEL actual renderer positive control changed=%u max_diff=%.9g reshape=%d NLQ=%d EL acquire/release=%d/%d\n",
           changed,max_diff,fel_with.reshape,fel_with.fel,fel_with.el_acquired,fel_with.el_released);
    pl_tex_destroy(gpu,&el);
    pl_tex_destroy(gpu,&bl);
    return true;
}
int main(void)
{
    pl_log log=pl_log_create(PL_API_VER,pl_log_params(.log_cb=pl_log_simple,
                           .log_priv=stderr,.log_level=PL_LOG_INFO));
    pl_vulkan vk=pl_vulkan_create(log,pl_vulkan_params(.allow_software=true));
    if (!vk) { fprintf(stderr,"No Vulkan software device; no skip\n"); return 1; }
    bool ok=run(log,vk->gpu);
    pl_vulkan_destroy(&vk);
    pl_log_destroy(&log);
    return ok?0:1;
}

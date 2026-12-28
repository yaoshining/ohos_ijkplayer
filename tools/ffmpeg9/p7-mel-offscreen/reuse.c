/* Independent renderer semantic stress test. This uses real libplacebo
 * pl_queue, actual 3-plane software EL uploads, Vulkan and readback.
 * No target OHOS/device throughput claim. A stale-content mutant must fail.
 */
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <libplacebo/log.h>
#include <libplacebo/vulkan.h>
#include <libplacebo/renderer.h>
#include <libplacebo/utils/frame_queue.h>
#include <libplacebo/utils/upload.h>
#define W 64
#define H 64
#define MAXEL 48
#define NUM 8
#define PHASES 2
#define N (NUM*PHASES)
#define CHANNELS (W*H*4)
#define POOL 2
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#x); exit(1); } } while(0)
struct bundle {pl_tex tex[3];};
struct ctx;
struct source {
    struct ctx *ctx;
    int id, width, height;
    bool active, mapped;
    unsigned callbacks;
    uint16_t data[3][MAXEL*MAXEL];
    struct bundle textures;
    struct pl_frame el;
    struct pl_dovi_metadata md;
};
struct ctx {
    pl_gpu gpu;
    pl_tex bl;
    bool reuse, stale, draining;
    struct bundle idle[POOL];
    unsigned idle_count, peak_idle, peak_active, active;
    unsigned reused_handles, newly_created, incompatible, upload_calls;
    unsigned map_calls, unmap_calls, discard_calls, overlap_mixes, reshape, nlq;
    struct source src[N];
};
struct result {
    float pixels[N][CHANNELS];
    unsigned reused_handles,newly_created,incompatible,upload_calls,overlap_mixes;
};
static void observe(void *priv,const struct pl_render_info *i)
{
    struct ctx *c=priv;
    if(i->stage!=PL_RENDER_STAGE_FRAME || !i->pass || !i->pass->shader) return;
    for(int n=0;n<i->pass->shader->num_steps;n++) {
        const char *s=i->pass->shader->steps[n];
        if(s && !strcmp(s,"vidall-dovi-reshape")) c->reshape++;
        if(s && !strcmp(s,"vidall-dovi-fel-nlq")) c->nlq++;
    }
}
static struct pl_dovi_metadata dovi(void)
{
    pl_matrix3x3 rgb2lms={{
        {3.06441879f,-2.16597676f,0.10155818f},
        {-0.65612108f,1.78554118f,-0.12943749f},
        {0.01736321f,-0.04725154f,1.03004253f},
    }};
    pl_matrix3x3_invert(&rgb2lms);
    struct pl_dovi_metadata d={.nonlinear=pl_matrix3x3_identity,.linear=rgb2lms,.nlq_active=true};
    for(int i=0;i<3;i++){
        d.comp[i].num_pivots=2; d.comp[i].pivots[1]=1023.0f/1024.0f;
        d.comp[i].poly_coeffs[0][1]=1.0f;
        d.nlq[i]=(struct pl_dovi_nlq_data){.offset=512,.deadzone_slope=.0005f,
                                               .deadzone_threshold=.001f,.hdr_in_max=.08f};
    }
    return d;
}
static void source_done(void *priv)
{
    struct source *s=priv;
    // Each source object remains alive until the final GPU finish; callback
    // ownership is independent of reuse eligibility / queue unmap.
    s->callbacks++;
}
static void destroy_bundle(pl_gpu gpu,struct bundle *b)
{
    for(int p=0;p<3;p++) pl_tex_destroy(gpu,&b->tex[p]);
}
static void clear_idle(struct ctx *c)
{
    while(c->idle_count) destroy_bundle(c->gpu,&c->idle[--c->idle_count]);
}
static void prepare_source(struct ctx *c,struct source *s,int id)
{
    s->ctx=c; s->id=id; s->md=dovi();
    s->width=s->height=(id%4==3 ? 48 : 32); // incompatible dimension transition
    for(int p=0;p<3;p++){
        int w=s->width/(p?2:1),h=s->height/(p?2:1);
        for(int y=0;y<h;y++) for(int x=0;x<w;x++) {
            bool center=x>=w/4 && x<3*w/4 && y>=h/4 && y<3*h/4;
            // Fresh unique alternating nonzero residual. Chroma/luma differ.
            int residual=(id%3==0 ? 128 : id%3==1 ? -96 : 48);
            if(p==1) residual/=2;
            if(p==2) residual=-residual/3;
            int code=512+(center?residual:0);
            s->data[p][y*w+x]=(uint16_t)(code<<6);
        }
    }
}
static bool map_source(pl_gpu gpu,pl_tex *unused,const struct pl_source_frame *src,struct pl_frame *out)
{
    (void)unused;
    struct source *s=src->frame_data;
    struct ctx *c=s->ctx;
    CHECK(!s->active && !s->mapped);
    if(c->reuse && c->idle_count){
        s->textures=c->idle[--c->idle_count];
        c->idle[c->idle_count]=(struct bundle){0};
    }
    s->el=(struct pl_frame){
        .num_planes=3,.repr={.sys=PL_COLOR_SYSTEM_BT_2020_NC,.levels=PL_COLOR_LEVELS_FULL,
                              .bits={.sample_depth=16,.color_depth=10,.bit_shift=6}},
        .color=pl_color_space_hdr10,
    };
    for(int p=0;p<3;p++){
        int w=s->width/(p?2:1),h=s->height/(p?2:1);
        pl_tex before=s->textures.tex[p];
        bool compatible=before && before->params.w==w && before->params.h==h;
        if(c->stale && compatible) {
            // Red mutant ONLY: pretend an old idle texture is the new EL
            // and skip its upload. It must change actual output pixels.
            s->el.planes[p]=(struct pl_plane){.texture=before,.components=1,
                                              .component_mapping={p}};
        }else{
            struct pl_plane_data data={
                .type=PL_FMT_UNORM,.width=w,.height=h,.component_size={16},
                .component_map={p},.pixel_stride=2,.row_stride=(size_t)w*2,
                .pixels=s->data[p],.callback=source_done,.priv=s,
            };
            CHECK(pl_upload_plane(gpu,&s->el.planes[p],&s->textures.tex[p],&data));
            c->upload_calls++;
            if(compatible && before==s->textures.tex[p]) c->reused_handles++;
            else c->newly_created++;
            if(before && !compatible) c->incompatible++;
        }
        CHECK(s->textures.tex[p] && s->textures.tex[p]->params.w==w &&
              s->textures.tex[p]->params.h==h);
        // Only already unmapped textures may be reused; no active frame can
        // have any of these texture objects, even during a two-frame mix.
        for(int j=0;j<N;j++) if(c->src[j].active)
            for(int q=0;q<3;q++) CHECK(s->textures.tex[p]!=c->src[j].textures.tex[q]);
    }
    pl_frame_set_chroma_location(&s->el,PL_CHROMA_CENTER);
    *out=(struct pl_frame){
        .num_planes=1,.planes={{.texture=c->bl,.components=3,.component_mapping={0,1,2}}},
        .repr={.sys=PL_COLOR_SYSTEM_DOLBYVISION,.levels=PL_COLOR_LEVELS_FULL,
               .bits={.sample_depth=16,.color_depth=10,.bit_shift=6},.dovi=&s->md},
        .color=pl_color_space_hdr10,.enhancement_layer=&s->el,.user_data=s,
    };
    s->active=true;s->mapped=true;c->map_calls++;
    if(++c->active>c->peak_active)c->peak_active=c->active;
    return true;
}
static void unmap_source(pl_gpu gpu,struct pl_frame *frame,const struct pl_source_frame *src)
{
    (void)frame;
    struct source *s=src->frame_data;
    struct ctx *c=s->ctx;
    CHECK(s->active && s->mapped && c->active>0);
    if(c->reuse && !c->draining && c->idle_count<POOL){
        for(int p=0;p<3;p++){
            CHECK(s->textures.tex[p]);
            // Match libplacebo frame_queue recycled-cache invalidation.
            // Red stale mutant deliberately omits it to keep old content.
            if(!c->stale)pl_tex_invalidate(gpu,s->textures.tex[p]);
        }
        c->idle[c->idle_count++]=s->textures;
        if(c->idle_count>c->peak_idle)c->peak_idle=c->idle_count;
        s->textures=(struct bundle){0};
    }else{
        destroy_bundle(gpu,&s->textures);
    }
    s->active=false;c->active--;c->unmap_calls++;
}
static void discard_source(const struct pl_source_frame *src)
{
    struct source *s=src->frame_data;
    CHECK(!s->active && !s->mapped);
    s->ctx->discard_calls++;
}
static void sequence(pl_log log,pl_gpu gpu,pl_tex bl,pl_fmt fbo_fmt,bool reuse,bool stale,struct result *r)
{
    struct ctx *c=calloc(1,sizeof(*c));
    CHECK(c);
    c->gpu=gpu;c->bl=bl;c->reuse=reuse;c->stale=stale;
    for(int i=0;i<N;i++)prepare_source(c,&c->src[i],i);
    pl_renderer renderer=pl_renderer_create(log,gpu);
    pl_queue queue=pl_queue_create(gpu);
    CHECK(renderer && queue);
    struct pl_render_params params=pl_render_default_params;
    // Deliberately avoid synchronous peak readback in this stress phase:
    // no explicit GPU waits between queued draws/recycling/upload calls.
    params.peak_detect_params=NULL;
    params.dither_params=NULL;
    params.info_callback=observe;params.info_priv=c;
    params.skip_caching_single_frame=true;
    struct pl_frame target={
        .num_planes=1,.planes={{.components=4,.component_mapping={0,1,2,3}}},
        .repr={.sys=PL_COLOR_SYSTEM_RGB,.levels=PL_COLOR_LEVELS_FULL,
               .bits={.sample_depth=32,.color_depth=32}},
        .color=pl_color_space_srgb,
    };
    pl_tex outputs[N]={0};
    for(int phase=0;phase<PHASES;phase++){
        for(int i=0;i<NUM;i++){
            struct source *s=&c->src[phase*NUM+i];
            pl_queue_push(queue,&(struct pl_source_frame){
                .pts=i/24.0,.duration=1/24.0,.frame_data=s,
                .map=map_source,.unmap=unmap_source,.discard=discard_source,
            });
        }
        pl_queue_push(queue,NULL);
        for(int i=0;i<NUM;i++){
            // Two-frame overlap through real frame queue while old GPU
            // commands may still be pending; each output texture distinct.
            struct pl_frame_mix mix={0};
            double when=(i+.25)/24.0;
            enum pl_queue_status status=pl_queue_update(queue,&mix,pl_queue_params(
                .pts=when,.radius=0,.vsync_duration=1/60.0,.interpolation_threshold=0));
            CHECK(status==PL_QUEUE_OK || status==PL_QUEUE_MORE);
            CHECK(mix.num_frames>=1);
            if(mix.num_frames>1)c->overlap_mixes++;
            for(int a=0;a<mix.num_frames;a++){
                const struct pl_frame *el=mix.frames[a]->enhancement_layer;
                CHECK(el && mix.frames[a]->repr.dovi && mix.frames[a]->repr.dovi->nlq_active);
                for(int b=0;b<a;b++){
                    const struct pl_frame *other=mix.frames[b]->enhancement_layer;
                    for(int p=0;p<3;p++)for(int q=0;q<3;q++)
                        CHECK(el->planes[p].texture!=other->planes[q].texture);
                }
            }
            int j=phase*NUM+i;
            outputs[j]=pl_tex_create(gpu,pl_tex_params(.format=fbo_fmt,.w=W,.h=H,
                            .renderable=true,.host_readable=true,.storable=true,.blit_dst=true));
            CHECK(outputs[j]);target.planes[0].texture=outputs[j];
            CHECK(pl_render_image_mix(renderer,&mix,&target,&params));
            CHECK(pl_renderer_get_errors(renderer).errors==PL_RENDER_ERR_NONE);
            // Do not call pl_gpu_finish, pl_buf_poll or pl_tex_download here.
        }
        c->draining=true;
        pl_queue_reset(queue);  // final active entry unmap; never repool during reset
        clear_idle(c);
        pl_renderer_flush_cache(renderer);
        CHECK(c->active==0 && c->idle_count==0);
        c->draining=false;
    }
    c->draining=true;
    pl_queue_destroy(&queue);clear_idle(c);
    CHECK(!c->active && !c->idle_count);
    // Only now wait and read back all distinct output textures. Destroy/
    // reuse before this boundary must obey backend synchronization.
    pl_gpu_finish(gpu);
    for(int i=0;i<N;i++){
        CHECK(pl_tex_download(gpu,pl_tex_transfer_params(.tex=outputs[i],.ptr=r->pixels[i])));
        for(int p=0;p<CHANNELS;p++)CHECK(isfinite(r->pixels[i][p]));
        pl_tex_destroy(gpu,&outputs[i]);
    }
    unsigned callbacks=0;
    for(int i=0;i<N;i++)callbacks+=c->src[i].callbacks;
    CHECK(callbacks==c->upload_calls);
    CHECK(c->map_calls==N && c->unmap_calls==N && !c->discard_calls);
    CHECK(c->overlap_mixes>0 && c->peak_active>=2 && c->peak_idle<=POOL);
    CHECK(c->nlq>0 && c->reshape>0);
    if(reuse && !stale)CHECK(c->reused_handles>0 && c->incompatible>0);
    printf("sequence reuse=%d stale=%d maps/unmaps=%u/%u overlap=%u peak-active=%u idle=%u upload-callback=%u/%u reused=%u new=%u incompatible=%u reshape/NLQ=%u/%u\n",
           reuse,stale,c->map_calls,c->unmap_calls,c->overlap_mixes,c->peak_active,c->peak_idle,
           c->upload_calls,callbacks,c->reused_handles,c->newly_created,c->incompatible,c->reshape,c->nlq);
    r->reused_handles=c->reused_handles;
    r->newly_created=c->newly_created;
    r->incompatible=c->incompatible;
    r->upload_calls=c->upload_calls;
    r->overlap_mixes=c->overlap_mixes;
    pl_renderer_destroy(&renderer);
    free(c);
}
int main(void)
{
    pl_log log=pl_log_create(PL_API_VER,pl_log_params(.log_cb=pl_log_simple,
                          .log_priv=stderr,.log_level=PL_LOG_INFO));
    pl_vulkan vk=pl_vulkan_create(log,pl_vulkan_params(.allow_software=true));
    CHECK(vk && vk->gpu->limits.callbacks);
    pl_gpu gpu=vk->gpu;
    pl_fmt src_fmt=pl_find_fmt(gpu,PL_FMT_UNORM,4,16,16,PL_FMT_CAP_SAMPLEABLE);
    pl_fmt fbo_fmt=pl_find_fmt(gpu,PL_FMT_FLOAT,4,32,32,PL_FMT_CAP_RENDERABLE|
                               PL_FMT_CAP_HOST_READABLE|PL_FMT_CAP_STORABLE);
    CHECK(src_fmt && fbo_fmt);
    uint16_t bl[CHANNELS];
    for(int y=0;y<H;y++)for(int x=0;x<W;x++){
        int i=4*(y*W+x);
        bl[i]=(uint16_t)((380+(x*3+y)%190)<<6);
        bl[i+1]=(uint16_t)((420+(x+y*2)%120)<<6);
        bl[i+2]=(uint16_t)((430+(x*2+y)%120)<<6);bl[i+3]=UINT16_MAX;
    }
    pl_tex base=pl_tex_create(gpu,pl_tex_params(.format=src_fmt,.w=W,.h=H,
                       .sampleable=true,.initial_data=bl));
    CHECK(base);
    struct result *fresh=calloc(1,sizeof(*fresh)),*reuse=calloc(1,sizeof(*reuse)),
                  *stale=calloc(1,sizeof(*stale));
    CHECK(fresh && reuse && stale);
    sequence(log,gpu,base,fbo_fmt,false,false,fresh);
    sequence(log,gpu,base,fbo_fmt,true,false,reuse);
    sequence(log,gpu,base,fbo_fmt,true,true,stale);
    CHECK(!memcmp(fresh->pixels,reuse->pixels,sizeof(fresh->pixels)));
    unsigned changed=0;float maxdiff=0;
    for(int j=0;j<N;j++)for(int i=0;i<CHANNELS;i++){
        float diff=fabsf(fresh->pixels[j][i]-stale->pixels[j][i]);
        if(diff>1e-5f)changed++;
        if(diff>maxdiff)maxdiff=diff;
    }
    CHECK(changed>0 && maxdiff>0.001f);
    CHECK(fresh->newly_created==N*3 && reuse->newly_created<fresh->newly_created);
    printf("FEL actual queue reuse bit-exact channels=%d; fresh/new=%u reused/new=%u/%u, stale mutant changed=%u maxdiff=%.9g\n",
           N*CHANNELS,fresh->newly_created,reuse->reused_handles,reuse->newly_created,changed,maxdiff);
    free(fresh);free(reuse);free(stale);pl_tex_destroy(gpu,&base);
    pl_vulkan_destroy(&vk);pl_log_destroy(&log);
    return 0;
}

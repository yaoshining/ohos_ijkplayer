/* Bounded independent test of a lossless Cb/Cr layout change only.
 * Actual exact libplacebo renderer, full NLQ/peak, no target runtime patch.
 */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <time.h>
#include <libplacebo/log.h>
#include <libplacebo/vulkan.h>
#include <libplacebo/renderer.h>
#include <libplacebo/shaders/colorspace.h>
#include <libplacebo/utils/upload.h>
#include "vidall_el_chroma_pack.h"
#define W 64
#define H 64
#define EL_MAX 48
#define STRIDE_MAX 64
#define COUNT (W*H*4)
#define FRAMES 3
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#x); exit(1); } } while(0)
enum layout { PLANAR, INTERLEAVED, OMITTED };
struct observed {
    unsigned passes, frame_passes, scaling_steps, reshape, fel, uploads;
    uint64_t logical_upload_bytes;
    struct pl_hdr_metadata hdr[FRAMES];
    float pixels[FRAMES][COUNT];
};
static void observe(void *priv,const struct pl_render_info *i)
{
    struct observed *o=priv;
    if(!i->pass || !i->pass->shader) return;
    ++o->passes;
    if(i->stage==PL_RENDER_STAGE_FRAME)++o->frame_passes;
    for(int n=0;n<i->pass->shader->num_steps;n++){
        const char *s=i->pass->shader->steps[n];
        if(!s)continue;
        if(strstr(s,"scaling ("))++o->scaling_steps;
        if(!strcmp(s,"vidall-dovi-reshape"))++o->reshape;
        if(!strcmp(s,"vidall-dovi-fel-nlq"))++o->fel;
    }
}
static struct pl_dovi_metadata metadata(void)
{
    pl_matrix3x3 rgb2lms={{
        {3.06441879f,-2.16597676f,.10155818f},
        {-.65612108f,1.78554118f,-.12943749f},
        {.01736321f,-.04725154f,1.03004253f},
    }};
    pl_matrix3x3_invert(&rgb2lms);
    struct pl_dovi_metadata d={.nonlinear=pl_matrix3x3_identity,.linear=rgb2lms,.nlq_active=true};
    for(int i=0;i<3;i++){
        d.comp[i].num_pivots=2;
        d.comp[i].pivots[1]=1023.0f/1024.0f;
        d.comp[i].poly_coeffs[0][1]=1.0f;
        d.nlq[i]=(struct pl_dovi_nlq_data){.offset=512,.deadzone_slope=.0005f,
                                              .deadzone_threshold=.001f,.hdr_in_max=.08f};
    }
    return d;
}
static void interleave_uv(uint16_t *dst,size_t ds,const uint16_t *u,const uint16_t *v,
                          size_t ss,int w,int h)
{
    // Exact B candidate's helper emits tightly interleaved native 16-bit
    // lanes; verify actual host input/output contract before Vulkan sampling.
    CHECK(ds==(size_t)w*2);
    CHECK(mp_el_pack_uv16((uint8_t *)dst,ds*(size_t)h*2,
                        (const uint8_t *)u,ss*2,(const uint8_t *)v,ss*2,w,h));
}
static void upload(pl_gpu gpu,pl_tex *tex,struct pl_plane *plane,const void *data,
                   int w,int h,int stride,int components,int first,struct observed *o)
{
    struct pl_plane_data p={
        .type=PL_FMT_UNORM,.width=w,.height=h,.component_size={16,0},
        .component_map={first,0},.pixel_stride=(size_t)components*2,
        .row_stride=(size_t)stride*2,.pixels=data,
    };
    if(components==2){p.component_size[1]=16;p.component_map[1]=first+1;}
    CHECK(pl_upload_plane(gpu,plane,tex,&p));
    CHECK(*tex && plane->components==components);
    CHECK((*tex)->params.format->component_depth[0]==16 &&
          (*tex)->params.format->host_bits[0]==16);
    if(components==2)CHECK((*tex)->params.format->component_depth[1]==16 &&
                            (*tex)->params.format->host_bits[1]==16);
    ++o->uploads;
    o->logical_upload_bytes+=(uint64_t)w*h*components*2;
}
static void render_sequence(pl_log log,pl_gpu gpu,pl_tex base,pl_fmt fbo_fmt,
                            enum layout layout,bool lanczos,int ew,int eh,int shift,int tw,int th,
                            enum pl_chroma_location siting,struct observed *o)
{
    pl_renderer rr=pl_renderer_create(log,gpu);
    CHECK(rr);
    struct pl_peak_detect_params peak=pl_peak_detect_default_params;
    peak.allow_delayed=false;
    struct pl_render_params params=pl_render_default_params;
    params.upscaler=lanczos? &pl_filter_lanczos : &pl_filter_bilinear;
    params.downscaler=&pl_filter_hermite;
    params.plane_upscaler=params.upscaler;
    params.peak_detect_params=&peak;
    params.dither_params=NULL;
    params.frame_mixer=NULL;
    params.skip_caching_single_frame=true;
    params.info_callback=observe;params.info_priv=o;
    const int cw=(ew+1)/2,ch=(eh+1)/2;
    const int ys=ew+3,cs=cw+3,uvs=2*cw; // padded odd-phased host row pitch
    CHECK(ys<=STRIDE_MAX && uvs<=STRIDE_MAX);
    uint16_t y[STRIDE_MAX*EL_MAX],u[STRIDE_MAX*EL_MAX],
             v[STRIDE_MAX*EL_MAX],uv[STRIDE_MAX*EL_MAX];
    for(int fi=0;fi<FRAMES;fi++){
        memset(y,0,sizeof y);memset(u,0,sizeof u);memset(v,0,sizeof v);memset(uv,0,sizeof uv);
        for(int yy=0;yy<eh;yy++)for(int x=0;x<ew;x++){
            int residual=((x*7+yy*3+fi*19)%129)-64;
            y[yy*ys+x]=(uint16_t)((512+residual)<<shift);
        }
        for(int yy=0;yy<ch;yy++)for(int x=0;x<cw;x++){
            // Distinct signed chroma patterns: no grayscale or equal-U/V
            // false positives. Codes are exactly preserved by interleaving.
            int ru=((x*11+yy*5+fi*31)%101)-50;
            int rv=((x*3+yy*13+fi*17)%117)-58;
            u[yy*cs+x]=(uint16_t)((512+ru)<<shift);
            v[yy*cs+x]=(uint16_t)((512+rv)<<shift);
        }
        interleave_uv(uv,uvs,u,v,cs,cw,ch);
        for(int yy=0;yy<ch;yy++)for(int x=0;x<cw;x++){
            CHECK(uv[yy*uvs+2*x]==u[yy*cs+x]);
            CHECK(uv[yy*uvs+2*x+1]==v[yy*cs+x]);
        }
        pl_tex tex[3]={0};
        struct pl_frame el={
            .num_planes=layout==INTERLEAVED?2:3,
             .repr={.sys=PL_COLOR_SYSTEM_BT_2020_NC,.levels=PL_COLOR_LEVELS_LIMITED,
                   .bits={.sample_depth=16,.color_depth=10,.bit_shift=shift}},
            .color=pl_color_space_hdr10,
        };
        if(layout!=OMITTED){
            upload(gpu,&tex[0],&el.planes[0],y,ew,eh,ys,1,0,o);
            if(layout==PLANAR){
                upload(gpu,&tex[1],&el.planes[1],u,cw,ch,cs,1,1,o);
                upload(gpu,&tex[2],&el.planes[2],v,cw,ch,cs,1,2,o);
            }else{
                upload(gpu,&tex[1],&el.planes[1],uv,cw,ch,uvs,2,1,o);
            }
            pl_frame_set_chroma_location(&el,siting);
            if(fi==0) printf("input layout=%d size=%dx%d chroma=%dx%d stored-shift=%d fmt=%s/%s siting-shifts=(%.3f,%.3f)\n",
                             layout,ew,eh,cw,ch,shift,tex[0]->params.format->name,
                             tex[1]->params.format->name,el.planes[1].shift_x,el.planes[1].shift_y);
        }
        struct pl_dovi_metadata md=metadata();
        struct pl_frame image={
            .num_planes=1,.planes={{.texture=base,.components=3,.component_mapping={0,1,2}}},
            .repr={.sys=PL_COLOR_SYSTEM_DOLBYVISION,.levels=PL_COLOR_LEVELS_FULL,
                   .bits={.sample_depth=16,.color_depth=10,.bit_shift=6},.dovi=&md},
            .color=pl_color_space_hdr10,
            .enhancement_layer=layout==OMITTED?NULL:&el,
        };
        // Emulate authored per-frame DV L1 metadata while leaving other
        // scene fields for measured same-frame peak. No delayed peak.
        image.color.hdr.max_pq_y=.65f+fi*.01f;
        image.color.hdr.avg_pq_y=.35f+fi*.01f;
        pl_tex fbo=pl_tex_create(gpu,pl_tex_params(.format=fbo_fmt,.w=tw,.h=th,
                           .renderable=true,.host_readable=true,.blit_dst=true,.storable=true));
        CHECK(fbo);
        struct pl_frame target={
            .num_planes=1,.planes={{.texture=fbo,.components=4,.component_mapping={0,1,2,3}}},
            .repr={.sys=PL_COLOR_SYSTEM_RGB,.levels=PL_COLOR_LEVELS_FULL,
                   .bits={.sample_depth=32,.color_depth=32}},
            .color=pl_color_space_srgb,
        };
        const struct pl_frame *frames[]={&image};
        const uint64_t sig=(uint64_t)fi+1;
        const double times[]={0.0};
        struct pl_frame_mix mix={.num_frames=1,.frames=frames,.signatures=&sig,
                                 .timestamps=times,.vsync_duration=1.0};
        CHECK(pl_render_image_mix(rr,&mix,&target,&params));
        CHECK(pl_renderer_get_errors(rr).errors==PL_RENDER_ERR_NONE);
        // Actual same-frame peak, not authored value; read immediately.
        CHECK(pl_renderer_get_hdr_metadata(rr,&o->hdr[fi]));
        CHECK(isfinite(o->hdr[fi].max_pq_y)&&o->hdr[fi].max_pq_y>0&&
              isfinite(o->hdr[fi].avg_pq_y)&&o->hdr[fi].avg_pq_y>0&&
              isfinite(o->hdr[fi].scene_max[0])&&o->hdr[fi].scene_max[0]>0&&
              isfinite(o->hdr[fi].scene_avg)&&o->hdr[fi].scene_avg>0);
        CHECK(pl_tex_download(gpu,pl_tex_transfer_params(.tex=fbo,.ptr=o->pixels[fi])));
        for(int k=0;k<COUNT;k++)CHECK(isfinite(o->pixels[fi][k]));
        pl_tex_destroy(gpu,&fbo);
        for(int p=0;p<3;p++)pl_tex_destroy(gpu,&tex[p]);
    }
    CHECK(o->reshape>0);
    CHECK(layout==OMITTED ? o->fel==0 : o->fel>0);
    printf("render layout=%d scaler=%s size=%dx%d pass=%u/frame=%u/scaling-steps=%u reshape/NLQ=%u/%u upload=%u bytes=%llu peak-final=%.9g/%.9g scene=%.9g/%.9g\n",
           layout,lanczos?"lanczos":"bilinear",ew,eh,o->passes,o->frame_passes,o->scaling_steps,
           o->reshape,o->fel,o->uploads,(unsigned long long)o->logical_upload_bytes,
           o->hdr[FRAMES-1].max_pq_y,o->hdr[FRAMES-1].avg_pq_y,
           o->hdr[FRAMES-1].scene_max[0],o->hdr[FRAMES-1].scene_avg);
    pl_renderer_destroy(&rr);
}
static unsigned compare_pixels(const struct observed *a,const struct observed *b,float *max)
{
    unsigned diff=0;*max=0;
    for(int i=0;i<FRAMES;i++)for(int j=0;j<COUNT;j++){
        if(memcmp(&a->pixels[i][j],&b->pixels[i][j],sizeof(float)))++diff;
        float d=fabsf(a->pixels[i][j]-b->pixels[i][j]);
        if(d>*max)*max=d;
    }
    return diff;
}
static bool scenario(pl_log log,pl_gpu gpu,pl_tex base,pl_fmt fbo_fmt,bool lanczos,
                     int ew,int eh,int shift,int tw,int th,enum pl_chroma_location siting)
{
    struct observed *a=calloc(1,sizeof(*a)),*b=calloc(1,sizeof(*b)),*no=calloc(1,sizeof(*no));
    CHECK(a&&b&&no);
    render_sequence(log,gpu,base,fbo_fmt,PLANAR,lanczos,ew,eh,shift,tw,th,siting,a);
    render_sequence(log,gpu,base,fbo_fmt,INTERLEAVED,lanczos,ew,eh,shift,tw,th,siting,b);
    render_sequence(log,gpu,base,fbo_fmt,OMITTED,lanczos,ew,eh,shift,tw,th,siting,no);
    float max,positive;
    unsigned diff=compare_pixels(a,b,&max),pos=compare_pixels(a,no,&positive);
    bool hdr_same=true;
    for(int i=0;i<FRAMES;i++){
        hdr_same &= pl_hdr_metadata_equal(&a->hdr[i],&b->hdr[i]);
        hdr_same &= !memcmp(&a->hdr[i].max_pq_y,&b->hdr[i].max_pq_y,sizeof(float));
        hdr_same &= !memcmp(&a->hdr[i].avg_pq_y,&b->hdr[i].avg_pq_y,sizeof(float));
        hdr_same &= !memcmp(a->hdr[i].scene_max,b->hdr[i].scene_max,sizeof a->hdr[i].scene_max);
        hdr_same &= !memcmp(&a->hdr[i].scene_avg,&b->hdr[i].scene_avg,sizeof(float));
    }
    CHECK(pos>0 && positive>.001f);
    CHECK(a->uploads==FRAMES*3 && b->uploads==FRAMES*2 &&
          a->logical_upload_bytes==b->logical_upload_bytes);
    printf("LAYOUT A/B scaler=%s EL=%dx%d bit-shift=%d target=%dx%d channels=%d bit-diff=%u maxdiff=%.9g peak-bit-exact=%d positive-FEL-diff=%u max=%.9g dispatches=%u->%u plane-uploads=%u->%u same-logical-bytes=%llu\n",
           lanczos?"lanczos":"bilinear",ew,eh,shift,tw,th,FRAMES*tw*th*4,diff,max,hdr_same,pos,positive,
           a->passes,b->passes,a->uploads,b->uploads,(unsigned long long)a->logical_upload_bytes);
    free(a);free(b);free(no);
    return !diff && hdr_same;
}
static uint64_t ns(void)
{
    struct timespec t;CHECK(clock_gettime(CLOCK_MONOTONIC,&t)==0);
    return (uint64_t)t.tv_sec*1000000000u+t.tv_nsec;
}
static int compare_u64(const void *a,const void *b)
{
    uint64_t x=*(const uint64_t*)a,y=*(const uint64_t*)b;
    return (x>y)-(x<y);
}
static void interleave_bench(void)
{
    const int w=960,h=540,n=80;
    size_t samples=(size_t)w*h;
    uint16_t *u=malloc(samples*2),*v=malloc(samples*2),*uv=malloc(samples*4);
    CHECK(u&&v&&uv);
    for(size_t i=0;i<samples;i++){u[i]=(uint16_t)(i&1023);v[i]=(uint16_t)((i*3)&1023);}
    uint64_t times[80];
    volatile uint64_t checksum=0;
    for(int i=0;i<n;i++){
        u[(i*997)%samples]++;
        uint64_t t=ns();
        interleave_uv(uv,2*w,u,v,w,w,h);
        times[i]=ns()-t;
        uint64_t sum=0;
        for(size_t k=0;k<samples*2;k++)sum+=uv[k];
        checksum+=sum;
    }
    CHECK(checksum);
    qsort(times,n,sizeof(times[0]),compare_u64);
    printf("CPU interleave 960x540 CbCr uint16: read=%zu write=%zu traffic=%zu bytes/frame, host-only p50=%.3fms p95=%.3fms; not Pad timing\n",
           samples*4,samples*4,samples*8,times[n/2]/1e6,times[n*95/100]/1e6);
    free(u);free(v);free(uv);
}
int main(void)
{
    pl_log log=pl_log_create(PL_API_VER,pl_log_params(.log_cb=pl_log_simple,
                        .log_priv=stderr,.log_level=PL_LOG_INFO));
    pl_vulkan vk=pl_vulkan_create(log,pl_vulkan_params(.allow_software=true));
    CHECK(vk);
    pl_gpu gpu=vk->gpu;
    pl_fmt src=pl_find_fmt(gpu,PL_FMT_UNORM,4,16,16,PL_FMT_CAP_SAMPLEABLE);
    pl_fmt fbo=pl_find_fmt(gpu,PL_FMT_FLOAT,4,32,32,PL_FMT_CAP_RENDERABLE|
                               PL_FMT_CAP_HOST_READABLE|PL_FMT_CAP_STORABLE);
    CHECK(src&&fbo);
    uint16_t bl[COUNT];
    for(int y=0;y<H;y++)for(int x=0;x<W;x++){
        int i=4*(y*W+x);bl[i]=(uint16_t)((380+(x*3+y)%190)<<6);
        bl[i+1]=(uint16_t)((420+(x+y*2)%120)<<6);
        bl[i+2]=(uint16_t)((430+(x*2+y)%120)<<6);bl[i+3]=UINT16_MAX;
    }
    pl_tex base=pl_tex_create(gpu,pl_tex_params(.format=src,.w=W,.h=H,
                             .sampleable=true,.initial_data=bl));
    CHECK(base);
    bool exact=true;
    exact &= scenario(log,gpu,base,fbo,true,32,32,0,64,64,PL_CHROMA_LEFT);
    exact &= scenario(log,gpu,base,fbo,true,34,30,0,64,64,PL_CHROMA_CENTER);
    exact &= scenario(log,gpu,base,fbo,false,32,32,0,64,64,PL_CHROMA_LEFT);
    exact &= scenario(log,gpu,base,fbo,true,32,32,6,64,64,PL_CHROMA_LEFT);
    exact &= scenario(log,gpu,base,fbo,true,32,32,0,48,48,PL_CHROMA_LEFT);
    interleave_bench();
    pl_tex_destroy(gpu,&base);pl_vulkan_destroy(&vk);pl_log_destroy(&log);
    if(!exact){fprintf(stderr,"STOP: layout discrepancy; no quality-preserving target patch\n");return 1;}
    puts("All bounded layout scenarios bit-exact; target benchmark still needed before runtime changes.");
    return 0;
}

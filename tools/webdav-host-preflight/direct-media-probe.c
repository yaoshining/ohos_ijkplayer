/* Host-only real FFmpeg9 AVIO + forced demux, scoped exception and original strict/pin. */
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include <libavformat/avformat.h>
#include <libavutil/avutil.h>
#include <libavutil/dict.h>
#include <libavutil/error.h>
#include <libavutil/opt.h>
static int denied;
static int deny_open(AVFormatContext *s, AVIOContext **pb, const char *url,
                     int flags, AVDictionary **opts)
{
    (void)s; (void)pb; (void)url; (void)flags; (void)opts;
    denied++;
    return AVERROR(EACCES);
}
static int read_pair(AVFormatContext *f, int vi, int ai, int64_t *vpts)
{
    AVPacket *pkt = av_packet_alloc();
    int v = 0, a = 0, ret = AVERROR_INVALIDDATA;
    if (!pkt) return AVERROR(ENOMEM);
    for (int i=0; i<1000 && !(v && a); i++) {
        if ((ret=av_read_frame(f,pkt)) < 0) break;
        if (pkt->stream_index==vi && pkt->size>0 && pkt->pts!=AV_NOPTS_VALUE && !v) {
            *vpts=av_rescale_q(pkt->pts, f->streams[vi]->time_base, AV_TIME_BASE_Q);
            v=1;
        }
        if (pkt->stream_index==ai && pkt->size>0) a=1;
        av_packet_unref(pkt);
    }
    av_packet_free(&pkt);
    return v && a ? 0 : ret<0 ? ret : AVERROR_INVALIDDATA;
}
int main(int argc, char **argv)
{
    AVIOContext *io=NULL;
    AVFormatContext *f=NULL;
    AVDictionary *net=NULL,*fmt=NULL;
    const AVInputFormat *input;
    const AVClass *tls=avio_protocol_get_class("tls");
    int ret=AVERROR(EINVAL), vi=-1,ai=-1, phase=0;
    int64_t first=0,later=0;
    const AVClass *https=avio_protocol_get_class("https");
    if(argc != 10 || !tls || !https || !av_opt_find(&tls,"vidall_peer_cert_sha256",NULL,0,AV_OPT_SEARCH_FAKE_OBJ) ||
       !av_opt_find(&https,"vidall_https_ignore_origin",NULL,0,AV_OPT_SEARCH_FAKE_OBJ)) return 2;
    input=av_find_input_format(argv[5]);
    if(!input || input->flags & AVFMT_NOFILE) return 2;
    if(!strcmp(argv[5],"mov")){
        const AVClass *mov=input->priv_class;
        const AVOption *drefs=mov?av_opt_find(&mov,"enable_drefs",NULL,0,AV_OPT_SEARCH_FAKE_OBJ):NULL;
        const AVOption *abs=mov?av_opt_find(&mov,"use_absolute_path",NULL,0,AV_OPT_SEARCH_FAKE_OBJ):NULL;
        if(!drefs||!abs||drefs->type!=AV_OPT_TYPE_BOOL||abs->type!=AV_OPT_TYPE_BOOL) return 2;
        if(av_dict_set(&fmt,"enable_drefs",!strcmp(argv[7],"alias-control")?"1":"0",0)<0||
           av_dict_set(&fmt,"use_absolute_path","0",0)<0) goto done;
    }
    avformat_network_init();
    f=avformat_alloc_context();
    if(!f) goto done;
    const char *mode=argv[8];
    const int pin=!strcmp(mode,"pin"), ignore=!strcmp(mode,"ignore"), strict=!strcmp(mode,"strict"),
              trusted_strict=!strcmp(mode,"trusted-strict");
    if(!pin&&!ignore&&!strict&&!trusted_strict) goto done;
    if(av_dict_set(&net,"tls_verify",ignore?"0":"1",0)<0||
       ((pin||trusted_strict) && (av_dict_set(&net,"ca_file",argv[2],0)<0||
          av_dict_set(&net,"verifyhost",argv[3],0)<0))||
       (pin && av_dict_set(&net,"vidall_peer_cert_sha256",argv[4],0)<0)||
       (ignore && av_dict_set(&net,"vidall_https_ignore_origin",argv[9],0)<0)||
       av_dict_set(&net,"max_redirects","0",0)<0||
       av_dict_set(&net,"http_proxy","",0)<0||
       av_dict_set(&net,"protocol_whitelist","https,tls,tcp",0)<0||
       av_dict_set(&net,"rw_timeout","2000000",0)<0||
       (!strcmp(argv[6],"auth")&&av_dict_set(&net,"headers","Authorization: Basic Zml4dHVyZTpsb2NhbA==\r\n",0)<0)) goto done;
    ret=avio_open2(&io,argv[1],AVIO_FLAG_READ,&f->interrupt_callback,&net);
    if(ret<0) goto done;
    if(ignore && av_dict_get(net,"vidall_https_ignore_origin",NULL,0)) { ret=AVERROR_INVALIDDATA; goto done; }
    phase=1;
    f->pb=io;
    f->flags|=AVFMT_FLAG_CUSTOM_IO;
    f->io_open=deny_open;
    ret=avformat_open_input(&f,argv[1],input,&fmt);
    if(ret<0) goto done;
    phase=2;
    if(f->iformat!=input || av_dict_get(fmt,"enable_drefs",NULL,0) || av_dict_get(fmt,"use_absolute_path",NULL,0)) {ret=AVERROR_INVALIDDATA;goto done;}
    ret=avformat_find_stream_info(f,NULL);
    if(ret<0) goto done;
    phase=3;
    vi=av_find_best_stream(f,AVMEDIA_TYPE_VIDEO,-1,-1,NULL,0);
    ai=av_find_best_stream(f,AVMEDIA_TYPE_AUDIO,-1,-1,NULL,0);
    if(vi<0||ai<0){ret=AVERROR_INVALIDDATA;goto done;}
    ret=read_pair(f,vi,ai,&first);
    if(ret<0) goto done;
    phase=4;
    const int64_t target=av_rescale_q(first+4000000,AV_TIME_BASE_Q,f->streams[vi]->time_base);
    ret=av_seek_frame(f,vi,target,AVSEEK_FLAG_BACKWARD);
    if(ret<0) goto done;
    ret=read_pair(f,vi,ai,&later);
    if(ret<0) goto done;
    if(later-first<2500000){ret=AVERROR_INVALIDDATA;goto done;}
    phase=5;
done:
    printf("phase=%d denied=%d result=%d first_us=%lld later_us=%lld\n",phase,denied,ret,(long long)first,(long long)later);
    if(f) avformat_close_input(&f);
    if(io) avio_closep(&io);
    av_dict_free(&net);
    av_dict_free(&fmt);
    avformat_network_deinit();
    return phase==5 && ret>=0 && denied==0 ? 0 : 1;
}
